"use strict";
// AgentForge Kernel for VS Code. It only calls the `agentforge` CLI (python -m agentforge); it never edits code
// itself, never merges, and never reads credentials. When the Kernel is off, nothing here touches the project.
const vscode = require("vscode");
const cp = require("child_process");
const fs = require("fs");
const path = require("path");
const lib = require("./lib");
const { ChatViewProvider } = require("./chatView");

let output;
let statusItem;
let tree;
let timer;
let panel;

function root() {
  const folders = vscode.workspace.workspaceFolders;
  return folders && folders.length ? folders[0].uri.fsPath : undefined;
}

function python() {
  return lib.pythonCommand(vscode.workspace.getConfiguration("agentforge").get("pythonPath"), process.platform);
}

// Run the CLI and collect its output. `show` streams it to the output channel as well.
function cli(args, { show = false } = {}) {
  const r = root();
  return new Promise((resolve) => {
    if (!r) return resolve({ code: 1, out: "Open a folder first." });
    const argv = lib.cliArgs(r, args);
    if (show) {
      output.show(true);
      output.appendLine(`$ ${python()} ${argv.join(" ")}`);
    }
    let out = "";
    let proc;
    try {
      proc = cp.spawn(python(), argv, { cwd: r, env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
    } catch (err) {
      return resolve({ code: 1, out: String(err) });
    }
    const onData = (d) => {
      const s = d.toString();
      out += s;
      if (show) output.append(s);
    };
    proc.stdout.on("data", onData);
    proc.stderr.on("data", onData);
    proc.on("error", (err) => {
      const msg = `Could not start ${python()}: ${err.message}. Set "agentforge.pythonPath" in Settings.`;
      if (show) output.appendLine(msg);
      resolve({ code: 1, out: msg });
    });
    proc.on("close", (code) => {
      if (show) output.appendLine(`(exit ${code})\n`);
      resolve({ code, out });
    });
  });
}

// ---------------------------------------------------------------- status bar
function updateStatusBar() {
  const r = root();
  if (!r) return statusItem.hide();
  const state = lib.projectState(r);
  const label = { off: "off", on: "on", workspace: "workspace" }[state];
  statusItem.text = `$(${state === "off" ? "circle-slash" : "rocket"}) AgentForge: ${label}`;
  statusItem.tooltip =
    state === "off"
      ? "AgentForge is off. Claude Code and Codex work exactly as usual. Click to switch on."
      : state === "workspace"
        ? "Multi-repo workspace. Click for actions."
        : "AgentForge is on for this repository. Click to switch off.";
  statusItem.show();
  vscode.commands.executeCommand("setContext", "agentforge.state", state);
}

// ---------------------------------------------------------------- task tree
class TaskTree {
  constructor() {
    this.emitter = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.emitter.event;
    this.tasks = [];
  }
  async refresh() {
    const r = root();
    const state = r ? lib.projectState(r) : "off";
    if (state === "off") {
      this.tasks = [];
    } else {
      const res = await cli(state === "workspace" ? ["workspace", "status", "--json"] : ["status", "--json"]);
      try {
        this.tasks = JSON.parse(res.out);
      } catch {
        this.tasks = [];
        output.appendLine(`Could not read task status:\n${res.out}`);
      }
    }
    this.emitter.fire();
    schedule();
  }
  getTreeItem(t) {
    const item = new vscode.TreeItem(
      t.id,
      t.children && t.children.length
        ? vscode.TreeItemCollapsibleState.Expanded
        : vscode.TreeItemCollapsibleState.None,
    );
    item.description = lib.describe(t);
    item.tooltip = `${t.id}\n${t.status}${t.branch ? `\nbranch ${t.branch}` : ""}`;
    item.iconPath = new vscode.ThemeIcon(lib.ICONS[t.status] || "circle-outline");
    item.contextValue = lib.contextValue(t);
    item.command = { command: "agentforge.showTask", title: "Show", arguments: [t] };
    return item;
  }
  getChildren(t) {
    return t ? t.children || [] : lib.buildTree(this.tasks);
  }
}

function schedule() {
  clearTimeout(timer);
  const secs = vscode.workspace.getConfiguration("agentforge").get("refreshSeconds") || 0;
  if (secs > 0 && lib.anyRunning(tree.tasks)) timer = setTimeout(() => tree.refresh(), secs * 1000);
}

// ---------------------------------------------------------------- commands
async function toggle() {
  const r = root();
  if (!r) return vscode.window.showWarningMessage("Open a folder first.");
  const state = lib.projectState(r);
  if (state === "off") {
    const pick = await vscode.window.showQuickPick(
      [
        { label: "Switch on for this repository", id: "on" },
        { label: "Make this folder a multi-repo workspace", id: "ws" },
      ],
      { placeHolder: "AgentForge is off for this folder" },
    );
    if (!pick) return;
    if (pick.id === "ws") return initWorkspace();
    const res = await cli(["enable"], { show: true });
    if (res.code !== 0) vscode.window.showErrorMessage("AgentForge could not be switched on. See the output.");
  } else {
    const actions =
      state === "workspace"
        ? ["Plan a change across repositories", "Run task file", "Show tasks", "Nexora commands"]
        : ["Switch off (restore files)", "Run task file", "Show tasks", "Nexora commands"];
    const pick = await vscode.window.showQuickPick(actions, { placeHolder: `AgentForge is ${state}` });
    if (!pick) return;
    if (pick.startsWith("Switch off")) await cli(["disable"], { show: true });
    else if (pick.startsWith("Plan")) return ask();
    else if (pick.startsWith("Run")) return runTask();
    else if (pick.startsWith("Nexora")) return nexora();
    else vscode.commands.executeCommand("agentforgeTasks.focus");
  }
  updateStatusBar();
  tree.refresh();
}

async function initWorkspace() {
  const r = root();
  if (!r) return vscode.window.showWarningMessage("Open a folder first.");
  const found = lib.childGitRepos(r);
  let repos = [];
  if (found.length) {
    const picks = await vscode.window.showQuickPick(
      found.map((p) => ({ label: path.basename(p), description: p, picked: true })),
      { canPickMany: true, placeHolder: "Repositories to include in the workspace" },
    );
    if (!picks) return;
    repos = picks.map((p) => p.description);
  }
  if (!repos.length) {
    const uris = await vscode.window.showOpenDialog({
      canSelectFolders: true,
      canSelectFiles: false,
      canSelectMany: true,
      openLabel: "Add repositories",
    });
    if (!uris) return;
    repos = uris.map((u) => u.fsPath);
  }
  const res = await cli(["workspace", "init", ...repos], { show: true });
  if (res.code !== 0) vscode.window.showErrorMessage("Workspace setup failed. See the output.");
  updateStatusBar();
  tree.refresh();
}

async function ask() {
  const r = root();
  if (!r || lib.projectState(r) !== "workspace") {
    const go = await vscode.window.showInformationMessage(
      "Planning across repositories needs a multi-repo workspace.",
      "Set it up",
    );
    if (go) await initWorkspace();
    return;
  }
  const request = await vscode.window.showInputBox({
    prompt: "What should change? AgentForge plans which repositories need work. Nothing runs until you approve.",
    placeHolder: "e.g. Add OTP to login in the API and the web app",
    ignoreFocusOut: true,
  });
  if (!request) return;
  const res = await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: "AgentForge is planning (read-only)…" },
    () => cli(["workspace", "ask", request], { show: true }),
  );
  const m = res.out.match(/Plan written to (.+\.toml)/);
  if (res.code !== 0 || !m) return vscode.window.showErrorMessage("Planning failed. See the AgentForge output.");
  const plan = m[1].trim();
  await vscode.window.showTextDocument(vscode.Uri.file(plan));
  const go = await vscode.window.showInformationMessage(
    "Plan ready. Check or edit it, then run it.",
    "Run this plan",
  );
  if (go) await runTask(vscode.Uri.file(plan));
  tree.refresh();
}

