"use strict";
// Chat panel logic, independent of the VS Code API so it can be tested with plain Node.
//
// host = {
//   run(args, { input, onData }) -> { done: Promise<{code, out}>, kill() }   // runs `python -m agentforge -C root ...`
//   load() -> sessions state | undefined, save(state)                       // persistence
//   post(message)                                                           // to the webview
//   projectState() -> "off" | "on" | "workspace"
//   writeFile(relPath, text) -> absolute path
//   now() -> ms
// }
const lib = require("./lib");

class ChatController {
  constructor(host) {
    this.host = host;
    const saved = host.load();
    this.state = saved && saved.sessions && saved.sessions.length ? saved : { sessions: [], current: null };
    if (!this.state.sessions.length) this._newSession();
    this.current = null; // running process
    this.busy = null;
    this.providers = [];
    this.usage = null;
  }

  // ---------------------------------------------------------------- state
  session() {
    return this.state.sessions.find((s) => s.id === this.state.current) || this.state.sessions[0];
  }

  _newSession() {
    const s = lib.newSession(this.host.now());
    this.state.sessions.unshift(s);
    this.state.sessions = this.state.sessions.slice(0, 50);
    this.state.current = s.id;
    return s;
  }

  _save() {
    this.host.save(this.state);
  }

  snapshot() {
    return {
      type: "state",
      projectState: this.host.projectState(),
      sessions: this.state.sessions.map((s) => ({ id: s.id, title: s.title, created: s.created })),
      current: this.session().id,
      messages: this.session().messages,
      providers: this.providers,
      usage: this.usage,
      busy: Boolean(this.busy),
      operation: this.busy,
    };
  }

  push() {
    this.host.post(this.snapshot());
  }

  _add(message) {
    const s = this.session();
    const m = { ts: Math.max(this.host.now(), (s.messages.at(-1)?.ts ?? 0) + 1), ...message };
    s.messages.push(m);
    if (message.role === "user" && s.title === "New chat") s.title = lib.sessionTitle(message.text);
    this._save();
    this.host.post({ type: "append", message: m, title: s.title });
    return m;
  }

  // ---------------------------------------------------------------- incoming messages from the webview
  async handle(msg) {
    switch (msg.type) {
      case "ready":
        this.push();
        await this.refreshProviders();
        await this.refreshUsage();
        return;
      case "send":
        return this.send(msg.text, msg.provider || "auto", msg.mode || "ask", msg.test || "", {
          model: msg.model || "",
          effort: msg.effort || "",
          images: Array.isArray(msg.images) ? msg.images.map(String) : [],
          web: msg.web === true,
          filePath: msg.filePath || "",
        });
      case "stop":
        return this.stop();
      case "newSession":
        if (this.busy) return;
        this._newSession();
        this._save();
        return this.push();
      case "switchSession":
        if (this.busy) return;
        if (this.state.sessions.some((s) => s.id === msg.id)) this.state.current = msg.id;
        this._save();
        return this.push();
      case "deleteSession":
        if (this.busy) return;
        this.state.sessions = this.state.sessions.filter((s) => s.id !== msg.id);
        if (!this.state.sessions.length) this._newSession();
        if (!this.state.sessions.some((s) => s.id === this.state.current)) this.state.current = this.state.sessions[0].id;
        this._save();
        return this.push();
      case "refreshProviders":
        return this.refreshProviders();
      case "toggleProvider":
        await this._cli(["providers", msg.enabled ? "enable" : "disable", msg.name]);
        return this.refreshProviders();
      case "testProvider":
        return this.testProvider(msg.name);
      case "refreshUsage":
        return this.refreshUsage();
      case "runPlan":
        return this.runFile(msg.path, true);
      case "retryApply":
        if (this.busy || this.host.projectState() !== "on" || !this.host.applyTask) return;
        try {
          await this._autoApply(msg.id, msg.path);
        } finally {
          this._end();
          this.host.post({ type: "refreshTasks" });
        }
        return;
      default:
        return undefined;
    }
  }

  async _cli(args, opts = {}) {
    const p = this.host.run(args, opts);
    return p.done;
  }

  async refreshProviders() {
    if (this.host.projectState() === "off") {
      this.providers = [];
    } else {
      const res = await this._cli(["providers", "--json"]);
      const rows = lib.parseJson(res.out);
      // Capability registry and model registry: local reads only, no provider call.
      const reg = lib.parseJson((await this._cli(["providers", "registry", "--json"])).out);
      const models = lib.parseJson((await this._cli(["models", "list", "--json"])).out);
      this.providers = lib.withPickers(Array.isArray(rows) ? rows : [], reg, models);
    }
    this.host.post({ type: "providers", rows: this.providers });
  }

