"use strict";
// Pure helpers for the AgentForge extension. No VS Code API here, so they can be tested with `node --test`.
const fs = require("fs");
const path = require("path");

const DONE = new Set(["awaiting_approval", "completed"]);
const RESUMABLE = new Set(["paused", "running", "needs_review", "queued", "cancelled"]);
const ICONS = {
  awaiting_approval: "pass",
  completed: "check",
  running: "sync~spin",
  paused: "debug-pause",
  failed: "error",
  needs_review: "eye",
  queued: "clock",
};

function pythonCommand(setting, platform) {
  if (setting && setting.trim()) return setting.trim();
  return platform === "win32" ? "python" : "python3";
}

function cliArgs(root, args) {
  return ["-m", "agentforge", "-C", root, ...args];
}

function projectState(root) {
  const cfg = path.join(root, ".agentforge", "config.toml");
  if (!fs.existsSync(cfg)) return "off";
  const text = fs.readFileSync(cfg, "utf8");
  return /^\s*\[repos\.[^\]]+\]/m.test(text) ? "workspace" : "on";
}

function isMultiRepoTask(text) {
  return /^\s*\[\[task\.repos\]\]/m.test(text);
}

function childGitRepos(root) {
  let entries = [];
  try {
    entries = fs.readdirSync(root, { withFileTypes: true });
  } catch {
    return [];
  }
  return entries
    .filter((e) => e.isDirectory() && !e.name.startsWith(".") && fs.existsSync(path.join(root, e.name, ".git")))
    .map((e) => path.join(root, e.name));
}

function fmtTokens(n) {
  return n === null || n === undefined ? "unknown" : Number(n).toLocaleString("en-US");
}

// Group workspace sub-tasks (`<id>--<repo>`) under their parent task.
function buildTree(tasks) {
  const byId = new Map(tasks.map((t) => [t.id, { ...t, children: [] }]));
  const roots = [];
  for (const t of byId.values()) {
    const i = t.id.indexOf("--");
    const parent = i > 0 ? byId.get(t.id.slice(0, i)) : undefined;
    if (parent) parent.children.push(t);
    else roots.push(t);
  }
  return roots.sort((a, b) => (b.updated || 0) - (a.updated || 0));
}

function describe(task) {
  return `${task.status} · in ${fmtTokens(task.input_tokens)} / out ${fmtTokens(task.output_tokens)}`;
}

// Buttons under a verified task in the chat. Applying writes uncommitted changes (Source Control); the owner commits.
function verifiedActions(taskId) {
  return [
    { label: "Review changes", message: { type: "reviewChanges", id: taskId } },
    { label: "Apply to my folder", message: { type: "applyTask", id: taskId } },
    { label: "Choose files…", message: { type: "applyFiles", id: taskId } },
  ];
}

// Rows of the changed-files card in the chat, from `agentforge changes --json`.
function fileRows(rows) {
  return (rows || []).map((r) => ({
    path: String(r.path),
    added: r.added === null || r.added === undefined ? null : Number(r.added),
    deleted: r.deleted === null || r.deleted === undefined ? null : Number(r.deleted),
  }));
}

// The review picker: actions first, then one row per file (picking a file opens its diff).
function reviewItems(id, rows) {
  const n = rows.length;
  return [
    { label: "$(check-all) Accept all", description: `${n} file(s) as uncommitted changes, nothing committed`, action: "all" },
    { label: "$(checklist) Accept chosen files…", description: "pick files, the rest stay out", action: "some" },
    { label: "$(close) Reject", description: `leave your folder as it is (branch agentforge/${id} is kept)`, action: "reject" },
    { label: "", kind: -1 },
    ...rows.map((r) => ({
      label: `$(diff) ${r.path}`,
      description: r.added === null || r.added === undefined ? "binary" : `+${r.added} -${r.deleted}`,
      action: "diff",
      path: r.path,
      binary: r.added === null || r.added === undefined,
    })),
  ];
}

