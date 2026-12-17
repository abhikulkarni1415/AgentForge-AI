"use strict";
// Run with: node --test test/   (no dependencies; `vscode` is replaced by a small mock)
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const Module = require("module");
const vm = require("node:vm");
const lib = require("../lib");

// ---------------------------------------------------------------- pure helpers
test("python command defaults per platform and honours the setting", () => {
  assert.strictEqual(lib.pythonCommand("", "win32"), "python");
  assert.strictEqual(lib.pythonCommand(undefined, "linux"), "python3");
  assert.strictEqual(lib.pythonCommand(" C:\\Py\\python.exe ", "win32"), "C:\\Py\\python.exe");
});

test("project state: off, single repo, workspace", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
  assert.strictEqual(lib.projectState(dir), "off");
  fs.mkdirSync(path.join(dir, ".agentforge"));
  fs.writeFileSync(path.join(dir, ".agentforge", "config.toml"), "[routing]\ncoding = []\n");
  assert.strictEqual(lib.projectState(dir), "on");
  fs.appendFileSync(path.join(dir, ".agentforge", "config.toml"), "\n[repos.api]\npath = 'x'\n");
  assert.strictEqual(lib.projectState(dir), "workspace");
});

test("multi-repo task detection and child repo discovery", () => {
  assert.ok(lib.isMultiRepoTask('[task]\nid="x"\n\n[[task.repos]]\nname="api"\n'));
  assert.ok(!lib.isMultiRepoTask('[task]\nid="x"\n'));
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
  for (const n of ["api", "web", "notes"]) fs.mkdirSync(path.join(dir, n));
  fs.mkdirSync(path.join(dir, "api", ".git"));
  fs.mkdirSync(path.join(dir, "web", ".git"));
  assert.deepStrictEqual(lib.childGitRepos(dir).map((p) => path.basename(p)).sort(), ["api", "web"]);
});

test("tree groups repository parts under their workspace task", () => {
  const roots = lib.buildTree([
    { id: "otp", status: "running", updated: 2 },
    { id: "otp--api", status: "awaiting_approval", updated: 2, worktree: "/w/a" },
    { id: "otp--web", status: "running", updated: 2, worktree: "/w/b" },
    { id: "old", status: "failed", updated: 1 },
  ]);
  assert.deepStrictEqual(roots.map((r) => r.id), ["otp", "old"]);
  assert.deepStrictEqual(roots[0].children.map((c) => c.id), ["otp--api", "otp--web"]);
  assert.strictEqual(lib.contextValue(roots[0]), "resumable");
  assert.strictEqual(lib.contextValue(roots[0].children[0]), "worktree");
  assert.strictEqual(lib.describe({ status: "paused", input_tokens: 1200, output_tokens: null }), "paused · in 1,200 / out unknown");
  assert.ok(lib.anyRunning(roots));
});

// ---------------------------------------------------------------- activation with a mock VS Code
function mockVscode(rootDir, settings) {
  const registered = new Map();
  const status = { text: "", shown: false, show() { this.shown = true; }, hide() { this.shown = false; }, dispose() {} };
  const lines = [];
  let provider;
  class EventEmitter { constructor() { this.event = () => {}; } fire() {} }
  const mock = {
    registered, status, lines, contentProviders: {}, get provider() { return provider; },
    api: {
      EventEmitter,
      TreeItem: class { constructor(label, state) { this.label = label; this.state = state; } },
      TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
      ThemeIcon: class { constructor(id) { this.id = id; } },
      StatusBarAlignment: { Left: 1 },
      ProgressLocation: { Notification: 15 },
      RelativePattern: class { constructor(b, p) { this.base = b; this.pattern = p; } },
      Uri: { file: (p) => ({ fsPath: p }), joinPath: (u, ...p) => ({ fsPath: path.join(u.fsPath, ...p) }), parse: (s) => s },
      env: { openExternal() {} },
      workspace: {
        workspaceFolders: [{ uri: { fsPath: rootDir } }],
        getConfiguration: () => ({ get: (k) => settings[k] }),
        onDidChangeWorkspaceFolders: () => ({ dispose() {} }),
        createFileSystemWatcher: () => ({ onDidCreate() {}, onDidDelete() {}, dispose() {} }),
        registerTextDocumentContentProvider: (scheme, p) => { mock.contentProviders[scheme] = p; return { dispose() {} }; },
      },
      window: {
        createOutputChannel: () => ({ show() {}, append: (s) => lines.push(s), appendLine: (s) => lines.push(s + "\n"), dispose() {} }),
        createStatusBarItem: () => status,
        registerTreeDataProvider: (_id, p) => { provider = p; return { dispose() {} }; },
        registerWebviewViewProvider: (_id, p) => { mock.webviewProvider = p; return { dispose() {} }; },
        showWarningMessage() {}, showInformationMessage() {}, showErrorMessage() {},
        visibleTextEditors: [],
      },
      commands: {
        registerCommand: (id, fn) => { registered.set(id, fn); return { dispose() {} }; },
        executeCommand: async () => {},
      },
    },
  };
  return mock;
}