  async refreshUsage() {
    if (this.host.projectState() === "off") {
      this.usage = null;
    } else {
      const res = await this._cli(["usage", "--json"]);
      this.usage = lib.parseJson(res.out);
    }
    this.host.post({ type: "usage", data: this.usage });
  }

  async testProvider(name) {
    this.host.post({ type: "providerBusy", name, on: true });
    const res = await this._cli(["providers", "test", name, "--json"]);
    const data = lib.parseJson(res.out) || { ok: false, error: res.out.trim() };
    this.host.post({ type: "providerBusy", name, on: false });
    this.host.post({ type: "toast", text: data.ok ? `${name}: connected` : `${name}: ${data.error || "failed"}` });
    await this.refreshUsage();
  }

  // ---------------------------------------------------------------- sending
  async send(text, provider, mode, test, picks = {}) {
    const raw = String(text || "");
    text = raw.trim();
    if (!text || this.busy) return;
    if (this.host.projectState() === "off") {
      this._add({ role: "system", text: "AgentForge is off for this folder. Switch it on with the status bar first." });
      return;
    }
    if (mode === "create") {
      if (this.host.projectState() === "workspace") {
        return this._add({ role: "error", text: "Open the target repository as a folder to create a file there." });
      }
      const path = String(picks.filePath || "").trim().replace(/\\/g, "/");
      if (!lib.ARTIFACT_EXTENSION.test(path)) {
        return this._add({ role: "error", text: "Enter a project-relative path with a supported extension, such as `docs/guide.md`." });
      }
      return this.artifact(text, { path, content: lib.literalArtifact(raw) }, provider, "create");
    }
    const slash = lib.parseSlash(text);
    if (slash) return this.slash(slash, provider, test);
    if (mode === "plan") return this.plan(text);
    if (mode === "task") return this.task(text, test);
    if (mode === "auto") {
      // Questions get a read-only answer. A request to change something runs as a Task in a worktree and, once
      // verified (tests and independent review), is applied to the folder without another click. Choosing Auto
      // is the owner's standing consent for an uncommitted apply; nothing is ever pushed.
      const art = this.host.fileExists ? lib.artifactRequest(raw) : null;
      if (!art && !lib.wantsChange(text)) return this.ask(text, provider, picks);
      if (this.host.projectState() === "workspace") return this.plan(text);
      if (art && !this.host.fileExists(art.path)) return this.artifact(text, art, provider);
      if (!art && lib.missingArtifactPath(text)) {
        this._add({ role: "user", text, mode: "auto" });
        return this._add({
          role: "system",
          text: "Give the new file a project-relative path, such as `docs/guide.md`.",
          actions: [{ label: "Create file", message: { type: "createFileDraft", text } }],
        });
      }
      this._add({ role: "system", text: "Auto: this asks for a change, so it runs as a Task and is applied when verified." });
      return this.task(text, test, true);
    }
    return this.ask(text, provider, picks);
  }

  async slash({ command, rest }, provider, test) {
    if (command === "/help") {
      const lines = Object.entries(lib.SLASH).map(([k, v]) => `\`${k}\` ${v}`);
      this._add({
        role: "system",
        text:
          "**Ask** sends a read-only message (the agent can read the project but not change it).\n" +
          "**Create file** writes one new file at the path you enter. Paste its contents in a fenced block or describe what it should contain.\n" +
          "**Plan** turns a request into a plan across repositories. **Task** changes code in an isolated " +
          "worktree with tests and an independent review; nothing is merged.\n\n" +
          lines.join("\n"),
      });
      return;
    }
    if (command === "/clear") {
      this._newSession();
      this._save();
      return this.push();
    }
    if (command === "/usage") {
      await this.refreshUsage();
      return this.host.post({ type: "showTab", tab: "usage" });
    }
    if (command === "/providers") {
      await this.refreshProviders();
      return this.host.post({ type: "showTab", tab: "providers" });
    }
    if (command === "/status") {
      const args = this.host.projectState() === "workspace" ? ["workspace", "status"] : ["status"];
      return this._runShown(args, "status");
    }
    if (!rest) return this._add({ role: "error", text: `Usage: ${lib.SLASH[command]}` });
    if (command === "/plan") return this.plan(rest);
    if (command === "/task") return this.task(rest, test);
    return this.ask(rest, provider);
  }

  _begin(label, stoppable = true) {
    this.busy = { label, since: this.busy?.since ?? this.host.now(), stoppable };
    this.host.post({ type: "busy", on: true, ...this.busy });
  }

