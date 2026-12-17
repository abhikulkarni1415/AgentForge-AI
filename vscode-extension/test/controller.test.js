"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const cp = require("child_process");
const lib = require("../lib");
const { ChatController } = require("../controller");

function fakeHost({ state = "on", replies = [] } = {}) {
  const host = {
    calls: [],
    posted: [],
    saved: undefined,
    files: {},
    projectStateValue: state,
    t: 1000,
    run(args, opts = {}) {
      host.calls.push({ args, input: opts.input });
      const reply = replies.length ? replies.shift() : { code: 0, out: "{}" };
      if (opts.onData && reply.out) opts.onData(reply.out);
      return { done: Promise.resolve(reply), kill() { host.killed = true; } };
    },
    load: () => host.saved,
    save: (s) => { host.saved = JSON.parse(JSON.stringify(s)); },
    post: (m) => host.posted.push(m),
    projectState: () => host.projectStateValue,
    writeFile: (rel, text) => { host.files[rel] = text; return "/p/" + rel; },
    now: () => (host.t += 1),
  };
  return host;
}

const lines = (...events) => events.map((e) => JSON.stringify(e)).join("\n") + "\n";
const CHAT_OK = (provider, sid) => ({
  code: 0,
  out: lines(
    { type: "start", provider, model: "sonnet" },
    { type: "text", text: "H" },
    { type: "text", text: "i" },
    { type: "done", ok: true, text: "Hi", provider, session_id: sid, elapsed_s: 1.5, usage: { input_tokens: 10, output_tokens: 2 } },
  ),
});
const USAGE = { code: 0, out: JSON.stringify({ providers: [], total: {} }) };

test("ask sends prompts on stdin and leaves Auto routing and continuity to the kernel", async () => {
  const host = fakeHost({ replies: [CHAT_OK("claude", "abc"), USAGE, CHAT_OK("claude", "abc"), USAGE] });
  const c = new ChatController(host);
  await c.send("hello there", "auto", "ask");
  assert.deepStrictEqual(host.calls[0].args.slice(0, 4), ["chat", "-", "--provider", "auto"]);
  assert.strictEqual(host.calls[0].input, "hello there");
  await c.send("and more", "auto", "ask");
  const second = host.calls[2].args;
  assert.strictEqual(second[second.indexOf("--provider") + 1], "auto");
  assert.ok(!second.includes("--resume"));
  assert.strictEqual(second[second.indexOf("--session") + 1], host.calls[0].args[5]);
  const s = c.session();
  assert.strictEqual(s.title, "hello there");
  assert.deepStrictEqual(s.messages.map((m) => m.role), ["user", "assistant", "user", "assistant"]);
  assert.strictEqual(host.saved.sessions[0].messages.length, 4); // persisted
});

test("auto does not stick to a provider that gave no session, so the next message is classified again", async () => {
  const host = fakeHost({ replies: [CHAT_OK("freellmapi", null), USAGE, CHAT_OK("claude", "abc"), USAGE] });
  const c = new ChatController(host);
  await c.send("hi", "auto", "ask");
  await c.send("explain src/app.py", "auto", "ask");
  const second = host.calls[2].args;
  assert.strictEqual(second[second.indexOf("--provider") + 1], "auto");
  assert.ok(!second.includes("--resume"));
  assert.strictEqual(c.session().lastProvider, "claude");
});

test("errors, off state and stop are shown, not swallowed", async () => {
  const off = fakeHost({ state: "off" });
  const c0 = new ChatController(off);
  await c0.send("hi", "auto", "ask");
  assert.match(c0.session().messages[0].text, /off/);
  assert.strictEqual(off.calls.length, 0);

  const host = fakeHost({
    replies: [{ code: 2, out: lines({ type: "done", ok: false, error: "provider 'x' cannot be used: not installed" }) }, { code: 130, out: "" }],
  });
  const c = new ChatController(host);
  await c.send("hi", "x", "ask");
  assert.strictEqual(c.session().messages[1].role, "error");
  await c.send("again", "x", "ask");
  assert.strictEqual(c.session().messages.at(-1).text, "Stopped.");
});