function fakeContext() {
  const store = new Map();
  return {
    subscriptions: [],
    extensionUri: { fsPath: path.join(__dirname, "..") },
    workspaceState: { get: (k) => store.get(k), update: async (k, v) => store.set(k, v) },
    globalState: { get: (k, d) => (store.has("g" + k) ? store.get("g" + k) : d), update: async (k, v) => store.set("g" + k, v) },
    secrets: { get: async () => undefined, store: async () => {} },
  };
}

function loadExtension(mock) {
  const orig = Module._load;
  Module._load = function (request, ...rest) {
    if (request === "vscode") return mock.api;
    return orig.call(this, request, ...rest);
  };
  try {
    delete require.cache[require.resolve("../extension")];
    return require("../extension");
  } finally {
    Module._load = orig;
  }
}

test("activate registers every contributed command and shows the off state", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
  const mock = mockVscode(dir, { pythonPath: "", refreshSeconds: 0 });
  const ext = loadExtension(mock);
  ext.activate(fakeContext());
  const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "package.json"), "utf8"));
  for (const c of pkg.contributes.commands) assert.ok(mock.registered.has(c.command), c.command);
  assert.match(mock.status.text, /AgentForge: off/);
  // The diff view reads files at a git revision through its own read-only document scheme.
  assert.ok(mock.registered.has("agentforge.openDiff"));
  assert.ok(mock.contentProviders["agentforge-git"]);
  ext.deactivate();
});

test("agentforge-git documents show a file at a revision, empty when it does not exist there", async () => {
  const { execFileSync } = require("child_process");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
  const g = (...a) => execFileSync("git", a, { cwd: dir });
  g("init", "-q");
  g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base");
  fs.writeFileSync(path.join(dir, "a.txt"), "hello\n");
  g("add", "a.txt");
  g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "a");
  const mock = mockVscode(dir, { pythonPath: "", refreshSeconds: 0 });
  const ext = loadExtension(mock);
  ext.activate(fakeContext());
  const p = mock.contentProviders["agentforge-git"];
  const lib = require("../lib");
  assert.strictEqual(await p.provideTextDocumentContent({ query: lib.gitQuery("HEAD", "a.txt") }), "hello\n");
  assert.strictEqual(await p.provideTextDocumentContent({ query: lib.gitQuery("HEAD~1", "a.txt") }), "");
  ext.deactivate();
});

test("task list comes from the real CLI in a workspace", { skip: !process.env.AGENTFORGE_PYTHON }, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
  fs.mkdirSync(path.join(dir, ".agentforge"));
  fs.writeFileSync(path.join(dir, ".agentforge", "config.toml"), "[repos.api]\npath = 'api'\n");
  const mock = mockVscode(dir, { pythonPath: process.env.AGENTFORGE_PYTHON, refreshSeconds: 0 });
  const ext = loadExtension(mock);
  ext.activate(fakeContext());
  assert.match(mock.status.text, /AgentForge: workspace/);
  await mock.provider.refresh();
  assert.deepStrictEqual(mock.provider.tasks, []);
  assert.ok(!mock.lines.join("").includes("Could not read task status"), mock.lines.join(""));
  ext.deactivate();
});