  _end() {
    this.current = null;
    this.busy = null;
    this.host.post({ type: "busy", on: false });
  }

  async ask(text, provider, picks = {}) {
    this._add({ role: "user", text });
    const s = this.session();
    // "auto" keeps talking to the provider that answered last when it has a session to continue.
    // A stateless answer (no session id) leaves the choice to the Kernel's Auto classifier again.
    const sticky = provider === "auto" && s.lastProvider && s.providerSessions[s.lastProvider];
    const chosen = sticky ? s.lastProvider : provider;
    const args = ["chat", "-", "--provider", chosen, "--session", s.id, "--stream"];
    if (s.providerSessions[chosen]) args.push("--resume", s.providerSessions[chosen]);
    // The model and effort pickers only apply to a provider the user named (Auto lets the router choose).
    if (provider !== "auto" && picks.model) args.push("--model", picks.model);
    if (provider !== "auto" && picks.effort) args.push("--effort", picks.effort);
    // Provider features: with Auto the router only picks a provider that supports them.
    for (const img of picks.images || []) args.push("--image", img);
    if (picks.web) args.push("--search");
    this._begin(chosen === "auto" ? "AgentForge" : chosen);
    const started = this.host.now();
    const live = this._add({ role: "assistant", text: "", provider: chosen === "auto" ? "" : chosen, live: true, activity: [] });
    let data = null;
    let pending = "";
    let timer = null;
    const flush = () => {
      timer = null;
      this.host.post({ type: "live", message: live });
    };
    const later = () => {
      if (!timer) timer = setTimeout(flush, 60); // at most ~16 repaints a second
    };
    const onEvent = (ev) => {
      if (ev.type === "start") {
        live.provider = ev.provider;
        live.model = ev.model || undefined;
      } else if (ev.type === "text") {
        if (live.first_s === undefined) live.first_s = Math.round((this.host.now() - started) / 100) / 10;
        live.text += ev.text;
      } else if (ev.type === "turn") {
        if (live.text && !live.text.endsWith("\n\n")) live.text += "\n\n";
      } else if (ev.type === "tool" || ev.type === "status") {
        live.activity.push(ev.type === "tool" ? `${ev.name}${ev.detail ? " " + ev.detail : ""}` : ev.text);
        live.activity = live.activity.slice(-40);
      } else if (ev.type === "done") {
        data = ev;
        return;
      }
      later();
    };
    this.current = this.host.run(args, {
      input: text,
      onData: (chunk) => {
        pending += chunk;
        const lines = pending.split("\n");
        pending = lines.pop();
        for (const line of lines) {
          const ev = lib.parseEvent(line);
          if (ev) onEvent(ev);
        }
      },
    });
    const res = await this.current.done;
    if (timer) clearTimeout(timer);
    const tail = lib.parseEvent(pending);
    if (tail) onEvent(tail);
    this._end();
    delete live.live;
    live.elapsed_s = Math.round((this.host.now() - started) / 100) / 10;
    if (res.code === 130) {
      if (!live.text) Object.assign(live, { role: "system", text: "Stopped." });
      else live.text += "\n\n_(stopped)_";
    } else if (!data) {
      Object.assign(live, { role: "error", text: res.out.trim() || "No answer." });
    } else if (!data.ok) {
      Object.assign(live, { role: "error", text: data.error || "The provider failed.", provider: data.provider });
    } else {
      if (data.context) this.host.post({ type: "context", data: data.context });
      if (data.session_id) s.providerSessions[data.provider] = data.session_id;
      s.lastProvider = data.provider;
      Object.assign(live, {
        text: data.text || live.text,
        provider: data.provider,
        model: data.model || live.model,
        usage: data.usage,
      });
      Object.assign(live, lib.answerTimes(live.elapsed_s, data));
    }
    this._save();
    this.host.post({ type: "replace", message: live });
    if (data && data.ok) await this.refreshUsage();
  }