async function runTask(uri) {
  let file = uri && uri.fsPath;
  if (!file) {
    const ed = vscode.window.activeTextEditor;
    if (ed && ed.document.fileName.endsWith(".toml")) file = ed.document.fileName;
  }
  if (!file) {
    const picked = await vscode.window.showOpenDialog({ filters: { "Task file": ["toml"] }, openLabel: "Run task" });
    if (!picked) return;
    file = picked[0].fsPath;
  }
  const ed = vscode.window.visibleTextEditors.find((e) => e.document.fileName === file);
  if (ed && ed.document.isDirty) await ed.document.save();
  const multi = lib.isMultiRepoTask(fs.readFileSync(file, "utf8"));
  const args = multi ? ["workspace", "run", file] : ["run", file];
  setTimeout(() => tree.refresh(), 2000);
  const res = await cli(args, { show: true });
  tree.refresh();
  const msg = res.code === 0 ? "Task verified. Review the branch and merge it yourself." : "Task stopped. See the output.";
  (res.code === 0 ? vscode.window.showInformationMessage : vscode.window.showWarningMessage)(msg);
}

async function resume(task) {
  let id = task && task.id;
  if (!id) {
    const items = tree.tasks.filter((t) => lib.RESUMABLE.has(t.status) && !t.id.includes("--"));
    if (!items.length) return vscode.window.showInformationMessage("No paused tasks.");
    const pick = await vscode.window.showQuickPick(items.map((t) => ({ label: t.id, description: t.status })));
    if (!pick) return;
    id = pick.label;
  }
  const ws = lib.projectState(root()) === "workspace";
  await cli(ws ? ["workspace", "resume", id] : ["resume", id], { show: true });
  tree.refresh();
}