// Query of an "agentforge-git:" document: a file at a git revision (empty when the file does not exist there).
function gitQuery(ref, file) {
  return `ref=${encodeURIComponent(ref)}&path=${encodeURIComponent(file)}`;
}

function parseGitQuery(q) {
  const out = {};
  for (const part of String(q || "").split("&")) {
    const i = part.indexOf("=");
    if (i > 0) out[part.slice(0, i)] = decodeURIComponent(part.slice(i + 1));
  }
  return out;
}

// Quick-pick rows for per-file accept, from `agentforge changes --json`.
function changeItems(rows) {
  return rows.map((r) => ({
    label: r.path,
    description: r.added === null || r.added === undefined ? "binary" : `+${r.added} -${r.deleted}`,
    path: r.path,
    picked: true,
  }));
}

function contextValue(task) {
  if (RESUMABLE.has(task.status) && !task.id.includes("--")) return "resumable";
  if (DONE.has(task.status) && task.branch && !task.id.includes("--")) return "worktree-applicable";
  return task.worktree ? "worktree" : "task";
}

function anyRunning(tasks) {
  return tasks.some((t) => t.status === "running");
}

// Add the model and effort choices the panel's pickers offer, from `providers registry --json` (capabilities)
// and `models list --json` (model registry). Unknown or missing data leaves the pickers off, never guessed.
const DEFAULT_EFFORTS = ["low", "medium", "high"];
function withPickers(rows, registry, models) {
  const caps = new Map((Array.isArray(registry) ? registry : []).map((r) => [r.name, r.capabilities || {}]));
  const list = Array.isArray(models) ? models : [];
  return rows.map((r) => {
    const c = caps.get(r.name) || {};
    const eff = c["reasoning.effort"] || {};
    const sel = c["model.select"] || {};
    const efforts = eff.status === "supported" ? (eff.values && eff.values.length ? eff.values : DEFAULT_EFFORTS) : [];
    const ids = list
      .filter((m) => m.provider === r.name && m.enabled !== false && m.lifecycle !== "retired")
      .map((m) => m.model_id || m.id)
      .filter(Boolean);
    return { ...r, efforts, model_select: sel.status === "supported", models: [...new Set(ids)] };
  });
}

module.exports = {
  withPickers,
  DONE,
  ICONS,
  RESUMABLE,
  anyRunning,
  buildTree,
  childGitRepos,
  cliArgs,
  contextValue,
  changeItems,
  verifiedActions,
  describe,
  fmtTokens,
  isMultiRepoTask,
  projectState,
  pythonCommand, fileRows, reviewItems, gitQuery, parseGitQuery };

// ---------------------------------------------------------------- chat panel helpers
// Forge-themed status words shown while a provider is working.
const STATUS_WORDS = [
  "Thinking", "Fetching", "Ebbing", "Forging", "Smelting", "Tempering", "Hammering", "Kindling", "Annealing",
  "Pondering", "Sifting", "Weaving", "Distilling", "Untangling", "Charting", "Mulling", "Polishing", "Brewing",
  "Sketching", "Stoking", "Quenching", "Riveting", "Whittling", "Assaying",
];

function statusWord(seed) {
  const i = Math.abs(Math.floor(seed)) % STATUS_WORDS.length;
  return STATUS_WORDS[i];
}

function newSession(now = Date.now()) {
  return { id: `s${now.toString(36)}`, title: "New chat", created: now, messages: [], providerSessions: {} };
}

function sessionTitle(text) {
  const t = String(text || "").replace(/\s+/g, " ").trim();
  return t.length > 40 ? `${t.slice(0, 39)}…` : t || "New chat";
}