  async plan(text) {
    if (this.host.projectState() !== "workspace") {
      return this._add({
        role: "error",
        text: "Plan needs a multi-repo workspace. Run “AgentForge: Make This Folder a Multi-Repo Workspace”.",
      });
    }
    this._add({ role: "user", text, mode: "plan" });
    this._begin("planner");
    this.current = this.host.run(["workspace", "ask", text]);
    const res = await this.current.done;
    this._end();
    if (res.code === 130) return this._add({ role: "system", text: "Stopped." });
    if (res.code !== 0) return this._add({ role: "error", text: res.out.trim() || "Planning failed." });
    const path = lib.parsePlanPath(res.out);
    if (!path) return this._add({ role: "error", text: res.out.trim() || "Planning failed." });
    const plan = res.out.slice(res.out.indexOf(path) + path.length).split("Nothing has run yet")[0].trim();
    this._add({
      role: "assistant",
      provider: "planner",
      text: `Plan saved to \`${path}\`. Nothing has run yet. Check it, edit it if needed, then run it.\n\n\`\`\`toml\n${plan}\n\`\`\``,
      actions: [
        { label: "Run this plan", message: { type: "runPlan", path } },
        { label: "Open plan", message: { type: "openFile", path } },
      ],
    });
    await this.refreshUsage();
  }

  async task(text, test, autoApply = false) {
    if (this.host.projectState() === "workspace") return this.plan(text);
    if (!String(test || "").trim() && lib.docsOnly(text)) {
      test = lib.NO_TEST_CHECK;
      this._add({
        role: "system",
        text: "Documentation-only change: checked by the independent review and `git diff --check`, not the project tests.",
      });
    }
    if (!String(test || "").trim() && this.host.suggestTest) {
      const guess = this.host.suggestTest();
      if (guess) {
        test = guess;
        this._add({ role: "system", text: `No test command given, so this task uses \`${guess}\` (found in this project).` });
      }
    }
    if (!String(test || "").trim()) {
      // Docs or other changes with no test to run: the independent review is the real check. `git diff --check`
      // still fails on conflict markers and whitespace errors, so the task cannot pass on a broken file.
      test = lib.NO_TEST_CHECK;
      this._add({
        role: "system",
        text: "No test command found, so this task is checked by the independent review and `git diff --check` only.",
      });
    }
    let spec;
    try {
      const review = this.host.reviewOn ? this.host.reviewOn() !== false : true;
      spec = lib.taskToml(text, String(test || "").split(/\n|;;/), this.host.now(), { review });
      if (!review)
        this._add({
          role: "system",
          text: "Independent review is off (setting `agentforge.independentReview`): only the tests and checks run.",
        });
    } catch (err) {
      return this._add({ role: "error", text: `${err.message} Fill in the test command box (for example: pytest -q).` });
    }
    this._add({ role: "user", text, mode: "task" });
    const file = this.host.writeFile(`.agentforge/tasks/${spec.id}.toml`, spec.body);
    return this.runFile(file, false, spec.id, autoApply);
  }

  // Auto mode, one new txt/md/json/csv/html file: no author session, no project tests, no review loop. The file is
  // validated and committed on its own branch, then applied like a verified Task (nothing is pushed).
  async artifact(text, art, provider, mode = "auto") {
    if (this.busy) return;
    this._add({ role: "user", text, mode });
    const write = art.content !== null;
    this._add({
      role: "system",
      text: write
        ? `Creating \`${art.path}\` from the content you supplied.`
        : `Generating content for \`${art.path}\`.`,
    });
    // Office files are built from a JSON spec: fenced content for them is the spec, not the file.
    const office = /\.(docx|xlsx|pptx|pdf)$/i.test(art.path);
    const cliPath = art.path.startsWith("-") ? "./" + art.path : art.path;
    const args = write
      ? ["artifact", office ? "build" : "write", cliPath, "--from", "-", "--objective", `Create ${art.path}`, "--json"]
      : ["artifact", "generate", cliPath, "-", "--provider", provider || "auto", "--json"];
    this._begin(write ? "artifact" : "artifact (AI)");
    try {
      this.current = this.host.run(args, { input: write ? art.content : text });
      const res = await this.current.done;
      this.current = null;
      const data = lib.parseJson(res.out) || {};
      if (res.code === 130) return this._add({ role: "system", text: "Stopped." });
      if (res.code !== 0 || !data.ok || !data.task_id) {
        return this._add({ role: "error", text: `Could not create \`${art.path}\`. ${data.error || res.out.trim() || "The kernel returned no artifact."}` });
      }
      const validation = data.validation === "basic" ? "basic format check" : "format checked";
      this._add({
        role: "system",
        text: `Created \`${data.path}\` on branch \`${data.branch}\` (${data.format}, ${data.bytes} bytes, ${validation}).`,
        ...(!this.host.applyTask ? { actions: lib.verifiedActions(data.task_id) } : {}),
      });
      if (this.host.applyTask) await this._autoApply(data.task_id, data.path);
    } catch (err) {
      this._add({ role: "error", text: `Could not create \`${art.path}\`. ${err.message || err}` });
    } finally {
      this._end();
      this.host.post({ type: "refreshTasks" });
    }
    if (!write) await this.refreshUsage();
  }