async function cancelTask(task) {
  let id = task && task.id;
  if (!id) {
    const items = tree.tasks.filter((t) => lib.RESUMABLE.has(t.status) && t.status !== "cancelled" && !t.id.includes("--"));
    if (!items.length) return vscode.window.showInformationMessage("No running or paused tasks.");
    const pick = await vscode.window.showQuickPick(items.map((t) => ({ label: t.id, description: t.status })));
    if (!pick) return;
    id = pick.label;
  }
  const res = await cli(["cancel", id], { show: true });
  tree.refresh();
  if (res.code === 0) vscode.window.showInformationMessage(`Cancelled ${id}. Its branch is kept; Resume continues it.`);
}

async function showTask(task) {
  const ws = lib.projectState(root()) === "workspace";
  await cli(ws ? ["workspace", "status", task.id] : ["status", task.id], { show: true });
}

async function openWorktree(task) {
  if (!task || !task.worktree || !fs.existsSync(task.worktree)) {
    return vscode.window.showInformationMessage("This task has no worktree on disk (yet).");
  }
  vscode.commands.executeCommand("vscode.openFolder", vscode.Uri.file(task.worktree), { forceNewWindow: true });
}

async function setupMcp() {
  const pick = await vscode.window.showQuickPick(
    [
      { label: "Claude Code: write .mcp.json in this folder", id: "write" },
      { label: "Show settings for Claude Code and Codex", id: "show" },
    ],
    { placeHolder: "Let Claude Code or Codex use AgentForge from their chat" },
  );
  if (!pick) return;
  await cli(pick.id === "write" ? ["mcp", "config", "--write"] : ["mcp", "config"], { show: true });
}