test("answers stream in: live text, tool activity, time per answer, partial text kept on stop", async () => {
  const stream = {
    code: 0,
    out: lines(
      { type: "start", provider: "claude", model: "sonnet" },
      { type: "tool", name: "Read", detail: "src/calc.py" },
      { type: "turn" },
      { type: "text", text: "add() " },
      { type: "text", text: "subtracts." },
      { type: "done", ok: true, text: "add() subtracts.", provider: "claude", model: "sonnet", session_id: "s1", elapsed_s: 4.2, usage: { input_tokens: 5, output_tokens: 1 } },
    ),
  };
  const host = fakeHost({ replies: [stream, USAGE, { code: 130, out: lines({ type: "text", text: "Partial" }) }] });
  const c = new ChatController(host);
  await c.send("why?", "claude", "ask");
  assert.ok(host.calls[0].args.includes("--stream"));
  const a = c.session().messages.at(-1);
  assert.strictEqual(a.text, "add() subtracts.");
  assert.deepStrictEqual(a.activity, ["Read src/calc.py"]);
  assert.ok(a.elapsed_s >= 0 && a.live === undefined);
  assert.ok(host.posted.some((m) => m.type === "replace" && m.message.ts === a.ts));
  assert.strictEqual(c.session().lastProvider, "claude");
  await c.send("more", "claude", "ask");
  const stopped = c.session().messages.at(-1);
  assert.match(stopped.text, /^Partial/);
  assert.match(stopped.text, /stopped/);
  assert.strictEqual(lib.parseEvent("not json"), null);
  assert.strictEqual(lib.parseEvent('{"no":"type"}'), null);
});

test("answer times use one clock, so first words never come after the total", () => {
  // The CLI ran 47.1s and its first token came at 46.9s; the panel waited 47.4s in all (0.3s Python start-up).
  const t = lib.answerTimes(47.4, { elapsed_s: 47.1, timings: { setup: 0.1, connected: 46.8, first_token: 46.9, total: 47.0 } });
  assert.strictEqual(t.elapsed_s, 47.4);
  assert.strictEqual(t.first_s, 47.2);
  assert.ok(t.first_s <= t.elapsed_s);
  assert.deepStrictEqual(t.timings, { startup: 0.3, setup: 0.4, connected: 47.1, first_token: 47.2, provider_done: 47.3 });
  assert.deepStrictEqual(lib.answerTimes(3, {}), { elapsed_s: 3 }); // an older CLI without timings
});

test("stop ends the whole process tree on Windows and reports 130", async () => {
  const spawned = [];
  const procs = [];
  const fakeSpawn = (cmd, args) => {
    spawned.push([cmd, ...args]);
    const ee = new (require("events"))();
    const stream = () => Object.assign(new (require("events"))(), { end() {} });
    procs.push(ee);
    return Object.assign(ee, { pid: 42, stdout: stream(), stderr: stream(), stdin: stream(), kill() {} });
  };
  const run = lib.spawnCli(fakeSpawn, "python", ["-m", "agentforge"], { platform: "win32" });
  run.kill();
  assert.deepStrictEqual(spawned[1], ["taskkill", "/pid", "42", "/T", "/F"]);
  procs[0].emit("close", 1); // what `taskkill /F` leaves behind
  assert.strictEqual((await run.done).code, 130);
  const failed = lib.spawnCli(fakeSpawn, "python", ["-m", "agentforge"], { platform: "win32" });
  procs.at(-1).emit("close", 1); // a real failure, not a stop, keeps its code
  assert.strictEqual((await failed.done).code, 1);
});

test("slash commands", async () => {
  const host = fakeHost();
  const c = new ChatController(host);
  await c.send("/help", "auto", "ask");
  assert.match(c.session().messages[0].text, /\/plan/);
  await c.send("/plan add otp", "auto", "ask"); // not a workspace
  assert.match(c.session().messages.at(-1).text, /workspace/);
  await c.send('/memory recall "project decisions"', "auto", "ask");
  assert.deepStrictEqual(host.calls.at(-2), {
    args: ["slash", "-"],
    input: '/memory recall "project decisions"',
  });
  assert.ok(!host.calls.some(({ args }) => args.includes("chat")));
  const first = c.session().id;
  await c.send("/clear", "auto", "ask");
  assert.notStrictEqual(c.session().id, first);
});