  // The changed-files card of a task (click a file to see its diff). Empty when the list is not available.
  async _files(taskId) {
    try {
      const res = await this.host.run(["changes", taskId, "--json"], {}).done;
      if (res.code !== 0) return {};
      const files = lib.fileRows(JSON.parse(res.out));
      return files.length ? { files, taskId } : {};
    } catch {
      return {};
    }
  }

  // Auto mode: the changes are written into the folder as uncommitted changes. Nothing is committed: the owner
  // reviews them in Source Control and commits them.
  async _autoApply(taskId, path) {
    this._begin("Applying changes", false);
    let res;
    try {
      res = await this.host.applyTask(taskId, true);
    } catch (err) {
      res = { code: 1, out: err.message || String(err) };
    }
    const files = await this._files(taskId);
    if (res?.code !== 0) {
      this._add({
        role: "error",
        text: `Could not apply \`agentforge/${taskId}\`. ${res?.out?.trim() || "The editor returned no apply result."}\n\nThe changes are available on the task branch.`,
        actions: [
          { label: "Retry apply", message: { type: "retryApply", id: taskId, path } },
          { label: "Review changes", message: { type: "reviewChanges", id: taskId } },
        ],
        ...files,
      });
      return;
    }
    const hook = res.out?.match(/^post_apply hook FAILED[^\r\n]*\r?\n[\s\S]*/m);
    this._add({
      role: "system",
      text: (path ? `Saved \`${path}\` in your project folder.` : "Applied the task to your project folder.") +
        " The changes are uncommitted in Source Control." + (hook ? "\n\n" + hook[0].trim() : ""),
      actions: [
        ...(path ? [{ label: "Open file", message: { type: "openGeneratedFile", path } }] : []),
        { label: "Review changes", message: { type: "reviewChanges", id: taskId } },
        { label: "Undo apply", message: { type: "unapplyTask", id: taskId } },
      ],
      ...files,
      applied: true,
    });
  }

  async runFile(path, multi, taskId, autoApply = false) {
    if (this.busy) return;
    const args = multi ? ["workspace", "run", path] : ["run", path];
    return this._runShown(args, multi ? "workspace run" : "task", taskId, autoApply);
  }

  async _runShown(args, label, taskId, autoApply = false) {
    this._begin(label);
    try {
      await this._runTaskOutput(args, label, taskId, autoApply);
    } catch (err) {
      this._add({ role: "error", text: err.message || String(err) });
    } finally {
      this._end();
      this.host.post({ type: "refreshTasks" });
    }
    await this.refreshUsage();
  }

  async _runTaskOutput(args, label, taskId, autoApply) {
    const live = this._add({ role: "log", text: "" });
    this.current = this.host.run(args, {
      onData: (chunk) => {
        live.text += chunk;
        this.host.post({ type: "update", ts: live.ts, text: live.text });
      },
    });
    const res = await this.current.done;
    this.current = null;
    live.text = res.out;
    this._save();
    this.host.post({ type: "update", ts: live.ts, text: live.text });
    const ok = res.code === 0;
    if (res.code === 130 && taskId) {
      // The process tree is gone; record the stop so the task shows as cancelled, not as running forever.
      const c = await this.host.run(["cancel", taskId], {}).done;
      this._add({
        role: "system",
        text: c.code === 0 ? "Stopped and cancelled. The branch is kept; Resume continues it from the task list." : "Stopped. Resume it later from the task list.",
      });
    } else if (res.code === 130) this._add({ role: "system", text: "Stopped. Resume it later from the task list." });
    else if (label !== "status")
      this._add({
        role: ok ? "system" : "error",
        text: ok
          ? taskId && autoApply
            ? `Verified (tests and independent review passed) on branch \`agentforge/${taskId}\`.`
            : taskId
            ? `Verified. The changes are on branch \`agentforge/${taskId}\`. **Review changes** shows each file's ` +
              "diff; **Apply to my folder** writes them as uncommitted changes (Source Control). You commit them."
            : "Verified. Review the branch `agentforge/…` and merge it yourself."
          : "The run stopped before it was verified. The log above says why; resume it from the task list.",
        ...(ok && taskId && !autoApply ? { actions: lib.verifiedActions(taskId), ...(await this._files(taskId)) } : {}),
      });
    if (ok && taskId && autoApply && this.host.applyTask) await this._autoApply(taskId);
  }

  stop() {
    if (this.current) this.current.kill();
  }
}

module.exports = { ChatController };