// Apply a verified task: its changes are written into this folder as UNCOMMITTED changes, so they show in Source
// Control and the owner reviews and commits them. Nothing is committed and nothing is pushed (unless the project
// sets [apply] mode = "commit"). The owner confirms in a modal dialog; only then is --yes passed.
async function applyTask(t, auto = false) {
  const id = typeof t === "string" ? t : t && t.id;
  if (!id) return vscode.window.showWarningMessage("Pick a verified task in the task list.");
  // Auto mode in the chat panel is the owner's standing consent, so it skips the dialog. Everything else asks.
  const ok = auto === true ? "Apply" : await vscode.window.showWarningMessage(
    `Apply task "${id}"? Its changes are written into this folder as uncommitted changes. You review them in ` +
      "Source Control and commit them yourself. Nothing is committed or pushed.",
    { modal: true },
    "Apply",
  );
  if (ok !== "Apply") return;
  const res = await cli(["apply", id, "--yes"], { show: true });
  if (res.code === 0) afterApply(id, `Applied ${id}: the changes are in Source Control, not committed.`);
  else vscode.window.showErrorMessage(`Could not apply ${id}: ${res.out.trim().split("\n").pop()}`);
  tree.refresh();
}

// After an apply: show Source Control, where the uncommitted changes are, and offer Undo.
async function afterApply(id, text) {
  vscode.commands.executeCommand("workbench.view.scm");
  const undo = await vscode.window.showInformationMessage(text, "Undo");
  if (undo === "Undo") await unapplyTask(id);
}

// A file at a git revision, for the diff editor ("agentforge-git:" documents). Empty when it does not exist there.
function gitShow(ref, file) {
  return new Promise((resolve) => {
    const r = root();
    if (!r || !ref || !file) return resolve("");
    cp.execFile("git", ["show", `${ref}:${file}`], { cwd: r, maxBuffer: 64 * 1024 * 1024 }, (err, out) =>
      resolve(err ? "" : out),
    );
  });
}

function gitRef(args) {
  return new Promise((resolve) => {
    const r = root();
    if (!r) return resolve("");
    cp.execFile("git", args, { cwd: r }, (err, out) => resolve(err ? "" : String(out).trim()));
  });
}

function gitUri(ref, file, side) {
  return vscode.Uri.from({ scheme: "agentforge-git", path: `/${side}/${file}`, query: lib.gitQuery(ref, file) });
}

// Open VS Code's diff editor for one file of a task: left = your branch where the task started, right = the task.
async function openDiff(id, file) {
  if (!id || !file) return;
  const branch = `agentforge/${id}`;
  const base = (await gitRef(["merge-base", "HEAD", branch])) || "HEAD";
  const left = gitUri(base, file, "before");
  const right = gitUri(branch, file, id);
  await vscode.commands.executeCommand("vscode.diff", left, right, `${file} (yours ↔ ${id})`, { preview: true });
}

// Claude-Code-like review: every changed file of a task with its diff, then Accept all / Accept chosen / Reject.
// Accepting writes uncommitted changes into the folder; the owner commits them in Source Control.
async function reviewChanges(t) {
  const id = typeof t === "string" ? t : t && t.id;
  if (!id) return vscode.window.showWarningMessage("Pick a verified task in the task list.");
  const res = await cli(["changes", id, "--json"]);
  let rows;
  try {
    rows = JSON.parse(res.out);
  } catch {
    return vscode.window.showErrorMessage(`Could not list the changes of ${id}: ${res.out.trim().split("\n").pop()}`);
  }
  if (!rows.length) return vscode.window.showInformationMessage(`${id} changes no files relative to your branch.`);
  if (rows.length <= 5) for (const r of rows) if (r.added !== null && r.added !== undefined) await openDiff(id, r.path);
  for (;;) {
    const pick = await vscode.window.showQuickPick(lib.reviewItems(id, rows), {
      placeHolder: `Review ${id}: pick a file to see its diff, or accept / reject`,
      ignoreFocusOut: true,
    });
    if (!pick || pick.action === "reject") return;
    if (pick.action === "diff") {
      if (pick.binary) vscode.window.showInformationMessage(`${pick.path} is a binary file: no text diff.`);
      else await openDiff(id, pick.path);
      continue;
    }
    if (pick.action === "some") return applyFiles(id);
    const done = await cli(["apply", id, "--yes"], { show: true });
    if (done.code === 0) await afterApply(id, `Accepted ${rows.length} file(s) of ${id}: they are in Source Control, not committed.`);
    else vscode.window.showErrorMessage(`Could not apply ${id}: ${done.out.trim().split("\n").pop()}`);
    tree.refresh();
    return;
  }
}