test("plan mode shows the plan with a run button; task mode runs with or without a test command", async () => {
  const out = "Plan written to /w/.agentforge/plans/otp-1.toml\n\n[task]\nid = \"otp-1\"\n\nNothing has run yet. Check";
  const host = fakeHost({ state: "workspace", replies: [{ code: 0, out }, USAGE] });
  const c = new ChatController(host);
  await c.send("add otp", "auto", "plan");
  const m = c.session().messages.at(-1);
  assert.match(m.text, /id = "otp-1"/);
  assert.deepStrictEqual(m.actions[0].message, { type: "runPlan", path: "/w/.agentforge/plans/otp-1.toml" });

  const single = fakeHost({ replies: [{ code: 0, out: "fix: awaiting_approval" }, USAGE] });
  const c2 = new ChatController(single);
  await c2.send("fix the bug", "auto", "task", "pytest -q");
  const file = Object.keys(single.files)[0];
  assert.match(single.files[file], /acceptance = \["pytest -q"\]/);
  assert.deepStrictEqual(single.calls[0].args, ["run", "/p/" + file]);
  assert.ok(c2.session().messages.some((x) => x.role === "log" && x.text.includes("awaiting_approval")));
});

test("sessions can be switched and deleted", async () => {
  const host = fakeHost();
  const c = new ChatController(host);
  const a = c.session().id;
  await c.handle({ type: "newSession" });
  const b = c.session().id;
  await c.handle({ type: "switchSession", id: a });
  assert.strictEqual(c.session().id, a);
  await c.handle({ type: "deleteSession", id: a });
  assert.strictEqual(c.session().id, b);
});

test("spawnCli streams output, feeds stdin and can be killed", async () => {
  const echo = lib.spawnCli(cp.spawn, process.execPath, ["-e", "process.stdin.pipe(process.stdout)"], { input: "ping" });
  assert.deepStrictEqual(await echo.done, { code: 0, out: "ping" });
  const slow = lib.spawnCli(cp.spawn, process.execPath, ["-e", "setTimeout(()=>{}, 20000)"]);
  slow.kill();
  assert.strictEqual((await slow.done).code, 130);
  const missing = lib.spawnCli(cp.spawn, "definitely-not-a-command-af", []);
  assert.match((await missing.done).out, /Could not start/);
});

test("real CLI round trip: chat with a configured provider and usage per provider", { skip: !process.env.AGENTFORGE_PYTHON }, async () => {
  const py = process.env.AGENTFORGE_PYTHON;
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
  cp.execFileSync("git", ["init", "-q"], { cwd: dir });
  cp.execFileSync(py, ["-m", "agentforge", "-C", dir, "enable"], { env: process.env });
  fs.appendFileSync(path.join(dir, ".agentforge", "config.toml"), '\n[providers.local]\ntype = "fake"\nenabled = true\nrole = "coding"\n');
  const host = fakeHost();
  host.run = (args, { input, onData } = {}) =>
    lib.spawnCli(cp.spawn, py, lib.cliArgs(dir, args), { cwd: dir, env: process.env, input, onData });
  const c = new ChatController(host);
  await c.send("hello", "local", "ask");
  const last = c.session().messages.at(-1);
  assert.strictEqual(last.role, "assistant", JSON.stringify(last));
  assert.strictEqual(last.provider, "local");
  assert.strictEqual(last.usage.input_tokens, 100);
  assert.strictEqual(c.usage.providers[0].provider, "local");
  await c.refreshProviders();
  assert.ok(c.providers.some((p) => p.name === "local" && p.enabled));
});

const CHANGES = { code: 0, out: JSON.stringify([{ path: "src/a.py", added: 3, deleted: 1 }, { path: "logo.png", added: null, deleted: null }]) };

