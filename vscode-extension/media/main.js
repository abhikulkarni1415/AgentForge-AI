// AgentForge panel (runs inside the VS Code webview). It only renders state and posts user actions.
(function () {
  const vscode = acquireVsCodeApi();
  const $ = (s) => document.querySelector(s);
  let state = { messages: [], sessions: [], providers: [], usage: null, projectState: "off" };
  let busyTimer = null;
  const saved = vscode.getState() || {};

  // ---------------------------------------------------------------- tiny, safe markdown
  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  }
  function inline(s) {
    return s
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\n/g, "<br>");
  }
  function md(text) {
    const parts = String(text || "").split(/```[a-zA-Z0-9_-]*\n?/);
    return parts.map((p, i) => (i % 2 ? `<pre><code>${esc(p.replace(/\n$/, ""))}</code></pre>` : inline(esc(p)))).join("");
  }
  function tokenLine(u) {
    const extra = [];
    if (u.cache_read_tokens) extra.push("cache read " + tokens(u.cache_read_tokens));
    if (u.cache_write_tokens) extra.push("cache write " + tokens(u.cache_write_tokens));
    return `in ${tokens(u.input_tokens)}${extra.length ? " (+" + extra.join(", ") + ")" : ""} · out ${tokens(u.output_tokens)}`;
  }
  function tokens(n) {
    if (n === null || n === undefined) return "unknown";
    if (n >= 1e6) return (n / 1e6).toFixed(1) + "M";
    if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
    return String(n);
  }

  // ---------------------------------------------------------------- tabs
  function showTab(name) {
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + name));
    vscode.setState({ ...vscode.getState(), tab: name });
    if (name === "usage") vscode.postMessage({ type: "refreshUsage" });
    if (name === "providers") vscode.postMessage({ type: "refreshProviders" });
  }
  document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

  // ---------------------------------------------------------------- chat
  function renderMessage(m) {
    const div = document.createElement("div");
    div.className = "msg " + m.role;
    div.dataset.ts = m.ts;
    if (m.role === "log") div.innerHTML = `<pre>${esc(m.text || "")}</pre>`;
    else div.innerHTML = activityHtml(m) + `<div class="body">${md(m.text)}${m.live && m.text ? '<span class="cursor">▍</span>' : ""}</div>`;
    if (m.live && !m.text && !m.activity?.length) div.hidden = true;
    if (m.live) div.classList.add("live");
    if ((m.role === "assistant" && !m.live) || (m.role === "error" && m.provider)) {
      const u = m.usage || {};
      const meta = document.createElement("div");
      meta.className = "meta";
      const time =
        m.elapsed_s !== undefined && m.elapsed_s !== null
          ? `<span title="${esc(timeTitle(m))}">${m.elapsed_s}s${m.first_s !== undefined ? " · first " + m.first_s + "s" : ""}</span>`
          : "";
      meta.innerHTML =
        `<span>${esc(m.provider || "")}${m.model ? " · " + esc(m.model) : ""}</span>` +
        time +
        (m.usage ? `<span title="in = uncached input; cache read/write are counted separately">${tokenLine(u)}</span>` : "");
      const copy = document.createElement("button");
      copy.className = "icon-btn";
      copy.title = "Copy";
      copy.textContent = "⧉";
      copy.onclick = () => navigator.clipboard.writeText(m.text || "");
      meta.appendChild(copy);
      div.appendChild(meta);
    }
    if (m.files && m.files.length) {
      const box = document.createElement("div");
      box.className = "files";
      const head = document.createElement("div");
      head.className = "files-head";
      head.textContent = `${m.files.length} file${m.files.length === 1 ? "" : "s"} changed`;
      box.appendChild(head);
      m.files.slice(0, 40).forEach((f) => {
        const b = document.createElement("button");
        b.className = "file";
        const binary = f.added === null || f.added === undefined;
        b.title = binary ? (m.applied ? "Open file" : "Binary file") : "Open the diff";
        const counts =
          binary
            ? '<span class="bin">binary</span>'
            : `<span class="add">+${f.added}</span><span class="del">-${f.deleted}</span>`;
        b.innerHTML = `<span class="path">${esc(f.path)}</span>${counts}`;
        b.disabled = binary && !m.applied;
        b.onclick = () => vscode.postMessage({ type: binary ? "openGeneratedFile" : "openDiff", id: m.taskId, path: f.path });
        box.appendChild(b);
      });
      if (m.files.length > 40) {
        const more = document.createElement("div");
        more.className = "files-head";
        more.textContent = `… and ${m.files.length - 40} more (Review changes lists them all)`;
        box.appendChild(more);
      }
      div.appendChild(box);
    }
    if (m.actions && m.actions.length) {
      const row = document.createElement("div");
      row.className = "actions";
      m.actions.forEach((a, i) => {
        const b = document.createElement("button");
        b.className = i === 0 ? "primary" : "secondary";
        b.textContent = a.label;
        b.onclick = () => {
          if (a.message.type !== "createFileDraft") return vscode.postMessage(a.message);
          if (state.busy) return;
          $("#mode").value = "create";
          $("#mode").dispatchEvent(new Event("change"));
          if (!$("#prompt").value.trim()) $("#prompt").value = a.message.text;
          autosize();
          $("#file-path").focus();
        };
        row.appendChild(b);
      });
      div.appendChild(row);
    }
    return div;
  }

  // Where the time went, on one clock from the moment you pressed Enter.
  function timeTitle(m) {
    const t = m.timings;
    if (!t) return "Time for the whole answer";
    const rows = [
      ["AgentForge started", t.startup],
      ["set-up done", t.setup],
      ["provider answered (connected)", t.connected],
      ["first words", t.first_token],
      ["provider finished", t.provider_done],
      ["shown to you", m.elapsed_s],
    ].filter((r) => typeof r[1] === "number");
    let text = rows.map((r) => `${r[1]}s  ${r[0]}`).join("\n");
    if (typeof t.connected === "number" && typeof t.startup === "number" && t.connected - t.startup > 5)
      text += "\nMost of the wait was before the provider replied at all: that time is spent at the provider.";
    else if (typeof t.first_token === "number" && typeof t.provider_done === "number" && t.provider_done - t.first_token < 0.3 && t.first_token - (t.connected || 0) > 5)
      text += "\nThe provider sent the whole answer at once at the end (it did not stream).";
    return text;
  }

  // Tool activity ("Read src/app.py", "shell rg add"): the last lines while the answer streams, folded afterwards.
  function activityHtml(m) {
    const a = m.activity || [];
    if (!a.length) return "";
    if (m.live) return `<div class="activity">${a.slice(-4).map((x) => `<div>⎿ ${esc(x)}</div>`).join("")}</div>`;
    return `<details class="activity"><summary>${a.length} step${a.length === 1 ? "" : "s"}</summary>${a.map((x) => `<div>⎿ ${esc(x)}</div>`).join("")}</details>`;
  }

  function replaceMessage(m) {
    const i = state.messages.findIndex((x) => x.ts === m.ts);
    if (i >= 0) state.messages[i] = m;
    const old = document.querySelector(`.msg[data-ts="${m.ts}"]`);
    const box = $("#messages");
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    if (old) old.replaceWith(renderMessage(m));
    if (atBottom) box.scrollTop = box.scrollHeight;
  }

  function renderMessages() {
    const box = $("#messages");
    box.innerHTML = "";
    if (!state.messages.length) {
      const off = state.projectState === "off";
      box.innerHTML = off
        ? '<div class="empty">AgentForge is off for this folder.<br>Click <b>AgentForge: off</b> in the status bar to switch it on.<br><br>Claude Code and Codex keep working as usual.</div>'
        : '<div class="empty"><b>Ask</b> reads your project without changing it.<br><b>Plan</b> splits a change across repositories.<br><b>Task</b> changes code in an isolated worktree, tested and reviewed.<br><br>Type <code>/</code> for commands.</div>';
    }
    state.messages.forEach((m) => box.appendChild(renderMessage(m)));
    box.scrollTop = box.scrollHeight;
  }

  function renderSessions() {
    const sel = $("#session");
    sel.innerHTML = "";
    state.sessions.forEach((s) => {
      const o = document.createElement("option");
      o.value = s.id;
      o.textContent = s.title;
      o.selected = s.id === state.current;
      sel.appendChild(o);
    });
  }

  function renderProviderPicker() {
    const sel = $("#provider");
    const keep = sel.value || saved.provider || "auto";
    sel.innerHTML = '<option value="auto">Auto</option>';
    state.providers
      .filter((p) => p.enabled && p.supported)
      .forEach((p) => {
        const o = document.createElement("option");
        o.value = p.name;
        o.textContent = p.name;
        sel.appendChild(o);
      });
    sel.value = [...sel.options].some((o) => o.value === keep) ? keep : "auto";
    renderModelPickers();
  }

  // Images attached to the next Ask message (paths on this machine; the provider CLI reads them).
  let attachedImages = [];
  function renderImages() {
    const box = $("#images");
    box.innerHTML = "";
    box.hidden = attachedImages.length === 0;
    attachedImages.forEach((p, i) => {
      const chip = document.createElement("button");
      const name = p.split(/[\\/]/).pop();
      chip.className = "chip";
      chip.title = p;
      chip.textContent = name + " ×";
      chip.setAttribute("aria-label", `Remove ${name}`);
      chip.onclick = () => {
        attachedImages.splice(i, 1);
        renderImages();
      };
      box.appendChild(chip);
    });
  }

  // Model and effort apply to Ask messages sent to one named provider. Auto leaves the choice to the router.
  function renderModelPickers() {
    const name = $("#provider").value;
    const p = state.providers.find((x) => x.name === name);
    const model = $("#model");
    const effort = $("#effort");
    const picks = (vscode.getState() || {}).picks || {};
    const mine = picks[name] || {};
    $("#model-list").innerHTML = "";
    effort.innerHTML = '<option value="">Default effort</option>';
    (p?.models || []).forEach((id) => {
      const o = document.createElement("option");
      o.value = id;
      $("#model-list").appendChild(o);
    });
    const efforts = p?.efforts || [];
    efforts.forEach((lvl) => {
      const o = document.createElement("option");
      o.value = lvl;
      o.textContent = lvl;
      effort.appendChild(o);
    });
    model.hidden = model.disabled = !p?.model_select;
    model.value = model.disabled ? "" : mine.model || "";
    effort.hidden = effort.disabled = efforts.length === 0;
    effort.value = efforts.includes(mine.effort) ? mine.effort : "";
  }

  function savePicks() {
    const st = vscode.getState() || {};
    const picks = { ...(st.picks || {}) };
    picks[$("#provider").value] = { model: $("#model").value.trim(), effort: $("#effort").value };
    vscode.setState({ ...st, picks });
  }

  function renderContext(c) {
    const el = $("#context");
    if (!c || !c.window || c.context_tokens === null || c.context_tokens === undefined) {
      el.textContent = "";
      return;
    }
    const pct = Math.round((100 * c.context_tokens) / c.window);
    el.textContent = `Context ${pct}% of ${tokens(c.window)}` + (c.resets ? ` · ${c.resets} fresh start(s)` : "");
    el.className = pct >= 60 ? "warn" : "";
  }

  function setBusy(on, label, since, stoppable = true) {
    clearInterval(busyTimer);
    $("#status").hidden = !on;
    $("#send").textContent = on ? "■" : "↑";
    $("#send").title = on ? (stoppable ? "Stop (Esc)" : label || "Working") : "Send (Enter)";
    $("#send").setAttribute("aria-label", $("#send").title);
    $("#send").disabled = on && !stoppable;
    for (const control of ["#session", "#new", "#delete"]) $(control).disabled = on;
    if (!on) return;
    const start = since || Date.now();
    $("#status-label").textContent = label || "Working";
    const tick = () => {
      const secs = Math.max(0, Math.floor((Date.now() - start) / 1000));
      $("#status-time").textContent = `${secs}s`;
    };
    tick();
    busyTimer = setInterval(tick, 1000);
  }

  function send() {
    if (state.busy) return;
    const text = $("#prompt").value;
    if (!text.trim()) return;
    const mode = $("#mode").value;
    const filePath = $("#file-path").value.trim();
    if (mode === "create" && !filePath) {
      $("#file-path").focus();
      toast("Enter a file path, such as docs/guide.md.");
      return;
    }
    vscode.postMessage({
      type: "send",
      text,
      provider: $("#provider").value,
      model: $("#model").disabled ? "" : $("#model").value.trim(),
      effort: $("#effort").disabled ? "" : $("#effort").value,
      images: attachedImages.slice(),
      web: $("#web").checked,
      mode,
      filePath,
      test: "",
    });
    attachedImages = [];
    renderImages();
    $("#prompt").value = "";
    autosize();
  }

  function autosize() {
    const t = $("#prompt");
    t.style.height = "auto";
    t.style.height = Math.min(t.scrollHeight, 200) + "px";
  }

  function stop() {
    if (state.busy && state.operation?.stoppable !== false) vscode.postMessage({ type: "stop" });
  }

  $("#send").addEventListener("click", () => state.busy ? stop() : send());
  $("#prompt").addEventListener("input", autosize);
  $("#prompt").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      send();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !e.isComposing) stop();
  });
  $("#mode").addEventListener("change", () => {
    const mode = $("#mode").value;
    const create = mode === "create";
    $("#file-path-row").hidden = !create;
    $("#prompt").placeholder = create
      ? "Describe the file, or paste its exact content in a fenced code block."
      : "Ask AgentForge…";
    document.querySelector(".composer").classList.toggle("writing-file", create);
    vscode.setState({ ...vscode.getState(), mode });
  });
  $("#provider").addEventListener("change", () => {
    vscode.setState({ ...vscode.getState(), provider: $("#provider").value });
    renderModelPickers();
  });
  $("#model").addEventListener("change", savePicks);
  $("#effort").addEventListener("change", savePicks);
  $("#image").addEventListener("click", () => vscode.postMessage({ type: "pickImage" }));
  $("#session").addEventListener("change", () => vscode.postMessage({ type: "switchSession", id: $("#session").value }));
  $("#new").addEventListener("click", () => vscode.postMessage({ type: "newSession" }));
  $("#delete").addEventListener("click", () => vscode.postMessage({ type: "deleteSession", id: state.current }));
  $("#attach").addEventListener("click", () => vscode.postMessage({ type: "attach" }));
  $("#tokens").addEventListener("click", () => showTab("usage"));

  // ---------------------------------------------------------------- providers
  function providerCard(p) {
    const div = document.createElement("div");
    div.className = "card";
    let dot = "off";
    let sub = "";
    if (!p.supported) sub = "Unknown provider type: " + esc(p.type);
    else if (p.kind === "http") {
      dot = p.key_set ? "ok" : "warn";
      sub = `${esc(p.base_url || "")} · model ${esc(p.model || "auto")} · key ${p.key_set ? "set" : "missing"} (${esc(p.api_key_env)})`;
    } else {
      dot = p.installed ? (p.signed_in === false ? "warn" : "ok") : "warn";
      sub = p.installed
        ? "Installed" + (p.signed_in === true ? " · signed in" : p.signed_in === false ? " · not signed in" : "")
        : "Not installed on this computer";
    }
    if (!p.enabled) dot = "off";
    div.innerHTML =
      `<div class="head"><span class="dot ${dot}"></span><span class="name">${esc(p.name)}</span>` +
      `<label class="switch"><input type="checkbox" ${p.enabled ? "checked" : ""}> on</label></div>` +
      `<div class="sub">${sub}</div><div class="sub">role: ${esc(p.role)}${p.paid ? " · paid" : ""}</div>` +
      (p.chat ? `<div class="sub">chat: ${esc(p.chat.model || "default model")} · ${esc(p.chat.max_turns || "?")} turns${p.chat.effort ? " · " + esc(p.chat.effort) + " effort" : ""}${p.chat.fast_start ? " · fast start" : ""}${p.chat.tools != null ? " · tools: " + esc(p.chat.tools || "none") : ""}</div>` : "") +
      `<div class="btns"></div>`;
    div.querySelector("input").addEventListener("change", (e) =>
      vscode.postMessage({ type: "toggleProvider", name: p.name, enabled: e.target.checked }),
    );
    const btns = div.querySelector(".btns");
    const add = (label, msg, cls = "secondary") => {
      const b = document.createElement("button");
      b.className = cls;
      b.textContent = label;
      b.onclick = () => vscode.postMessage(msg);
      btns.appendChild(b);
      return b;
    };
    if (p.kind === "http") add(p.key_set ? "Change key" : "Set key", { type: "setKey", name: p.name, env: p.api_key_env }, p.key_set ? "secondary" : "primary");
    if (p.kind === "http") add("Edit URL / model", { type: "editEndpoint", name: p.name, base_url: p.base_url, model: p.model });
    else if (p.login_command) add(p.installed ? "Sign in" : "How to install", { type: "connect", name: p.name, type2: p.type, installed: p.installed }, p.installed ? "secondary" : "primary");
    if (p.kind === "cli") add("Model" + (p.model ? `: ${p.model}` : ""), { type: "editModel", name: p.name, model: p.model });
    if (p.supported) add("Speed", { type: "editSpeed", name: p.name, ptype: p.type, chat: p.chat });
    const t = add("Test", { type: "testProvider", name: p.name });
    t.dataset.provider = p.name;
    return div;
  }

  function renderProviders() {
    const box = $("#provider-cards");
    box.innerHTML = "";
    if (state.projectState === "off") {
      box.innerHTML = '<div class="empty">Switch AgentForge on for this folder to manage providers.</div>';
      return;
    }
    state.providers.forEach((p) => box.appendChild(providerCard(p)));
    renderProviderPicker();
  }
  $("#add-provider").addEventListener("click", () => vscode.postMessage({ type: "addProvider" }));
  $("#refresh-providers").addEventListener("click", () => vscode.postMessage({ type: "refreshProviders" }));

  // ---------------------------------------------------------------- usage
  function renderUsage() {
    const u = state.usage;
    const t = u && u.total;
    const processed = t ? t.processed_tokens : null;
    $("#tokens").textContent =
      "Tokens: " + (processed === null || processed === undefined ? "—" : (t.partial ? "≥ " : "") + tokens(processed));
    $("#tokens").title = t && t.partial ? "Lower bound: some runs did not report usage" : "Uncached input + cache read + cache write + output";
    const box = $("#usage-body");
    if (!u || !u.providers || !u.providers.length) {
      box.innerHTML = '<div class="empty">No runs recorded yet.</div>';
      return;
    }
    const max = Math.max(1, ...u.providers.map((p) => (p.input_tokens || 0) + (p.output_tokens || 0)));
    let html = '<table><tr><th>Provider</th><th>Runs</th><th>In</th><th>Out</th><th>Cache read</th><th>Cache write</th></tr>';
    u.providers.forEach((p) => {
      const sum = (p.input_tokens || 0) + (p.output_tokens || 0);
      html +=
        `<tr><td>${esc(p.provider || "-")}${p.unmeasured_runs ? ` <span title="runs with unknown usage">(${p.unmeasured_runs}?)</span>` : ""}` +
        `<div class="bar"><div style="width:${Math.round((100 * sum) / max)}%"></div></div></td>` +
        `<td>${p.runs}</td><td>${tokens(p.input_tokens)}</td><td>${tokens(p.output_tokens)}</td><td>${tokens(p.cache_read_tokens)}</td><td>${tokens(p.cache_write_tokens)}</td></tr>`;
    });
    html += `<tr><th>Total</th><th></th><th>${tokens(u.total.input_tokens)}</th><th>${tokens(u.total.output_tokens)}</th><th>${tokens(u.total.cache_read_tokens)}</th><th>${tokens(u.total.cache_write_tokens)}</th></tr></table>`;
    if (u.total.partial) html += `<p class="note">Totals are a lower bound: ${u.total.unmeasured_runs} run(s) reported no usage (shown as —, never as 0).</p>`;
    if (u.total.legacy_rows) html += `<p class="note">${u.total.legacy_rows} older row(s) were recorded before cache tokens were split out; their "In" may include cached tokens.</p>`;
    if (u.total.cost_usd) html += `<p class="note">API-equivalent cost reported by the CLIs: $${u.total.cost_usd.toFixed(4)} (subscriptions are not billed per token).</p>`;
    box.innerHTML = html;
  }
  $("#refresh-usage").addEventListener("click", () => vscode.postMessage({ type: "refreshUsage" }));

  function toast(text) {
    const t = $("#toast");
    t.textContent = text;
    t.classList.add("on");
    setTimeout(() => t.classList.remove("on"), 4000);
  }

  // ---------------------------------------------------------------- messages from the extension
  window.addEventListener("message", (e) => {
    const m = e.data;
    if (m.type === "state") {
      state = { ...state, ...m };
      renderSessions();
      renderMessages();
      renderProviders();
      renderUsage();
      setBusy(m.busy, m.operation?.label, m.operation?.since, m.operation?.stoppable);
      $("#mode").dispatchEvent(new Event("change"));
    } else if (m.type === "append") {
      if (!state.messages.length) $("#messages").innerHTML = "";
      state.messages.push(m.message);
      $("#messages").appendChild(renderMessage(m.message));
      $("#messages").scrollTop = $("#messages").scrollHeight;
      if (m.message.role === "user") {
        const session = state.sessions.find((item) => item.id === state.current);
        if (session && m.title) session.title = m.title;
        renderSessions();
      }
    } else if (m.type === "update") {
      const el = document.querySelector(`.msg[data-ts="${m.ts}"] pre`);
      if (el) {
        const box = $("#messages");
        const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
        const follow = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
        el.textContent = m.text;
        if (follow) el.scrollTop = el.scrollHeight;
        if (atBottom) box.scrollTop = box.scrollHeight;
      }
      const message = state.messages.find((item) => item.ts === m.ts);
      if (message) message.text = m.text;
    } else if (m.type === "live" || m.type === "replace") {
      replaceMessage(m.message);
    } else if (m.type === "busy") {
      state.busy = m.on;
      state.operation = m.on ? m : null;
      setBusy(m.on, m.label, m.since, m.stoppable);
    } else if (m.type === "providers") {
      state.providers = m.rows || [];
      renderProviders();
    } else if (m.type === "providerBusy") {
      const b = document.querySelector(`button[data-provider="${m.name}"]`);
      if (b) b.textContent = m.on ? "Testing…" : "Test";
    } else if (m.type === "usage") {
      state.usage = m.data;
      renderUsage();
    } else if (m.type === "insert") {
      const t = $("#prompt");
      t.value = (t.value ? t.value + "\n\n" : "") + m.text;
      autosize();
      t.focus();
    } else if (m.type === "toast") {
      toast(m.text);
    } else if (m.type === "showTab") {
      showTab(m.tab);
    } else if (m.type === "context") {
      renderContext(m.data);
    } else if (m.type === "images") {
      attachedImages = [...new Set([...attachedImages, ...(m.paths || [])])].slice(0, 8);
      renderImages();
    }
  });

  if (saved.mode) $("#mode").value = saved.mode;
  showTab(saved.tab || "chat");
  vscode.postMessage({ type: "ready" });
})();