test("panel HTML has a strict CSP and every element the script uses", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
  const mock = mockVscode(dir, { pythonPath: "", refreshSeconds: 0 });
  const ext = loadExtension(mock);
  ext.activate(fakeContext());
  const html = mock.webviewProvider._html({ cspSource: "vscode-resource:", asWebviewUri: (u) => u.fsPath }, { fsPath: "/m" });
  assert.match(html, /default-src 'none'/);
  assert.match(html, /script-src 'nonce-/);
  const script = fs.readFileSync(path.join(__dirname, "..", "media", "main.js"), "utf8");
  const ids = [...script.matchAll(/\$\("#([a-z-]+)/g)].map((m) => m[1]);
  assert.ok(ids.length > 10);
  for (const id of new Set(ids)) assert.ok(html.includes(`id="${id}"`), `missing #${id}`);
  assert.match(html, /class="composer-options"[\s\S]*id="provider"[\s\S]*class="composer-actions"[\s\S]*id="send"/);
  assert.match(html, /id="model"[^>]*hidden disabled/);
  assert.match(html, /id="effort"[^>]*hidden disabled/);
  assert.match(html, /id="status-label" role="status"/);
  ext.deactivate();
});

test("composer shows available provider settings and keeps stop and send accessible", () => {
  const elements = new Map();
  function element() {
    return {
      value: "",
      style: {},
      dataset: {},
      children: [],
      listeners: {},
      classList: { toggle() {} },
      get options() { return [{ value: "auto" }, ...this.children]; },
      appendChild(child) { this.children.push(child); },
      querySelector: element,
      addEventListener(event, listener) { this.listeners[event] = listener; },
      dispatchEvent(event) { this.listeners[event.type]?.(event); },
      setAttribute(name, value) { this[name] = value; },
    };
  }
  const find = (selector) => {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  };
  const events = {};
  const sent = [];
  const vscode = { getState: () => ({}), setState() {}, postMessage: (message) => sent.push(message) };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "..", "media", "main.js"), "utf8"), {
    acquireVsCodeApi: () => vscode,
    document: { querySelector: find, querySelectorAll: () => [], createElement: element, addEventListener() {} },
    window: { addEventListener: (type, handler) => { events[type] = handler; } },
    Event,
    clearInterval() {},
    setInterval() {},
  });
  const post = (data) => events.message({ data });
  post({ type: "state", projectState: "workspace", providers: [
    { name: "codex", enabled: true, supported: true, model_select: true, efforts: ["low"] },
  ] });
  assert.ok(find("#model").hidden && find("#effort").hidden);
  find("#provider").value = "codex";
  find("#provider").listeners.change();
  assert.ok(!find("#model").hidden && !find("#effort").hidden);
  find("#model").value = "gpt-example";
  find("#effort").value = "low";

  post({ type: "busy", on: true, label: "Reviewing changes" });
  assert.strictEqual(find("#status-label").textContent, "Reviewing changes");
  assert.strictEqual(find("#send")["aria-label"], "Stop (Esc)");
  find("#send").listeners.click();
  assert.strictEqual(sent.at(-1).type, "stop");

  post({ type: "busy", on: false });
  assert.ok(find("#status").hidden);
  assert.strictEqual(find("#send")["aria-label"], "Send (Enter)");
  find("#mode").value = "ask";
  find("#prompt").value = "Describe this file";
  find("#send").listeners.click();
  assert.strictEqual(sent.at(-1).type, "send");
  assert.strictEqual(sent.at(-1).model, "gpt-example");
  assert.strictEqual(sent.at(-1).effort, "low");
});

test("CLI version check", () => {
  assert.ok(lib.versionAtLeast("0.4.0.dev0"));
  assert.ok(!lib.versionAtLeast("0.3.0.dev0"));
  assert.ok(lib.versionAtLeast("1.0.0\n"));
  assert.ok(!lib.versionAtLeast("0.1.0.dev0"));
  assert.ok(!lib.versionAtLeast(""));
});

// ---------------------------------------------------------------- Nexora M2-M4 menu
test("nexora menu: unique ids, every group known, no provider-calling commands", () => {
  const ids = lib.NEXORA_ACTIONS.map((a) => a.id);
  assert.strictEqual(new Set(ids).size, ids.length);
  const groups = new Set(lib.NEXORA_ACTIONS.map((a) => a.group));
  assert.deepStrictEqual([...groups], ["M2 · Core", "M3 · Knowledge", "M4 · Adaptive", "Owner actions"]);
  for (const a of lib.NEXORA_ACTIONS) {
    const cmd = a.args.join(" ");
    for (const banned of ["ask", "chat", "run", "eval live", "benchmark run", "workflow run", "connectors call",
      "experiment approve-live", "models refresh"]) {
      assert.ok(!(cmd === banned || cmd.startsWith(`${banned} `)), `${a.id} must not call a provider: ${cmd}`);
    }
    assert.ok(!a.args.includes("--yes"), `${a.id} must not carry --yes by itself`);
  }
});