test("a verified task offers Review changes and Apply; a failed one does not", async () => {
  const host = fakeHost({ replies: [{ code: 0, out: "fix: awaiting_approval" }, CHANGES, USAGE] });
  const c = new ChatController(host);
  await c.send("fix the bug", "auto", "task", "pytest -q");
  const id = Object.keys(host.files)[0].split("/").pop().replace(/\.toml$/, "");
  const done = c.session().messages.at(-1);
  assert.deepStrictEqual(done.actions, [
    { label: "Review changes", message: { type: "reviewChanges", id } },
    { label: "Apply to my folder", message: { type: "applyTask", id } },
    { label: "Choose files…", message: { type: "applyFiles", id } },
  ]);
  assert.match(done.text, new RegExp(`agentforge/${id}`));
  assert.match(done.text, /uncommitted/);
  // The changed-files card: one row per file, the click opens the diff.
  assert.strictEqual(done.taskId, id);
  assert.deepStrictEqual(done.files, [
    { path: "src/a.py", added: 3, deleted: 1 },
    { path: "logo.png", added: null, deleted: null },
  ]);
  assert.ok(host.calls.some((x) => x.args[0] === "changes" && x.args[1] === id && x.args[2] === "--json"));

  const bad = fakeHost({ replies: [{ code: 2, out: "fix: failed" }, USAGE] });
  const c2 = new ChatController(bad);
  await c2.send("fix the bug", "auto", "task", "pytest -q");
  assert.strictEqual(c2.session().messages.at(-1).actions, undefined);
});

test("an empty test box uses the project's own test command when one is found", async () => {
  const host = fakeHost({ replies: [{ code: 0, out: "x: awaiting_approval" }, USAGE] });
  host.suggestTest = () => "npm test";
  const c = new ChatController(host);
  await c.send("fix the bug", "auto", "task", "");
  const file = Object.keys(host.files)[0];
  assert.match(host.files[file], /acceptance = \["npm test"\]/);
  assert.ok(c.session().messages.some((m) => m.role === "system" && m.text.includes("npm test")));
  const none = fakeHost({ replies: [{ code: 0, out: "x: awaiting_approval" }, USAGE] });
  none.suggestTest = () => null;
  const c2 = new ChatController(none);
  await c2.send("write docs/USAGE.md", "auto", "task", "");
  const f2 = Object.keys(none.files)[0];
  assert.match(none.files[f2], /acceptance = \["git diff --check"\]/);
  assert.ok(c2.session().messages.some((m) => m.role === "system" && m.text.includes("independent review")));
});

test("auto mode: questions stay read-only, change requests run as a Task and are applied when verified", async () => {
  assert.ok(lib.wantsChange("create docs/USAGE.md with install steps"));
  assert.ok(lib.wantsChange("README madhe install section add kar"));
  assert.ok(!lib.wantsChange("how do I add a provider?"));
  assert.ok(!lib.wantsChange("what does runner.py do"));

  const host = fakeHost({ replies: [{ code: 0, out: "x: awaiting_approval" }, USAGE] });
  host.suggestTest = () => null;
  const applied = [];
  host.applyTask = async (id, auto) => {
    applied.push([id, auto]);
    return { code: 0, out: "" };
  };
  const c = new ChatController(host);
  await c.send("create docs/USAGE.md", "auto", "auto", "");
  assert.strictEqual(host.calls[0].args[0], "run");
  const id = Object.keys(host.files)[0].split("/").pop().replace(/\.toml$/, "");
  assert.deepStrictEqual(applied, [[id, true]]);

  const failed = fakeHost({ replies: [{ code: 2, out: "x: failed" }, USAGE] });
  failed.suggestTest = () => null;
  const none = [];
  failed.applyTask = async (i) => none.push(i);
  await new ChatController(failed).send("create docs/USAGE.md", "auto", "auto", "");
  assert.deepStrictEqual(none, []);

  const q = fakeHost({ replies: [CHAT_OK("claude", "s"), USAGE] });
  q.applyTask = async () => assert.fail("a question must not apply anything");
  await new ChatController(q).send("what does this project do?", "auto", "auto", "");
  assert.strictEqual(q.calls[0].args[0], "chat");
});

test("task mode never applies by itself", async () => {
  const host = fakeHost({ replies: [{ code: 0, out: "x: awaiting_approval" }, USAGE] });
  host.applyTask = async () => assert.fail("Task mode needs the Apply click");
  await new ChatController(host).send("fix it", "auto", "task", "pytest -q");
});

test("a docs-only request with an empty test box does not run the project tests", async () => {
  const host = fakeHost({ replies: [{ code: 0, out: "x: awaiting_approval" }, USAGE] });
  host.suggestTest = () => assert.fail("project tests must not be suggested for a docs-only change");
  await new ChatController(host).send("create docs/USAGE.md with a short install guide", "auto", "task", "");
  const file = Object.keys(host.files)[0];
  assert.match(host.files[file], /acceptance = \["git diff --check"\]/);
});

