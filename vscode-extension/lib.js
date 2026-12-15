"use strict";
// Pure helpers for the AgentForge extension. No VS Code API here, so they can be tested with `node --test`.
const fs = require("fs");
const path = require("path");

const DONE = new Set(["awaiting_approval", "completed"]);
const RESUMABLE = new Set(["paused", "running", "needs_review", "queued"]);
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

function contextValue(task) {
  if (RESUMABLE.has(task.status) && !task.id.includes("--")) return "resumable";
  return task.worktree ? "worktree" : "task";
}

function anyRunning(tasks) {
  return tasks.some((t) => t.status === "running");
}

module.exports = {
  DONE,
  ICONS,
  RESUMABLE,
  anyRunning,
  buildTree,
  childGitRepos,
  cliArgs,
  contextValue,
  describe,
  fmtTokens,
  isMultiRepoTask,
  projectState,
  pythonCommand,
};