// Per-file accept: pick some of the task's changed files; they come in as uncommitted changes (all or nothing).
async function applyFiles(t) {
  const id = typeof t === "string" ? t : t && t.id;
  if (!id) return vscode.window.showWarningMessage("Pick a verified task in the task list.");
  const res = await cli(["changes", id, "--json"]);
  let rows;
  try {
    rows = JSON.parse(res.out);
  } catch {
    return vscode.window.showErrorMessage(`Could not list the changes of ${id}: ${res.out.trim().split("\n").pop()}`);
  }
  if (!rows.length) return vscode.window.showInformationMessage(`${id} changes no files relative to your branch.`);
  const picks = await vscode.window.showQuickPick(lib.changeItems(rows), {
    canPickMany: true,
    placeHolder: `Accept which files of ${id}? (uncommitted changes in your folder, nothing committed)`,
  });
  if (!picks || !picks.length) return;
  const files = picks.map((p) => p.path);
  const applied = await cli(["apply", id, "--yes", "--files", ...files], { show: true });
  if (applied.code === 0)
    await afterApply(id, `Accepted ${files.length} file(s) of ${id}: they are in Source Control, not committed.`);
  else vscode.window.showErrorMessage(`Could not accept the files: ${applied.out.trim().split("\n").pop()}`);
  tree.refresh();
}

async function unapplyTask(t) {
  const id = typeof t === "string" ? t : t && t.id;
  if (!id) return vscode.window.showWarningMessage("Pick a task in the task list.");
  const ok = await vscode.window.showWarningMessage(
    `Undo the last apply of "${id}"? Uncommitted changes it wrote are taken back out (refused if you edited ` +
      "those files since). An older committed apply is removed if newest, else reverted. Nothing is pushed.",
    { modal: true },
    "Undo apply",
  );
  if (ok !== "Undo apply") return;
  const res = await cli(["unapply", id, "--yes"], { show: true });
  if (res.code === 0) vscode.window.showInformationMessage(res.out.trim().split("\n").pop());
  else vscode.window.showErrorMessage(`Could not undo: ${res.out.trim().split("\n").pop()}`);
  tree.refresh();
}

// Run a workflow with its agent steps (M5): authored steps run as Tasks (own branches), read-only steps as one
// provider call each; approval steps stop and ask the owner here.
async function runWorkflow() {
  if (!root()) return vscode.window.showWarningMessage("Open a folder first.");
  const list = await cli(["workflow", "list"]);
  const names = list.out.split("\n").map((l) => l.trim().split(/\s+/)[0]).filter((n) => /^[a-z][\w-]*$/.test(n));
  const name = await vscode.window.showQuickPick(names, { placeHolder: "Workflow to run" });
  if (!name) return;
  const request = await vscode.window.showInputBox({ prompt: "What should it do?", placeHolder: "fix the login bug" });
  if (!request) return;
  const acceptance = await vscode.window.showInputBox({
    prompt: "Acceptance command (optional; runs in the task worktree)",
    placeHolder: "python -m pytest -q",
  });
  const ok = await vscode.window.showWarningMessage(
    `Run workflow "${name}"? Its agent steps call providers. Changes stay on task branches; nothing is merged.`,
    { modal: true },
    "Run",
  );
  if (ok !== "Run") return;
  const runId = lib.workflowRunId(name, Date.now());
  const inputs = JSON.stringify({ request, ...(acceptance ? { acceptance: [acceptance] } : {}) });
  let res = await cli(["workflow", "run", name, "--agents", "--run-id", runId, "--inputs", inputs], { show: true });
  let run = lib.parseJson(res.out) || {};
  while (run.status === "awaiting_approval" && run.waiting_for) {
    const pick = await vscode.window.showWarningMessage(
      `Workflow ${runId} waits for your approval at step "${run.waiting_for}". See the AgentForge output.`,
      { modal: true },
      "Approve and continue",
    );
    if (pick !== "Approve and continue") break;
    res = await cli(
      ["workflow", "resume", name, "--agents", "--run-id", runId, "--approve", run.waiting_for, "--inputs", inputs],
      { show: true },
    );
    run = lib.parseJson(res.out) || {};
  }
  tree.refresh();
  vscode.window.showInformationMessage(`Workflow ${runId}: ${run.status || "see the AgentForge output"}.`);
}