const SLASH = {
  "/help": "Show what the panel can do",
  "/clear": "Start a new chat",
  "/plan": "Plan a change across repositories: /plan <what should change>",
  "/task": "Run a Kernel task in an isolated worktree: /task <what should change>",
  "/status": "Show AgentForge tasks",
  "/usage": "Show token use per provider",
  "/providers": "Show and connect providers",
  "/mcp": "Manage MCP servers and call tools",
  "/plugins": "Manage project plugins",
  "/skills": "Inspect and manage skills",
  "/agents": "Inspect and manage agents",
  "/models": "Inspect and manage models",
  "/context": "Inspect context and checkpoints",
  "/memory": "Recall and manage project memory",
  "/knowledge": "Inspect the persistent project knowledge",
  "/compact": "Save a context checkpoint",
  "/resume": "Recover a context checkpoint",
  "/diagnostics": "Show runtime and enabled intelligence stages",
};

function parseSlash(text) {
  const m = String(text || "").match(/^\s*(\/[a-z]+)(?:\s+([\s\S]*))?$/);
  if (!m || !SLASH[m[1]]) return null;
  return { command: m[1], rest: (m[2] || "").trim() };
}

function slug(text, limit = 30) {
  const s = String(text || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  return s.slice(0, limit).replace(/-+$/g, "") || "task";
}

function tomlString(s) {
  return JSON.stringify(String(s)); // a JSON string is a valid TOML basic string
}

function taskToml(objective, acceptance, now = Date.now(), { review = true } = {}) {
  const id = `${slug(objective, 30)}-${now.toString(36).slice(-5)}`;
  const tests = (Array.isArray(acceptance) ? acceptance : [acceptance]).map((c) => String(c).trim()).filter(Boolean);
  if (!tests.length) throw new Error("A task needs at least one test command that proves it works.");
  const body = [
    "[task]",
    `id = ${tomlString(id)}`,
    `objective = ${tomlString(objective)}`,
    `acceptance = [${tests.map(tomlString).join(", ")}]`,
    // The owner's setting "agentforge.independentReview" = false: tests/gates only, no second-provider review.
    ...(review ? [] : ["require_review = false"]),
    "",
  ].join("\n");
  return { id, body };
}

function parsePlanPath(out) {
  const m = String(out || "").match(/Plan written to (.+?\.toml)/);
  return m ? m[1].trim() : null;
}

function parseJson(out) {
  const text = String(out || "").trim();
  try {
    return JSON.parse(text);
  } catch {
    const start = text.indexOf("{");
    const end = text.lastIndexOf("}");
    if (start >= 0 && end > start) {
      try {
        return JSON.parse(text.slice(start, end + 1));
      } catch {
        return null;
      }
    }
    return null;
  }
}

// Spawn the CLI. Returns { done: Promise<{code, out}>, kill() }. `spawn` is injectable for tests.
// Parse one line of `agentforge chat --stream` output; anything that is not an event object is ignored.
function parseEvent(line) {
  const t = String(line || "").trim();
  if (!t.startsWith("{")) return null;
  try {
    const ev = JSON.parse(t);
    return ev && typeof ev.type === "string" ? ev : null;
  } catch {
    return null;
  }
}

// Put the panel's and the CLI's timings on one clock. waited_s is what the user waited (panel clock); the CLI
// reports its own stages from its start, so start-up (Python launch, imports, exit) is the difference.
function answerTimes(waitedS, data) {
  const t = (data && data.timings) || {};
  const py = data && typeof data.elapsed_s === "number" ? data.elapsed_s : null;
  const startup = py === null ? null : Math.max(0, Math.round((waitedS - py) * 10) / 10);
  const out = { elapsed_s: waitedS };
  if (startup === null) return out;
  const at = (v) => (typeof v === "number" ? Math.round((startup + v) * 10) / 10 : undefined);
  out.first_s = at(t.first_token);
  out.timings = { startup, setup: at(t.setup), connected: at(t.connected), first_token: out.first_s, provider_done: at(t.total) };
  return out;
}

function spawnCli(spawn, command, argv, { cwd, env, input, onData, platform = process.platform } = {}) {
  let proc;
  let out = "";
  // A stop asked for by the user always reports 130: on Windows `taskkill /F` ends the tree with exit code 1,
  // so the close code alone cannot tell a Stop from a failure.
  let killed = false;
  const done = new Promise((resolve) => {
    try {
      proc = spawn(command, argv, { cwd, env });
    } catch (err) {
      return resolve({ code: 1, out: String(err) });
    }
    const feed = (d) => {
      const s = d.toString();
      out += s;
      if (onData) onData(s);
    };
    for (const stream of [proc.stdout, proc.stderr]) {
      if (stream.setEncoding) stream.setEncoding("utf8");
      stream.on("data", feed);
    }
    // A child can exit before it finishes reading stdin. Its exit status and stderr report the failure.
    if (proc.stdin.on) proc.stdin.on("error", () => {});
    proc.on("error", (err) => resolve({ code: 1, out: `Could not start ${command}: ${err.message}` }));
    proc.on("close", (code) => resolve({ code: killed || code === null ? 130 : code, out }));
    if (input !== undefined) proc.stdin.end(input);
    else proc.stdin.end();
  });
  // Stop the whole process tree: on Windows the provider CLI is a child of Python and would keep running.
  const kill = () => {
    if (!proc) return;
    killed = true;
    if (platform === "win32" && proc.pid) {
      try {
        const terminate = spawn("taskkill", ["/pid", String(proc.pid), "/T", "/F"]);
        terminate.on("error", () => proc.kill());
        terminate.on("close", (code) => { if (code !== 0) proc.kill(); });
        return;
      } catch {
        /* fall through */
      }
    }
    proc.kill();
  };
  return { done, kill };
}

function formatTokens(n) {
  if (n === null || n === undefined) return "unknown";
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return String(n);
}

module.exports.STATUS_WORDS = STATUS_WORDS;
module.exports.SLASH = SLASH;
Object.assign(module.exports, {
  answerTimes,
  formatTokens,
  newSession,
  parseJson,
  parseEvent,
  parsePlanPath,
  parseSlash,
  sessionTitle,
  slug,
  spawnCli,
  statusWord,
  taskToml,
});

const MIN_CLI = "0.4.0";

// True when a version like "0.3.0.dev0" is at least `min` (compares the numeric parts only).
function versionAtLeast(version, min = MIN_CLI) {
  const parse = (v) => String(v || "").trim().split(".").slice(0, 3).map((x) => parseInt(x, 10) || 0);
  const a = parse(version);
  const b = parse(min);
  for (let i = 0; i < 3; i++) {
    if (a[i] !== b[i]) return a[i] > b[i];
  }
  return true;
}

Object.assign(module.exports, { MIN_CLI, versionAtLeast });

// ---------------------------------------------------------------- Nexora M2-M4 menu
// Every entry maps to one `agentforge` CLI command. None of them calls a model provider: provider calls stay in
// the chat panel and in tasks, where the ledger and budgets apply. `input` asks the owner for a value first;
// `owner: true` marks an owner action, which the CLI only accepts with --yes, so the extension asks for an
// explicit confirmation before adding it.
const NEXORA_ACTIONS = [
  // M2 intelligent core
  { group: "M2 · Core", id: "runtime", label: "Runtime info", detail: "Version, commit and enabled stages", args: ["runtime"] },
  { group: "M2 · Core", id: "route", label: "Explain routing", detail: "Which provider, model and effort a request would use (no call)", args: ["route"], input: { prompt: "Describe the request", placeholder: "fix the login bug" } },
  { group: "M2 · Core", id: "models", label: "Model registry", detail: "List known models", args: ["models", "list"] },
  { group: "M2 · Core", id: "profiles", label: "Model profiles", detail: "Success and cost per model from the ledger", args: ["benchmark", "profiles"] },
  { group: "M2 · Core", id: "index-status", label: "Index status", detail: "Local repository index", args: ["index", "status"] },
  { group: "M2 · Core", id: "index-update", label: "Update index", detail: "Re-index changed files (local, no call)", args: ["index", "update"] },
  { group: "M2 · Core", id: "index-search", label: "Search index", detail: "Find code in the local index", args: ["index", "search"], input: { prompt: "Search for", placeholder: "parse_config" }, inputSpread: true },
  { group: "M2 · Core", id: "context", label: "Context status", detail: "Context size and compaction state", args: ["context", "status"] },
  { group: "M2 · Core", id: "memory", label: "Recall memory", detail: "Search project memory", args: ["memory", "recall"], input: { prompt: "Recall about", placeholder: "database" }, inputSpread: true },
  { group: "M2 · Core", id: "permissions", label: "Permission rules", detail: "Web/MCP/sandbox rules and which providers honour them", args: ["permissions"] },
  { group: "M2 · Core", id: "mcp-servers", label: "MCP servers (client)", detail: "External MCP servers in [mcp_servers]", args: ["mcp-client", "servers"] },
  { group: "M2 · Core", id: "mcp-tools", label: "MCP server tools", detail: "Starts the server and lists its tools (no model call)", args: ["mcp-client", "tools"], input: { prompt: "Server name", placeholder: "docs" } },
  { group: "M2 · Core", id: "artifacts", label: "Artifacts", detail: "Every file Nexora created, with versions", args: ["artifact", "list"] },
  // M3 knowledge core
  { group: "M3 · Knowledge", id: "graph-status", label: "Knowledge graph status", args: ["graph", "status"] },
  { group: "M3 · Knowledge", id: "graph-update", label: "Update knowledge graph", detail: "Local, no call", args: ["graph", "update"] },
  { group: "M3 · Knowledge", id: "graph-query", label: "Query knowledge graph", args: ["graph", "query"], input: { prompt: "Query", placeholder: "UserService" }, inputSpread: true },
  { group: "M3 · Knowledge", id: "impact", label: "Impact analysis", detail: "What a change to a symbol, file, endpoint or table affects", args: ["impact"], input: { prompt: "Symbol, file, endpoint or table", placeholder: "src/app/auth.py" } },
  { group: "M3 · Knowledge", id: "xrepo", label: "Cross-repository status", detail: "Multi-repo workspaces only", args: ["xrepo", "status"] },
  { group: "M3 · Knowledge", id: "plan", label: "Plan a request", detail: "Evidence, impact, skill, workflow and agents (no call)", args: ["plan"], input: { prompt: "Request", placeholder: "add rate limiting to the API" }, inputSpread: true },
  { group: "M3 · Knowledge", id: "agents", label: "Agents", args: ["agents", "list"] },
  { group: "M3 · Knowledge", id: "skills", label: "Skills", args: ["skills", "list"] },
  { group: "M3 · Knowledge", id: "workflows", label: "Workflows", args: ["workflow", "list"] },
  { group: "M3 · Knowledge", id: "connectors", label: "Connectors health", args: ["connectors", "health"] },
  { group: "M3 · Knowledge", id: "plugins", label: "Domain plugins", args: ["plugins", "list"] },
  { group: "M3 · Knowledge", id: "knowledge", label: "Knowledge report", args: ["knowledge", "report"] },
  { group: "M3 · Knowledge", id: "m3-eval", label: "M3 evaluation", detail: "Fixture checks (no call)", args: ["m3-eval"] },
  // M4 adaptive intelligence
  { group: "M4 · Adaptive", id: "learn-status", label: "Learning status", args: ["learn", "status"] },
  { group: "M4 · Adaptive", id: "learn-sync", label: "Record finished tasks as experience", detail: "learn sync", args: ["learn", "sync"] },
  { group: "M4 · Adaptive", id: "learn-list", label: "Experience records", args: ["learn", "list"] },
  { group: "M4 · Adaptive", id: "outcome", label: "Task outcome", detail: "Evaluate one task", args: ["outcome"], input: { prompt: "Task id", placeholder: "fix-login" } },
  { group: "M4 · Adaptive", id: "failures", label: "Repeated failures", args: ["failures"] },
  { group: "M4 · Adaptive", id: "rec-routing", label: "Routing recommendation", args: ["recommend", "routing"] },
  { group: "M4 · Adaptive", id: "rec-profiles", label: "Provider profiles", args: ["recommend", "profiles"] },
  { group: "M4 · Adaptive", id: "rec-retrieval", label: "Retrieval recommendation", args: ["recommend", "retrieval"] },
  { group: "M4 · Adaptive", id: "rec-workflow", label: "Workflow recommendation", args: ["recommend", "workflow"] },
  { group: "M4 · Adaptive", id: "rec-skills", label: "Skill recommendation", args: ["recommend", "skills"] },
  { group: "M4 · Adaptive", id: "adapt", label: "Adaptive plan", detail: "How learning would change a request (no call)", args: ["adapt"], input: { prompt: "Request", placeholder: "fix the flaky test" }, inputSpread: true },
  { group: "M4 · Adaptive", id: "policies", label: "Policies", args: ["policy", "list"] },
  { group: "M4 · Adaptive", id: "policy-history", label: "Policy history", args: ["policy", "history"] },
  { group: "M4 · Adaptive", id: "experiments", label: "Experiments", args: ["experiment", "list"] },
  { group: "M4 · Adaptive", id: "evolve", label: "Evolution proposals", args: ["evolve", "list"] },
  { group: "M4 · Adaptive", id: "evolve-suggest", label: "Suggest improvements", detail: "From the evidence (proposals only)", args: ["evolve", "suggest"] },
  { group: "M4 · Adaptive", id: "cap-diff", label: "Capability changes", detail: "What is new or gone since the last scan", args: ["capabilities", "diff"] },
  { group: "M4 · Adaptive", id: "cap-health", label: "Capability health", args: ["capabilities", "health"] },
  { group: "M4 · Adaptive", id: "schedule", label: "Scheduler status", args: ["schedule", "status"] },
  { group: "M4 · Adaptive", id: "schedule-audit", label: "Scheduler audit", args: ["schedule", "audit"] },
  { group: "M4 · Adaptive", id: "m4-eval", label: "M4 evaluation", detail: "13 checks on synthetic data (no call)", args: ["m4-eval"] },
  // Owner actions (the CLI refuses them without --yes)
  { group: "Owner actions", id: "policy-approve", label: "Approve a policy", args: ["policy", "approve"], input: { prompt: "Policy id", placeholder: "p-…" }, owner: true },
  { group: "Owner actions", id: "policy-activate", label: "Activate a policy", args: ["policy", "activate"], input: { prompt: "Policy id", placeholder: "p-…" }, owner: true },
  { group: "Owner actions", id: "policy-suspend", label: "Suspend a policy", args: ["policy", "suspend"], input: { prompt: "Policy id", placeholder: "p-…" }, owner: true },
  { group: "Owner actions", id: "policy-rollback", label: "Roll back a policy", args: ["policy", "rollback"], input: { prompt: "Policy id", placeholder: "p-…" }, owner: true },
  { group: "Owner actions", id: "learn-enable", label: "Switch learning on", detail: "Needed for recommendations and learn sync", args: ["learn", "enable"], owner: true },
  { group: "Owner actions", id: "learn-disable", label: "Switch learning off", args: ["learn", "disable"], owner: true },
  { group: "Owner actions", id: "learn-freeze", label: "Freeze learning", detail: "Stop all adaptive changes", args: ["learn", "freeze"], owner: true },
  { group: "Owner actions", id: "learn-unfreeze", label: "Unfreeze learning", args: ["learn", "unfreeze"], owner: true },
];

// The argv for one menu entry. `value` is the owner's input (if the entry asks for one); `confirmed` adds --yes
// to an owner action. Returns null when a required input is missing.
function nexoraArgs(action, value, confirmed = false) {
  const args = [...action.args];
  if (action.input) {
    const v = String(value || "").trim();
    if (!v) return null;
    if (action.inputSpread) args.push(...v.split(/\s+/));
    else args.push(v);
  }
  if (action.owner && confirmed) args.push("--yes");
  return args;
}

// True when the installed CLI is older than the Nexora commands (argparse says "invalid choice").
function missingNexora(out) {
  return /invalid choice/.test(String(out || ""));
}

Object.assign(module.exports, { NEXORA_ACTIONS, nexoraArgs, missingNexora });

// A workflow run id the CLI accepts (letters, digits, '.', '_' or '-', at most 80).
function workflowRunId(name, now) {
  return `${String(name).replace(/[^\w.-]/g, "-").slice(0, 40)}-${Number(now).toString(36)}`;
}
Object.assign(module.exports, { workflowRunId });

// A test command that fits the open project, for when the Task test box is empty. Only commands the project
// itself defines or clearly uses; null when nothing fits (the owner must then type one).
// `available(tool)` says whether a tool can run on this machine ("pytest", "npm", "cargo", "go"); a command whose
// tool is missing would fail every attempt, so it is never suggested.
function suggestTestCommand(root, available = () => true) {
  const has = (rel) => fs.existsSync(path.join(root, rel));
  if (has("package.json") && available("npm")) {
    try {
      const pkg = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
      const t = pkg.scripts && pkg.scripts.test;
      if (t && !/no test specified/.test(t)) return "npm test";
      if (pkg.scripts && pkg.scripts.build) return "npm run build";
    } catch {
      // unreadable package.json: fall through
    }
  }
  if (has("pytest.ini") || has("tests") || has("test") || has("conftest.py")) {
    if ((has("pyproject.toml") || has("setup.py") || has("pytest.ini") || has("conftest.py")) && available("pytest"))
      return "python -m pytest -q";
  }
  if (has("pyproject.toml") || has("setup.py") || has("requirements.txt")) return "python -m compileall -q .";
  if (has("Cargo.toml") && available("cargo")) return "cargo test";
  if (has("go.mod") && available("go")) return "go test ./...";
  return null;
}

Object.assign(module.exports, { suggestTestCommand });

// The check used when a task has no test command at all (for example a Markdown file): conflict markers and
// whitespace errors only. The independent review remains the main check.
const NO_TEST_CHECK = "git diff --check";
Object.assign(module.exports, { NO_TEST_CHECK });

// Auto mode: does this message ask for a change (a Task) rather than an answer (read-only)? Plain-word check on
// the request; questions ("what", "why", "how", "?") stay read-only even when they mention a change verb.
const CHANGE_WORDS =
  /\b(create|write|add|fix|change|update|edit|implement|refactor|remove|delete|rename|make|generate|build|move|replace|convert|insert|append|save|banav\w*|kar\w*|tayar\w*|lih\w*|badal\w*)\b/i;
const QUESTION = /^\s*(what|why|how|where|which|who|when|is|are|does|do|can|could|should|explain|show|list|tell|kay|ka|kasa|kuthe)\b|\?\s*$/i;
function wantsChange(text) {
  const t = String(text || "");
  if (QUESTION.test(t)) return false;
  return CHANGE_WORDS.test(t);
}
Object.assign(module.exports, { wantsChange });

// Artifact fast path: a request to create ONE new file (txt, md, json, csv, html, xml, svg, yaml, mermaid, and
// docx/xlsx/pptx/pdf with the optional office extra). Content inside a fenced block is the user's own and is written as-is (no provider call); otherwise one provider call writes it.
// Edits of existing files, code files and several files stay a Task.
const ARTIFACT_EXTENSION = /\.(?:txt|md|markdown|json|csv|html?|xml|svg|ya?ml|mmd|mermaid|docx|xlsx|pptx|pdf)$/i;
const FILE_REFERENCE = /"([^"\n]+)"|'([^'\n]+)'|`([^`\n]+)`|(?:^|[\s(])([^\s"'`(),:;!?]+\.[a-z0-9]+)(?=$|[\s),:;!?]|\.(?:\s|$))/giu;
const SPACED_PATH = /(?:^|[\s(])[^\s"'`()]+[/\\][^\s"'`()]+[ \t]+[^\n"'`()]+\.(?:txt|md|markdown|json|csv|html?|xml|svg|ya?ml|mmd|mermaid|docx|xlsx|pptx|pdf)\b/i;
const CREATE_WORDS = /\b(create|write|make|generate|new|save|banav\w*|tayar\w*|lih\w*)\b/i;
const EDIT_WORDS = /\b(fix|change|update|edit|refactor|remove|delete|rename|move|replace|insert|append|modify|badal\w*)\b/i;
const CODE_FILE = /\.(py|js|ts|tsx|jsx|java|cs|go|rs|rb|php|c|cpp|h|toml|sql|css|sh|ps1)\b/i;
function literalArtifact(text) {
  const start = /^([`]{3,}|~{3,})[^`\r\n]*\r?\n/.exec(text.trimStart());
  if (!start) return null;
  const lines = text.trimStart().slice(start[0].length).split("\n");
  while (lines.length && !lines.at(-1).trim()) lines.pop();
  if (lines.pop()?.trimEnd() !== start[1] || lines.some((line) => line.trimEnd() === start[1])) return null;
  return lines.length ? lines.join("\n") + "\n" : "";
}

function artifactPrompt(t) {
  const fence = /^(?:`{3,}|~{3,})[^`\r\n]*\r?$/m.exec(t);
  const head = fence ? t.slice(0, fence.index) : t;
  if (!wantsChange(head) || !CREATE_WORDS.test(head) || EDIT_WORDS.test(head) || CODE_FILE.test(head)) return null;
  if (/\b(?:files|both)\b/i.test(head)) return null;
  const references = [...head.matchAll(FILE_REFERENCE)].map((m) => m.slice(1).find(Boolean));
  const files = [...new Set(references.filter((name) => /\.[a-z0-9]+$/i.test(name)).map((name) => name.replace(/\\/g, "/")))];
  if (files.length > 1) return null;
  const unquoted = head.replace(/"[^"\n]*"|'[^'\n]*'|`[^`\n]*`/g, "");
  return { head, fence, files, spaced: SPACED_PATH.test(unquoted) };
}

