# Universal Tool Execution Specification (Phase 6)

Design only. Scope: tools that **Nexora itself** runs (gates, connectors, artifact renderers, git, future MCP client and browser connector). Tools that a provider CLI runs inside its own session are governed by provider-native permissions, which Nexora configures through the Provider Capability Registry (`tools.permission_rules`, `exec.command.sandboxed`).

## 1. What exists today (reuse)
| Area | Existing code | Gaps |
|---|---|---|
| Commands | `gates.py:run_command(name, command, cwd, timeout_s=900, env)`: `subprocess.run(..., shell=True)`, timeout, output capture; `gates.missing_tool` | `shell=True`; no output cap at source; no cancel; no structured error class |
| Git | `workspace.py:git()`, `Workspace` (worktrees, diff with `max_chars`), `GitConnector` (log/status/show with argument validation) | fine; centralize through the tool layer |
| Filesystem | `context.bounded_read`, `artifact.check_path`, `gates.scope_gate` | no common path guard API |
| Connectors | `connectors.py:Connector.call(capability, params)`, `ConnectorHub` (registration, approval, `redact_secrets`), RSS allow-list | becomes one tool family |
| MCP | server only (`mcp_server.py`) | no client |
| Audit | `ledger.py` steps and facts | no per-tool-call record |
| Retry | `runner.py` retries provider runs; `workflow.py` bounded step retries | not shared |

## 2. Tool contract
```json
// ToolCall
{"tool": "fs.write|fs.read|cmd.run|git.diff|browser.fetch|doc.render|db.query|mcp.call|connector.call|service.call",
 "call_id": "tc_<ulid>", "task_id": "...", "project_id": "...", "actor": "nexora|provider:<name>|owner",
 "args": {...schema per tool...},
 "limits": {"timeout_s": 120, "max_output_bytes": 200000, "max_files": 50, "network": "none|allowlist|any"},
 "approval": {"mode": "auto|ask|deny", "token": "<owner approval id when required>"},
 "retry": {"max": 0, "backoff_s": 2, "on": ["transient"]}}
// ToolResult
{"call_id": "...", "status": "ok|denied|approval_required|timeout|cancelled|failed",
 "output": {...}, "truncated": false, "output_ref": "ledger blob id when truncated",
 "error": {"class": "permission|not_found|invalid_args|timeout|cancelled|transient|tool_missing|policy|internal", "detail": "..."},
 "resources": {"wall_ms": 0, "cpu_ms": null, "max_rss_kb": null, "bytes_out": 0, "net_bytes": null},
 "audit_id": "..."}
```

## 3. Execution pipeline (every call)
1. **Schema check** of args (stdlib validator).
2. **Policy**: project policy (`sensitivity.project_policy`), governance controls, tool family allow/deny (Deny > Ask > Allow, same precedence as Antigravity and Copilot docs), data-sharing for anything leaving the machine.
3. **Path guard**: resolve real path; must be inside the task worktree or an approved root; refuse `.git/` writes, symlinks escaping the root, device files.
4. **Approval**: `ask` → status `approval_required` with a one-line description; owner approves in CLI (`--yes`), panel modal, or Studio. External actions (push, upload, send, paid call) are always `ask`.
5. **Execute** in a child process with: argument list (no shell by default; `shell=True` only for owner-written gate commands, flagged), `cwd` = worktree, minimal env (allow-listed variables; never pass provider tokens to tools), timeout, output streamed into a bounded buffer.
6. **Cancel**: cancellation token per task; kill the process group (POSIX `killpg`, Windows `CREATE_NEW_PROCESS_GROUP` + `taskkill /T`). Same token used by CLI `agentforge cancel <task>`, MCP `agentforge_cancel`, panel Stop.
7. **Output limits**: truncate with marker, store full output as a ledger blob only if under a hard cap; tool output is always marked untrusted when given to a model.
8. **Retry**: only for `transient` class and idempotent tools; never for writes or external actions.
9. **Account**: wall time always; CPU and RSS via `resource.getrusage(RUSAGE_CHILDREN)` on POSIX; on Windows best effort (unknown stays null, never invented).
10. **Audit**: ledger `tool.call` fact with tool, args hash, decision, status, durations, bytes, approval id.

## 4. Tool families
| Family | Initial tools | Notes |
|---|---|---|
| fs | read (bounded), list, write (create-only unless versioned), move within root | uses path guard |
| cmd | run (arg list), run_gate (owner-written string, legacy) | `missing_tool` check before run |
| git | status, diff, log, show, worktree add/remove, commit on task branch | never push (owner only, outside Nexora) |
| browser | fetch (HTTP GET, allow-list, size cap, no JS); optional Playwright adapter later | redirects re-checked; content untrusted |
| doc | render (Artifact Engine adapters) | child process, timeout |
| db | query (read-only, SQLite first) | future plugin |
| mcp | call (stdio client: spawn configured server, `tools/list`, `tools/call`) | server command allow-listed per project; results untrusted |
| connector | call (existing hub) | existing approval model |
| service | external HTTP APIs (e.g. ElevenLabs) | always `ask`, budgeted, data-sharing check |

## 5. Isolation levels (git worktree is not a sandbox)
| Level | Mechanism | Where |
|---|---|---|
| L0 | Worktree + path guard + env scrubbing | all platforms (minimum) |
| L1 | Provider OS sandbox (Codex Seatbelt / bwrap+seccomp / Windows MXC; Claude sandbox on macOS/Linux/WSL2) | provider runs |
| L2 | Nexora runs own tools inside an OS sandbox: Linux `bwrap` if present; Windows Job Objects for resource limits (CPU, memory, process count) via `ctypes` (stdlib) without filesystem isolation | optional, M7 |
| L3 | Container/VM (Docker/Podman, WSL2 distro, Windows Sandbox) | optional adapter, owner opt-in |
Policy field `sandbox = "none|provider|required"` per project; `required` refuses providers/tools that can't meet L1+.

## 6. Error classification
Shared with the operation layer; mapped to `failure.py` classes for learning. `tool_missing` triggers the existing "pause on missing tool" behaviour (`e261173`), never auto-install.

## 7. Tests to write
Path traversal and symlink escape per tool; timeout and cancel kill the whole process tree (Windows and Linux); output truncation; retry never repeats writes; approval required for external actions; audit row for every call including denied ones.