// ---------------------------------------------------------------- Nexora M2-M4 menu
// One searchable list of the Nexora engine commands (routing, knowledge, learning, policies). None of them
// calls a model provider. Owner actions ask for a modal confirmation before --yes is passed.
async function nexora(id) {
  if (!root()) return vscode.window.showWarningMessage("Open a folder first.");
  let action = id && lib.NEXORA_ACTIONS.find((a) => a.id === id);
  if (!action) {
    const items = [];
    let group;
    for (const a of lib.NEXORA_ACTIONS) {
      if (a.group !== group) {
        group = a.group;
        items.push({ label: group, kind: vscode.QuickPickItemKind.Separator });
      }
      items.push({ label: a.label, description: a.args.join(" "), detail: a.detail, action: a });
    }
    const pick = await vscode.window.showQuickPick(items, {
      placeHolder: "Nexora: pick a command (none of these calls a model provider)",
      matchOnDescription: true,
      matchOnDetail: true,
    });
    if (!pick) return;
    action = pick.action;
  }
  let value;
  if (action.input) {
    value = await vscode.window.showInputBox({ prompt: action.input.prompt, placeHolder: action.input.placeholder });
    if (!value || !value.trim()) return;
  }
  let confirmed = false;
  if (action.owner) {
    const ok = await vscode.window.showWarningMessage(
      `Owner action: ${action.label}${value ? ` (${value.trim()})` : ""}. Only you should confirm this.`,
      { modal: true },
      "Confirm",
    );
    if (ok !== "Confirm") return;
    confirmed = true;
  }
  const res = await cli(lib.nexoraArgs(action, value, confirmed), { show: true });
  if (lib.missingNexora(res.out)) {
    vscode.window.showWarningMessage(
      "Your AgentForge Python package has no Nexora commands. In your AgentForge folder run: " +
        "git checkout feature/nexora-m4-adaptive-core, git pull, pip install -e .",
    );
  } else if (res.code !== 0) {
    vscode.window.showWarningMessage(`Nexora: ${action.label} did not finish. See the AgentForge output.`);
  }
}

