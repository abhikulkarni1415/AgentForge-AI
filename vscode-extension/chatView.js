"use strict";
// The AgentForge side panel: a webview with Chat, Providers and Usage tabs.
// API keys typed here go to VS Code's SecretStorage and are passed to AgentForge only as environment variables
// of the child process. They are never written to files, sent to the webview, or logged.
const vscode = require("vscode");
const cp = require("child_process");
const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const lib = require("./lib");
const { ChatController } = require("./controller");

const KEY_LIST = "agentforge.keyEnvs";
const INSTALL = {
  claude: "https://code.claude.com/docs/en/setup",
  codex: "https://developers.openai.com/codex/cli",
  agy: "https://antigravity.google/docs",
};

class ChatViewProvider {
  constructor(context, { root, python, projectState, refreshTasks, output }) {
    this.context = context;
    this.root = root;
    this.python = python;
    this.projectState = projectState;
    this.refreshTasks = refreshTasks;
    this.output = output;
    this.view = undefined;
    this.controller = undefined;
  }

  async _env() {
    const env = { ...process.env, PYTHONIOENCODING: "utf-8" };
    for (const name of this.context.globalState.get(KEY_LIST, [])) {
      const value = await this.context.secrets.get(`agentforge.key.${name}`);
      if (value && !env[name]) env[name] = value;
    }
    return env;
  }