function artifactRequest(text) {
  const t = String(text || "");
  const prompt = artifactPrompt(t);
  if (!prompt || prompt.spaced) return null;
  const { head, fence, files } = prompt;
  const path = files[0] || (/\b(?:create|write|make|generate)\s+(?:(?:a|one|new)\s+)*readme\b/i.test(head) ? "README.md" : "");
  if (!ARTIFACT_EXTENSION.test(path)) return null;
  return { path, content: fence ? literalArtifact(t.slice(fence.index)) : null };
}

function missingArtifactPath(text) {
  const prompt = artifactPrompt(String(text || ""));
  if (!prompt) return false;
  if (prompt.spaced) return true;
  if (prompt.files.length) return false;
  return /\b(?:create|write|make|generate|save)\s+(?:(?:a|one|new|an?|the|markdown|text|html|json|csv)\s+)*file\b/i.test(prompt.head)
    || /\b(?:create|write|make|generate|save)\s+(?:a|an|one|new)\b[^\n.?!]*\b(?:html|markdown|csv|svg)\b/i.test(prompt.head);
}
Object.assign(module.exports, { artifactRequest, literalArtifact, missingArtifactPath, ARTIFACT_EXTENSION });

// A request that only touches documentation (Markdown, text, README, docs/) needs no project test run.
function docsOnly(text) {
  const t = String(text || "");
  const docs = /(\.(md|markdown|txt|rst)\b|\breadme\b|\bdocs?\/|\bdocumentation\b|\bchangelog\b)/i.test(t);
  const code = /\.(py|js|ts|tsx|jsx|java|cs|go|rs|rb|php|c|cpp|h|json|toml|ya?ml|sql|html|css)\b/i.test(t);
  return docs && !code;
}
Object.assign(module.exports, { docsOnly });