function activate(context) {
  output = vscode.window.createOutputChannel("AgentForge");
  statusItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  statusItem.command = "agentforge.toggle";
  tree = new TaskTree();
  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg("agentforge.toggle", toggle);
  reg("agentforge.initWorkspace", initWorkspace);
  reg("agentforge.ask", ask);
  reg("agentforge.runTask", runTask);
  reg("agentforge.resume", resume);
  reg("agentforge.cancelTask", cancelTask);
  reg("agentforge.runWorkflow", runWorkflow);
  reg("agentforge.refresh", () => tree.refresh());
  reg("agentforge.showTask", showTask);
  reg("agentforge.openWorktree", openWorktree);
  reg("agentforge.doctor", () => cli(["doctor"], { show: true }));
  reg("agentforge.setupMcp", setupMcp);
  reg("agentforge.applyTask", applyTask);
  reg("agentforge.applyFiles", applyFiles);
  reg("agentforge.unapplyTask", unapplyTask);
  reg("agentforge.reviewChanges", reviewChanges);
  reg("agentforge.openDiff", openDiff);
  context.subscriptions.push(
    vscode.workspace.registerTextDocumentContentProvider("agentforge-git", {
      provideTextDocumentContent: (uri) => {
        const q = lib.parseGitQuery(uri.query);
        return gitShow(q.ref, q.path);
      },
    }),
  );
  reg("agentforge.nexora", (id) => nexora(typeof id === "string" ? id : undefined));
  reg("agentforge.nexoraRecommend", () => nexora("rec-routing"));
  reg("agentforge.nexoraLearning", () => nexora("learn-status"));
  reg("agentforge.nexoraImpact", () => nexora("impact"));
  panel = new ChatViewProvider(context, {
    root,
    python,
    projectState: lib.projectState,
    refreshTasks: () => tree.refresh(),
    output,
  });
  const focusChat = async () => {
    try {
      await vscode.commands.executeCommand("agentforge.chat.focus");
    } catch {
      // The chat lives in the Secondary Side Bar (right). Older VS Code versions cannot host extension views there.
      const pick = await vscode.window.showWarningMessage(
        "AgentForge chat could not open. Reload the window after installing; if it still fails, update VS Code " +
          "(the chat uses the right-hand Secondary Side Bar).",
        "Reload Window",
      );
      if (pick) vscode.commands.executeCommand("workbench.action.reloadWindow");
    }
  };
  reg("agentforge.openChat", focusChat);
  reg("agentforge.addSelection", async () => {
    await focusChat();
    panel._attach();
  });
  reg("agentforge.addProvider", async () => {
    await focusChat();
    panel._addProvider();
  });
  reg("agentforge.showUsage", async () => {
    await focusChat();
    if (panel.view) panel.view.webview.postMessage({ type: "showTab", tab: "usage" });
  });
  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider("agentforge.chat", panel, {
      webviewOptions: { retainContextWhenHidden: true },
    }),
  );
  context.subscriptions.push(
    output,
    statusItem,
    vscode.window.registerTreeDataProvider("agentforgeTasks", tree),
    vscode.workspace.onDidChangeWorkspaceFolders(() => {
      updateStatusBar();
      tree.refresh();
    }),
    { dispose: () => clearTimeout(timer) },
  );
  const r = root();
  if (r) {
    const watcher = vscode.workspace.createFileSystemWatcher(
      new vscode.RelativePattern(r, ".agentforge/{config.toml,ledger.sqlite3*}"),
    );
    const onChange = () => {
      updateStatusBar();
      panel.refresh();
    };
    watcher.onDidCreate(onChange);
    watcher.onDidDelete(onChange);
    context.subscriptions.push(watcher);
  }
  updateStatusBar();
  tree.refresh();
  checkCli();
}

// The extension needs a matching AgentForge command line. Say so plainly instead of failing later.
async function checkCli() {
  const res = await cli(["--version"]);
  const fix = "In your AgentForge folder run: git pull, then pip install -e .";
  if (res.code !== 0) {
    const pick = await vscode.window.showWarningMessage(
      `AgentForge was not found for "${python()}". Install it (pip install -e . in the AgentForge folder) or set ` +
        "AgentForge: Python Path.",
      "Open Settings",
    );
    if (pick) vscode.commands.executeCommand("workbench.action.openSettings", "agentforge.pythonPath");
  } else if (!lib.versionAtLeast(res.out)) {
    vscode.window.showWarningMessage(
      `AgentForge ${res.out.trim()} is older than this extension needs (${lib.MIN_CLI}). ${fix}`,
    );
  }
}

function deactivate() {
  clearTimeout(timer);
}

module.exports = { activate, deactivate };