  _host() {
    const self = this;
    return {
      run(args, { input, onData } = {}) {
        const r = self.root();
        if (!r) return { done: Promise.resolve({ code: 1, out: "Open a folder first." }), kill() {} };
        let child;
        let stopped = false;
        const done = self._env().then((env) => {
          if (stopped) return { code: 130, out: "" };
          child = lib.spawnCli(cp.spawn, self.python(), lib.cliArgs(r, args), { cwd: r, env, input, onData });
          return child.done;
        }).catch(() => ({ code: stopped ? 130 : 1, out: stopped ? "" : "Could not prepare the AgentForge process." }));
        return { done, kill: () => { stopped = true; if (child) child.kill(); } };
      },
      load: () => self.context.workspaceState.get("agentforge.chat"),
      save: (state) => self.context.workspaceState.update("agentforge.chat", state),
      post: (msg) => {
        if (msg.type === "refreshTasks") return self.refreshTasks();
        if (self.view) self.view.webview.postMessage(msg);
      },
      projectState: () => (self.root() ? self.projectState(self.root()) : "off"),
      applyTask: (id, auto) => vscode.commands.executeCommand("agentforge.applyTask", id, auto === true),
      reviewOn: () => vscode.workspace.getConfiguration("agentforge").get("independentReview", true),
      suggestTest: () => (self.root() ? lib.suggestTestCommand(self.root(), (tool) => self._toolAvailable(tool)) : null),
      fileExists: (rel) => {
        const r = self.root();
        return !r || fs.existsSync(path.join(r, String(rel).replace(/\//g, path.sep)));
      },
      writeFile: (rel, text) => {
        const file = path.join(self.root(), rel);
        fs.mkdirSync(path.dirname(file), { recursive: true });
        fs.writeFileSync(file, text, "utf8");
        return file;
      },
      now: () => Date.now(),
    };
  }

  resolveWebviewView(view) {
    this.view = view;
    if (!this.controller) this.controller = new ChatController(this._host());
    const media = vscode.Uri.joinPath(this.context.extensionUri, "media");
    view.webview.options = { enableScripts: true, localResourceRoots: [media] };
    view.webview.html = this._html(view.webview, media);
    view.webview.onDidReceiveMessage((msg) => this._onMessage(msg));
    view.onDidChangeVisibility(() => view.visible && this.controller.push());
  }

  refresh() {
    if (this.controller) {
      this.controller.push();
      this.controller.refreshProviders();
      this.controller.refreshUsage();
    }
  }

  async _onMessage(msg) {
    try {
      switch (msg.type) {
        case "attach":
          return this._attach();
        case "setKey":
          return this._setKey(msg.env);
        case "addProvider":
          return this._addProvider();
        case "editModel":
          return this._editModel(msg.name, msg.model);
        case "editSpeed":
          return this._editSpeed(msg.name, msg.ptype, msg.chat || {});
        case "editEndpoint":
          return this._editEndpoint(msg.name, msg.base_url, msg.model);
        case "connect":
          return this._connect(msg.name, msg.type2, msg.installed);
        case "applyTask":
          return vscode.commands.executeCommand("agentforge.applyTask", msg.id);
        case "applyFiles":
          return vscode.commands.executeCommand("agentforge.applyFiles", msg.id);
        case "unapplyTask":
          return vscode.commands.executeCommand("agentforge.unapplyTask", msg.id);
        case "reviewChanges":
          return vscode.commands.executeCommand("agentforge.reviewChanges", msg.id);
        case "openDiff":
          return vscode.commands.executeCommand("agentforge.openDiff", msg.id, msg.path);
        case "pickImage": {
          const picked = await vscode.window.showOpenDialog({
            canSelectMany: true,
            filters: { Images: ["png", "jpg", "jpeg", "gif", "webp"] },
            openLabel: "Attach",
          });
          if (picked && this.view) this.view.webview.postMessage({ type: "images", paths: picked.map((u) => u.fsPath) });
          return;
        }
        case "openFile":
          return vscode.window.showTextDocument(vscode.Uri.file(msg.path));
        case "openGeneratedFile": {
          const root = this.root();
          if (!root || typeof msg.path !== "string" || path.isAbsolute(msg.path)) return;
          const underRoot = (base, file) => {
            const relative = path.relative(base, file);
            return relative && relative !== ".." && !relative.startsWith(".." + path.sep) && !path.isAbsolute(relative);
          };
          const file = path.resolve(root, msg.path);
          if (!underRoot(root, file)) return;
          try {
            if (!underRoot(fs.realpathSync(root), fs.realpathSync(file)) || !fs.statSync(file).isFile()) throw new Error();
            return await vscode.commands.executeCommand("vscode.open", vscode.Uri.file(file));
          } catch {
            return vscode.window.showWarningMessage("The generated file is unavailable in this folder.");
          }
        }
        default:
          return await this.controller.handle(msg);
      }
    } catch (err) {
      this.output.appendLine(`AgentForge panel error: ${err && err.stack ? err.stack : err}`);
    }
  }

  // Can this machine run the tool a suggested test command needs? pytest is checked in the configured Python.
  _toolAvailable(tool) {
    const opts = { cwd: this.root(), timeout: 15000, windowsHide: true, shell: process.platform === "win32" };
    try {
      const r =
        tool === "pytest"
          ? cp.spawnSync(this.python(), ["-c", "import pytest"], { ...opts, shell: false })
          : cp.spawnSync(tool, ["--version"], opts);
      return r.status === 0;
    } catch {
      return false;
    }
  }

  // Add the active file, or the selected lines, to the message as context.
  _attach() {
    if (!this.view) return;
    const ed = vscode.window.activeTextEditor;
    if (!ed) return vscode.window.showInformationMessage("Open a file first.");
    const rel = vscode.workspace.asRelativePath(ed.document.uri);
    const sel = ed.selection;
    let text = `Context: \`${rel}\``;
    if (!sel.isEmpty) {
      const code = ed.document.getText(sel).slice(0, 8000);
      text = `Context: \`${rel}\` lines ${sel.start.line + 1}-${sel.end.line + 1}:\n\`\`\`\n${code}\n\`\`\``;
    }
    this.view.webview.postMessage({ type: "insert", text });
  }

  async _setKey(envName) {
    if (!/^[A-Z_][A-Z0-9_]*$/.test(envName || "")) return;
    const value = await vscode.window.showInputBox({
      prompt: `API key for ${envName}. It is kept in VS Code's secret storage and passed only to AgentForge.`,
      password: true,
      ignoreFocusOut: true,
    });
    if (!value) return;
    await this.context.secrets.store(`agentforge.key.${envName}`, value.trim());
    const list = new Set(this.context.globalState.get(KEY_LIST, []));
    list.add(envName);
    await this.context.globalState.update(KEY_LIST, [...list]);
    vscode.window.showInformationMessage(`Key saved for ${envName}.`);
    this.controller.refreshProviders();
  }

  async _addProvider() {
    const name = await vscode.window.showInputBox({
      prompt: "Short name for the provider (lowercase), e.g. groq or openrouter",
      validateInput: (v) => (/^[a-z][a-z0-9-]{0,30}$/.test(v) ? null : "Lowercase letters, digits and hyphens"),
    });
    if (!name) return;
    const baseUrl = await vscode.window.showInputBox({
      prompt: "OpenAI-compatible base URL (ends with /v1 for most services)",
      value: "http://localhost:3001/v1",
      validateInput: (v) => (/^https?:\/\//.test(v) ? null : "Must start with http:// or https://"),
    });
    if (!baseUrl) return;
    const model = await vscode.window.showInputBox({ prompt: "Model name", value: "auto" });
    if (model === undefined) return;
    const keyEnv = `${name.toUpperCase().replace(/-/g, "_")}_API_KEY`;
    const res = await this._host()
      .run(["providers", "add", name, "--base-url", baseUrl, "--model", model || "auto", "--key-env", keyEnv])
      .done;
    if (res.code !== 0) return vscode.window.showErrorMessage(res.out.trim() || "Could not add the provider.");
    await this._setKey(keyEnv);
    this.controller.refreshProviders();
  }

  async _editModel(name, model) {
    const value = await vscode.window.showInputBox({
      prompt: `Model for ${name} (for Claude: sonnet, opus or haiku). Leave empty to use the CLI's own default.`,
      value: model || "",
      ignoreFocusOut: true,
    });
    if (value === undefined) return;
    const res = await this._host().run(["providers", "set", name, "--model", value.trim() || "default"]).done;
    if (res.code !== 0) return vscode.window.showErrorMessage(res.out.trim() || "Could not save the model.");
    await this.controller.refreshProviders();
    const pick = await vscode.window.showInformationMessage(
      value.trim() ? `${name} will use model ${value.trim()}.` : `${name} will use its default model.`,
      "Test now",
    );
    if (pick) this.controller.testProvider(name);
  }

  // Chat speed presets. Tasks are not affected: they keep the provider's normal model and turn limit.
  async _editSpeed(name, ptype, chat) {
    const claude = ptype === "claude";
    const codex = ptype === "codex";
    const presets = [
      {
        label: "Fast",
        detail: claude ? "Haiku, 4 turns, read-only tools, no MCP start-up" : codex ? "low effort, 4 turns" : "4 turns",
        args: ["--turns", "4", ...(claude ? ["--model", "haiku", "--fast-start", "on", "--tools", "Read,Grep,Glob"] : []), ...(codex ? ["--effort", "low"] : [])],
      },
      {
        label: "Balanced (default)",
        detail: claude ? "Sonnet, 8 turns, read-only tools, no MCP start-up" : codex ? "low effort, 8 turns" : "8 turns",
        args: ["--turns", "8", ...(claude ? ["--model", "sonnet", "--fast-start", "on", "--tools", "Read,Grep,Glob"] : []), ...(codex ? ["--effort", "low"] : [])],
      },
      {
        label: "Thorough",
        detail: claude ? "your default model, 20 turns, all tools, loads your MCP servers" : codex ? "medium effort, 20 turns" : "20 turns",
        args: ["--turns", "20", ...(claude ? ["--model", "default", "--fast-start", "off", "--tools", "default"] : []), ...(codex ? ["--effort", "medium"] : [])],
      },
      { label: "Custom…", detail: "choose the model and the turn limit yourself", args: null },
    ];
    const now = `now: ${chat.model || "CLI default model"}, ${chat.max_turns || "?"} turns${chat.effort ? ", " + chat.effort + " effort" : ""}${chat.fast_start ? ", fast start" : ""}${chat.tools != null ? ", tools: " + (chat.tools || "none") : ""}`;
    const pick = await vscode.window.showQuickPick(presets, { title: `Chat speed for ${name}`, placeHolder: now });
    if (!pick) return;
    let args = pick.args;
    if (!args) {
      const model = await vscode.window.showInputBox({
        prompt: `Chat model for ${name} (for Claude: haiku is fastest, sonnet balanced, opus strongest; "default" = the CLI's own)`,
        value: chat.model || "default",
        ignoreFocusOut: true,
      });
      if (model === undefined) return;
      const turns = await vscode.window.showInputBox({
        prompt: "Most tool turns per chat answer (fewer is faster; 1 to 100)",
        value: String(chat.max_turns || 8),
        validateInput: (v) => (/^\d+$/.test(v) && +v >= 1 && +v <= 100 ? null : "A number from 1 to 100"),
        ignoreFocusOut: true,
      });
      if (turns === undefined) return;
      args = ["--model", model.trim() || "default", "--turns", turns];
    }
    const res = await this._host().run(["providers", "speed", name, ...args]).done;
    if (res.code !== 0) return vscode.window.showErrorMessage(res.out.trim() || "Could not save the chat speed.");
    await this.controller.refreshProviders();
    vscode.window.showInformationMessage(`${name} chat speed: ${pick.label.replace(" (default)", "")}.`);
  }

  async _editEndpoint(name, baseUrl, model) {
    const url = await vscode.window.showInputBox({
      prompt: `Base URL for ${name}. For a server on another computer in your network use its IP, e.g. http://192.168.1.50:3001/v1`,
      value: baseUrl || "http://localhost:3001/v1",
      ignoreFocusOut: true,
      validateInput: (v) => (/^https?:\/\/\S+/.test(v.trim()) ? null : "Must start with http:// or https://"),
    });
    if (!url) return;
    const newModel = await vscode.window.showInputBox({ prompt: `Model for ${name}`, value: model || "auto" });
    if (newModel === undefined) return;
    const res = await this._host()
      .run(["providers", "set", name, "--base-url", url.trim(), "--model", newModel.trim() || "auto"]).done;
    if (res.code !== 0) return vscode.window.showErrorMessage(res.out.trim() || "Could not save the URL.");
    await this.controller.refreshProviders();
    const pick = await vscode.window.showInformationMessage(`${name} now uses ${url.trim()}.`, "Test now");
    if (pick) this.controller.testProvider(name);
  }

  // Sign in through the provider's own official CLI in a terminal the user can see.
  async _connect(name, type, installed) {
    if (!installed) {
      const url = INSTALL[type];
      const pick = await vscode.window.showInformationMessage(
        `${name} is not installed on this computer. Install it from the official page, then press Refresh.`,
        "Open install page",
      );
      if (pick && url) vscode.env.openExternal(vscode.Uri.parse(url));
      return;
    }
    const term = vscode.window.createTerminal({ name: `AgentForge: sign in to ${name}`, cwd: this.root() });
    term.show();
    if (type === "claude") {
      term.sendText("claude");
      vscode.window.showInformationMessage("In the terminal, type /login and follow the steps. Then press Refresh.");
    } else if (type === "codex") term.sendText("codex login");
    else if (type === "agy") term.sendText("agy login");
  }

  _html(webview, media) {
    const nonce = crypto.randomBytes(16).toString("base64");
    const css = webview.asWebviewUri(vscode.Uri.joinPath(media, "main.css"));
    const js = webview.asWebviewUri(vscode.Uri.joinPath(media, "main.js"));
    return `<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}';">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link href="${css}" rel="stylesheet"><title>AgentForge</title></head>
<body><div id="app">
  <div class="tabs">
    <button class="tab active" data-tab="chat">Chat</button>
    <button class="tab" data-tab="providers">Providers</button>
    <button class="tab" data-tab="usage">Usage</button>
  </div>
  <section class="view active" id="view-chat">
    <div class="sessions">
      <select id="session" aria-label="Chats"></select>
      <button class="icon-btn" id="new" title="New chat" aria-label="New chat">+</button>
      <button class="icon-btn" id="delete" title="Delete this chat" aria-label="Delete this chat">🗑︎</button>
    </div>
    <div id="messages"></div>
    <div id="status" hidden>
      <span class="spinner" aria-hidden="true"></span>
      <span id="status-label" role="status"></span>
      <span id="status-time" aria-hidden="true"></span>
    </div>
    <div class="composer">
      <label class="file-path" id="file-path-row" hidden>File path
        <input id="file-path" placeholder="docs/guide.md" autocomplete="off" spellcheck="false">
      </label>
      <textarea id="prompt" rows="2" aria-label="Message" title="Shift+Enter for a new line. Type / for commands." placeholder="Ask AgentForge…"></textarea>
      <div id="images" class="images" hidden></div>
      <div class="composer-toolbar">
        <div class="composer-options">
          <select id="mode" title="Mode" aria-label="Mode">
            <option value="auto" title="Answer questions or change files">Auto mode</option>
            <option value="create">Create file</option>
            <option value="ask">Ask (read-only)</option>
            <option value="plan" title="Plan a change across repositories">Plan</option>
            <option value="task" title="Run a task in an isolated worktree">Task</option>
          </select>
          <select id="provider" title="Provider" aria-label="Provider"><option value="auto">Auto</option></select>
          <input id="model" list="model-list" placeholder="Default model" aria-label="Model" title="Model for Ask" hidden disabled>
          <datalist id="model-list"></datalist>
          <select id="effort" title="Reasoning effort for Ask" aria-label="Reasoning effort" hidden disabled><option value="">Default effort</option></select>
        </div>
        <div class="composer-actions">
          <button class="icon-btn" id="attach" title="Add the open file or selection" aria-label="Add the open file or selection">@</button>
          <button class="icon-btn" id="image" title="Attach an image to the next Ask message">Image</button>
          <label id="web-label" title="Allow live web search if the project permits it"><input type="checkbox" id="web"> Web</label>
          <button class="primary" id="send" title="Send (Enter)" aria-label="Send (Enter)">↑</button>
        </div>
      </div>
    </div>
    <div class="footer">
      <button id="tokens" title="Who used how many tokens">Tokens: —</button>
      <span id="context" title="How full the provider's context window was after the last answer"></span>
    </div>
  </section>
  <section class="view" id="view-providers">
    <div class="cards">
      <div class="btns"><button class="primary" id="add-provider">Add provider</button>
      <button class="secondary" id="refresh-providers">Refresh</button></div>
      <div id="provider-cards"></div>
    </div>
    <p class="note">Claude Code, Codex and Antigravity sign in through their own official CLIs; AgentForge never sees those
    credentials. HTTP providers such as FreeLLMAPI use an API key kept in VS Code's secret storage.</p>
  </section>
  <section class="view" id="view-usage">
    <div class="cards"><div class="btns"><button class="secondary" id="refresh-usage">Refresh</button></div>
    <div id="usage-body"></div></div>
    <p class="note">Tokens recorded by AgentForge for chats, plans and tasks in this folder. Unknown usage is shown as
    “unknown” and never counted as zero. Work done in Claude Code or Codex directly is not included.</p>
  </section>
  <div id="toast"></div>
</div>
<script nonce="${nonce}" src="${js}"></script>
</body></html>`;
  }
}

module.exports = { ChatViewProvider };