test("auto mode: one new txt/md/json/csv/html file takes the artifact fast path", async () => {
  assert.deepStrictEqual(lib.artifactRequest("create notes.txt with a shopping list"), { path: "notes.txt", content: null });
  assert.deepStrictEqual(lib.artifactRequest('create data.json:\n```json\n{"a": 1}\n```'), { path: "data.json", content: '{"a": 1}\n' });
  assert.strictEqual(lib.artifactRequest("fix README.md"), null);
  assert.strictEqual(lib.artifactRequest("create app.py"), null);
  assert.strictEqual(lib.artifactRequest("create a.md and b.md"), null);
  assert.strictEqual(lib.artifactRequest("what is in data.csv?"), null);

  const ok = { code: 0, out: JSON.stringify({ ok: true, task_id: "artifact-x", path: "data.json", format: "json", bytes: 9, branch: "agentforge/artifact-x", timings: { total: 0.3 } }) };
  const host = fakeHost({ replies: [ok] });
  host.fileExists = () => false;
  const applied = [];
  host.applyTask = async (id, auto) => {
    applied.push([id, auto]);
    return { code: 0, out: "" };
  };
  await new ChatController(host).send('create data.json:\n```json\n{"a": 1}\n```', "auto", "auto", "");
  assert.deepStrictEqual(host.calls[0].args.slice(0, 4), ["artifact", "write", "data.json", "--from"]);
  assert.strictEqual(host.calls[0].input, '{"a": 1}\n');
  assert.deepStrictEqual(applied, [["artifact-x", true]]);

  const gen = fakeHost({ replies: [ok, USAGE] });
  gen.fileExists = () => false;
  gen.applyTask = async () => {};
  await new ChatController(gen).send("create report.md about the release", "auto", "auto", "");
  assert.deepStrictEqual(gen.calls[0].args.slice(0, 4), ["artifact", "generate", "report.md", "-"]);
  assert.strictEqual(gen.calls[0].input, "create report.md about the release");

  const bad = fakeHost({ replies: [{ code: 2, out: JSON.stringify({ ok: false, error: "not valid JSON" }) }] });
  bad.fileExists = () => false;
  bad.applyTask = async () => assert.fail("a failed artifact must not be applied");
  await new ChatController(bad).send("create x.json", "auto", "auto", "");

  const exists = fakeHost({ replies: [{ code: 0, out: "x: awaiting_approval" }, USAGE] });
  exists.fileExists = () => true;
  exists.suggestTest = () => null;
  exists.applyTask = async () => {};
  await new ChatController(exists).send("create notes.txt", "auto", "auto", "");
  assert.strictEqual(exists.calls[0].args[0], "run", "an existing file is changed by a Task, not regenerated");
});

test("file routing recognizes README and quoted paths and prompts for a missing name", async () => {
  assert.deepStrictEqual(lib.artifactRequest("create one readme file"), { path: "README.md", content: null });
  assert.deepStrictEqual(lib.artifactRequest('save "docs\\Release Notes.md"'), { path: "docs/Release Notes.md", content: null });
  assert.deepStrictEqual(lib.artifactRequest("create docs/café.md"), { path: "docs/café.md", content: null });
  assert.strictEqual(lib.artifactRequest("how can I create a README?"), null);
  assert.strictEqual(lib.artifactRequest('create a.md and "config.ini"'), null);
  assert.strictEqual(lib.artifactRequest("create docs/Release Notes.md"), null);
  assert.ok(lib.missingArtifactPath("create docs/Release Notes.md"));
  assert.ok(lib.missingArtifactPath("create one knowledge graph html visualization"));
  assert.ok(!lib.missingArtifactPath("create analytics.py and a markdown file"));
  const host = fakeHost();
  host.fileExists = () => false;
  const c = new ChatController(host);
  await c.send("create one markdown file", "auto", "auto");
  assert.strictEqual(host.calls.length, 0);
  assert.deepStrictEqual(c.session().messages.at(-1).actions[0].message, {
    type: "createFileDraft", text: "create one markdown file",
  });
});