test("nexora args: input handling and owner confirmation", () => {
  const by = (id) => lib.NEXORA_ACTIONS.find((a) => a.id === id);
  assert.deepStrictEqual(lib.nexoraArgs(by("learn-status")), ["learn", "status"]);
  assert.deepStrictEqual(lib.nexoraArgs(by("route"), " fix the login bug "), ["route", "fix the login bug"]);
  assert.deepStrictEqual(lib.nexoraArgs(by("plan"), "add  rate limit"), ["plan", "add", "rate", "limit"]);
  assert.deepStrictEqual(lib.nexoraArgs(by("impact"), "src/a b.py"), ["impact", "src/a b.py"]);
  assert.strictEqual(lib.nexoraArgs(by("impact"), "  "), null);
  assert.deepStrictEqual(lib.nexoraArgs(by("policy-approve"), "p-1"), ["policy", "approve", "p-1"]);
  assert.deepStrictEqual(lib.nexoraArgs(by("policy-approve"), "p-1", true), ["policy", "approve", "p-1", "--yes"]);
  assert.deepStrictEqual(lib.nexoraArgs(by("learn-status"), undefined, true), ["learn", "status"]);
  assert.ok(lib.missingNexora("agentforge: error: argument cmd: invalid choice: 'learn'"));
  assert.ok(!lib.missingNexora("ok"));
});

test("suggested test command follows the project's own files", () => {
  const mk = (files) => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
    for (const [rel, text] of Object.entries(files)) {
      fs.mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
      fs.writeFileSync(path.join(dir, rel), text);
    }
    return dir;
  };
  assert.strictEqual(lib.suggestTestCommand(mk({ "package.json": '{"scripts":{"test":"jest"}}' })), "npm test");
  assert.strictEqual(
    lib.suggestTestCommand(mk({ "package.json": '{"scripts":{"test":"echo \\"Error: no test specified\\" && exit 1","build":"tsc"}}' })),
    "npm run build",
  );
  assert.strictEqual(lib.suggestTestCommand(mk({ "pyproject.toml": "", "tests/test_a.py": "" })), "python -m pytest -q");
  assert.strictEqual(lib.suggestTestCommand(mk({ "requirements.txt": "" })), "python -m compileall -q .");
  assert.strictEqual(lib.suggestTestCommand(mk({ "go.mod": "" })), "go test ./...");
  assert.strictEqual(lib.suggestTestCommand(mk({ "notes.txt": "" })), null);
});

test("only a verified single-repo task with a branch can be applied from the task list", () => {
  assert.strictEqual(lib.contextValue({ id: "a", status: "awaiting_approval", branch: "agentforge/a", worktree: "/w" }), "worktree-applicable");
  assert.strictEqual(lib.contextValue({ id: "a", status: "failed", branch: "agentforge/a", worktree: "/w" }), "worktree");
  assert.strictEqual(lib.contextValue({ id: "a--api", status: "completed", branch: "agentforge/a", worktree: "/w" }), "worktree");
  assert.strictEqual(lib.contextValue({ id: "a", status: "completed", worktree: "/w" }), "worktree");
});

test("a missing test tool is never suggested; docs-only requests need no project tests", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
  fs.writeFileSync(path.join(dir, "pyproject.toml"), "");
  fs.mkdirSync(path.join(dir, "tests"));
  assert.strictEqual(lib.suggestTestCommand(dir, (t) => t !== "pytest"), "python -m compileall -q .");
  assert.strictEqual(lib.suggestTestCommand(dir, () => true), "python -m pytest -q");
  const js = fs.mkdtempSync(path.join(os.tmpdir(), "af-"));
  fs.writeFileSync(path.join(js, "package.json"), '{"scripts":{"test":"jest"}}');
  assert.strictEqual(lib.suggestTestCommand(js, (t) => t !== "npm"), null);
  assert.ok(lib.docsOnly("create docs/USAGE.md with a short install guide"));
  assert.ok(lib.docsOnly("update the README"));
  assert.ok(!lib.docsOnly("fix src/app.py and update README.md"));
  assert.ok(!lib.docsOnly("fix the login bug"));
});