test("Create file waits for apply and keeps the error and recovery actions in the same chat", async () => {
  const host = fakeHost({ replies: [
    { code: 0, out: JSON.stringify({ ok: true, task_id: "artifact-x", path: "-guide.md", format: "md", bytes: 38, branch: "agentforge/artifact-x" }) },
    CHANGES,
  ] });
  let finish;
  host.applyTask = () => new Promise((resolve) => { finish = resolve; });
  const c = new ChatController(host);
  const original = c.session().id;
  const pending = c.send("````md\n# Usage\n```sh\necho test\n```\n\n````", "auto", "create", "", { filePath: "-guide.md" });
  await Promise.resolve();
  assert.strictEqual(c.snapshot().operation.stoppable, false);
  assert.equal(c.session().messages.some((m) => m.applied || m.actions), false);
  await c.handle({ type: "newSession" });
  assert.strictEqual(c.session().id, original);
  assert.deepStrictEqual(host.calls[0].args.slice(0, 4), ["artifact", "write", "./-guide.md", "--from"]);
  assert.strictEqual(host.calls[0].input, "# Usage\n```sh\necho test\n```\n\n");
  finish({ code: 1, out: "A local file already exists at that path." });
  await pending;
  const last = c.session().messages.at(-1);
  assert.equal(last.role, "error");
  assert.match(last.text, /local file already exists/);
  assert.deepStrictEqual(last.actions.map((a) => a.message.type), ["retryApply", "reviewChanges"]);
  assert.equal(c.snapshot().busy, false);
  host.applyTask = async (id, auto) => {
    assert.equal(id, "artifact-x");
    assert.equal(auto, true);
    return { code: 0, out: "Applied" };
  };
  await c.handle(last.actions[0].message);
  assert.deepStrictEqual(c.session().messages.at(-1).actions[0].message, { type: "openGeneratedFile", path: "-guide.md" });
  assert.equal(c.snapshot().busy, false);
});

test("Create file retries a real Git conflict, saves and undoes without a provider or commit", { skip: !process.env.AGENTFORGE_PYTHON }, async (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-file-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const git = (...args) => cp.execFileSync("git", args, { cwd: dir, encoding: "utf8" }).trim();
  git("init", "-q", "-b", "main");
  git("config", "user.name", "AgentForge Test");
  git("config", "user.email", "testing@example.invalid");
  git("config", "core.autocrlf", "true");
  git("commit", "-qm", "initial", "--allow-empty");
  const before = git("rev-parse", "HEAD");
  const host = fakeHost();
  host.run = (args, { input, onData } = {}) => lib.spawnCli(cp.spawn,
    process.env.AGENTFORGE_PYTHON, lib.cliArgs(dir, args), { cwd: dir, input, onData, env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
  assert.equal((await host.run(["enable"]).done).code, 0);
  const config = path.join(dir, ".agentforge", "config.toml");
  fs.writeFileSync(config, fs.readFileSync(config, "utf8").replace('mode = "uncommitted"', 'mode = "commit"'));
  const filePath = "docs/café notes.md";
  const content = "# Café\n\n```sh\necho test\n```\n";
  const file = path.join(dir, filePath);
  let competingEdit = true;
  host.applyTask = (id, auto) => {
    assert.equal(auto, true);
    if (competingEdit) {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.writeFileSync(file, "Owner draft\n");
    }
    return host.run(["apply", id, "--yes", "--uncommitted"]).done;
  };
  const c = new ChatController(host);
  await c.send("````md\n" + content + "````", "auto", "create", "", { filePath });
  const conflict = c.session().messages.at(-1);
  assert.equal(conflict.role, "error", conflict.text);
  assert.equal(conflict.actions[0].message.type, "retryApply");
  assert.equal(fs.readFileSync(file, "utf8"), "Owner draft\n");
  competingEdit = false;
  fs.unlinkSync(file);
  await c.handle(conflict.actions[0].message);
  const result = c.session().messages.at(-1);
  assert.equal(result.applied, true, result.text);
  assert.deepStrictEqual(result.actions[0].message, { type: "openGeneratedFile", path: filePath });
  assert.equal(fs.readFileSync(file, "utf8").replace(/\r\n/g, "\n"), content);
  assert.equal(git("rev-parse", "HEAD"), before);
  assert.equal(git("diff", "--cached", "--name-only"), "");
  const id = result.actions.find((a) => a.message.type === "unapplyTask").message.id;
  assert.equal((await host.run(["unapply", id, "--yes"]).done).code, 0);
  assert.equal(fs.existsSync(file), false);
});

test("model and effort pickers go to a named provider only, and the context gauge is posted", async () => {
  const done = {
    code: 0,
    out: lines({
      type: "done", ok: true, text: "ok", provider: "claude", session_id: "s1",
      context: { turns: 1, context_tokens: 50000, window: 200000, native_compactions: 0, resets: 0 },
    }),
  };
  const host = fakeHost({ replies: [done, USAGE, CHAT_OK("claude", "s2"), USAGE] });
  const c = new ChatController(host);
  await c.send("explain", "claude", "ask", "", { model: "sonnet", effort: "high" });
  const a = host.calls[0].args;
  assert.strictEqual(a[a.indexOf("--model") + 1], "sonnet");
  assert.strictEqual(a[a.indexOf("--effort") + 1], "high");
  assert.deepStrictEqual(host.posted.find((m) => m.type === "context").data.window, 200000);
  await c.send("again", "auto", "ask", "", { model: "sonnet", effort: "high" });
  const b = host.calls[2].args;
  assert.ok(!b.includes("--model") && !b.includes("--effort"), "Auto never forwards picker values");
});

test("providers refresh adds picker data from the capability and model registries", async () => {
  const rows = [{ name: "claude", enabled: true, supported: true }, { name: "agy", enabled: true, supported: true }];
  const reg = [
    { name: "claude", capabilities: { "reasoning.effort": { status: "supported", values: ["low", "high"] }, "model.select": { status: "supported" } } },
    { name: "agy", capabilities: { "reasoning.effort": { status: "unsupported" }, "model.select": { status: "supported" } } },
  ];
  const models = [
    { provider: "agy", model_id: "m-1", enabled: true, lifecycle: "active" },
    { provider: "agy", model_id: "m-old", enabled: true, lifecycle: "retired" },
  ];
  const host = fakeHost({
    replies: [{ code: 0, out: JSON.stringify(rows) }, { code: 0, out: JSON.stringify(reg) }, { code: 0, out: JSON.stringify(models) }],
  });
  const c = new ChatController(host);
  await c.refreshProviders();
  assert.deepStrictEqual(host.calls.map((x) => x.args.slice(0, 2)), [["providers", "--json"], ["providers", "registry"], ["models", "list"]]);
  const out = host.posted.find((m) => m.type === "providers").rows;
  assert.deepStrictEqual(out[0].efforts, ["low", "high"]);
  assert.deepStrictEqual(out[1].efforts, []);
  assert.deepStrictEqual(out[1].models, ["m-1"]);
});

test("an older CLI without the registry leaves the pickers off instead of guessing", () => {
  const out = lib.withPickers([{ name: "claude" }], null, null);
  assert.deepStrictEqual(out[0].efforts, []);
  assert.strictEqual(out[0].model_select, false);
  const codex = lib.withPickers([{ name: "codex" }], [{ name: "codex", capabilities: { "reasoning.effort": { status: "supported" } } }], []);
  assert.deepStrictEqual(codex[0].efforts, ["low", "medium", "high"]);
});

test("stopping a task run records the task as cancelled (branch kept)", async () => {
  const host = fakeHost({ replies: [{ code: 130, out: "partial log" }, { code: 0, out: "cancelled t1" }] });
  const c = new ChatController(host);
  await c.runFile("/p/t1.toml", false, "t1");
  const cancel = host.calls.find((x) => x.args[0] === "cancel");
  assert.deepStrictEqual(cancel && cancel.args, ["cancel", "t1"]);
  assert.ok(c.session().messages.some((m) => /cancelled/.test(m.text || "")));
});

test("cancelled tasks can be resumed from the task list", () => {
  assert.strictEqual(lib.contextValue({ id: "t1", status: "cancelled" }), "resumable");
});

test("per-file accept rows come from `changes --json`", () => {
  const rows = lib.changeItems([
    { path: "src/a.py", added: 3, deleted: 1 },
    { path: "logo.png", added: null, deleted: null },
  ]);
  assert.deepStrictEqual(rows.map((r) => [r.label, r.description, r.picked]), [
    ["src/a.py", "+3 -1", true],
    ["logo.png", "binary", true],
  ]);
});

test("an auto-applied task writes uncommitted changes and offers Review and Undo", async () => {
  const host = fakeHost({ replies: [{ code: 0, out: "verified" }, CHANGES] });
  const applied = [];
  host.applyTask = async (id, auto) => {
    applied.push([id, auto]);
    return { code: 0, out: "" };
  };
  const c = new ChatController(host);
  await c.runFile("/p/t2.toml", false, "t2", true);
  const auto = c.session().messages.find((m) => m.applied);
  assert.match(auto.text, /changes are uncommitted/);
  assert.deepStrictEqual(auto.actions, [
    { label: "Review changes", message: { type: "reviewChanges", id: "t2" } },
    { label: "Undo apply", message: { type: "unapplyTask", id: "t2" } },
  ]);
  assert.strictEqual(auto.files.length, 2);
  assert.deepStrictEqual(applied, [["t2", true]]);
  // Auto applies by itself, so the verified line does not tell the owner to click Apply.
  const verified = c.session().messages.find((m) => /^Verified/.test(m.text || ""));
  assert.doesNotMatch(verified.text, /Apply to my folder/);
});

test("review picker: accept all, accept chosen, reject, then one diff row per file", () => {
  const items = lib.reviewItems("t9", lib.fileRows(JSON.parse(CHANGES.out)));
  assert.deepStrictEqual(items.map((i) => i.action), ["all", "some", "reject", undefined, "diff", "diff"]);
  assert.match(items[0].description, /nothing committed/);
  assert.deepStrictEqual(items.slice(4).map((i) => [i.path, i.description, i.binary]), [
    ["src/a.py", "+3 -1", false],
    ["logo.png", "binary", true],
  ]);
  const q = lib.gitQuery("agentforge/t9", "docs/a b&c.md");
  assert.deepStrictEqual(lib.parseGitQuery(q), { ref: "agentforge/t9", path: "docs/a b&c.md" });
});

test("images and web search are passed to `chat` as provider features", async () => {
  const host = fakeHost({ replies: [CHAT_OK("codex", "s9")] });
  const c = new ChatController(host);
  await c.handle({ type: "send", text: "what is in this picture?", provider: "auto", mode: "ask", images: ["/p/a.png"], web: true });
  const args = host.calls.find((x) => x.args[0] === "chat").args;
  assert.deepStrictEqual(args.slice(args.indexOf("--image"), args.indexOf("--image") + 2), ["--image", "/p/a.png"]);
  assert.ok(args.includes("--search"));
});

test("the artifact fast path also takes svg, xml, yaml and mermaid files", () => {
  for (const f of ["logo.svg", "data/feed.xml", "ci/config.yaml", "docs/flow.mmd", "report.docx", "plan.pdf"]) {
    assert.strictEqual(lib.artifactRequest(`create ${f} with a simple example`).path, f);
  }
  assert.strictEqual(lib.artifactRequest("update ci/config.yaml to add a job"), null);
});

test("fenced content for an office file is sent to `artifact build` as its JSON spec", async () => {
  const host = fakeHost({ replies: [{ code: 0, out: JSON.stringify({ ok: true, path: "r.docx", format: "docx", bytes: 9, branch: "agentforge/a", task_id: "a" }) }] });
  host.applyTask = async () => {};
  const c = new ChatController(host);
  await c.artifact("create r.docx", { path: "r.docx", content: '{"blocks":[{"paragraph":"x"}]}\n' }, "auto");
  assert.deepStrictEqual(host.calls[0].args.slice(0, 3), ["artifact", "build", "r.docx"]);
});

test("workflow run ids are accepted by the CLI", () => {
  const id = lib.workflowRunId("bug fix/x", 1700000000000);
  assert.match(id, /^[\w.-]{1,80}$/);
  assert.ok(id.startsWith("bug-fix-x-"));
});

test("independent review can be switched off by the owner's setting", async () => {
  const host = fakeHost({ replies: [{ code: 0, out: "ok" }] });
  host.reviewOn = () => false;
  host.suggestTest = () => "pytest -q";
  const c = new ChatController(host);
  await c.send("fix the bug", "auto", "task", "");
  const toml = Object.values(host.files)[0];
  assert.match(toml, /require_review = false/);
  assert.ok(c.session().messages.some((m) => /Independent review is off/.test(m.text || "")));
  // default: review stays on
  assert.doesNotMatch(lib.taskToml("x y", ["pytest -q"], 1).body, /require_review/);
});
