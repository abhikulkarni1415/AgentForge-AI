# Security and Permission Gap Report

Based on code at `42eb215` and official docs (see `AI_TOOLS_FEATURE_RESEARCH.md`). No security finding from the M2-M4 reviews is open; the items below are new gaps found by this audit or design gaps that grow with M5 scope.

## 1. Controls that exist and work (keep)
Worktree isolation per task, scope gate, secret scan of diffs (`gates.secret_scan`), sensitivity classification and redaction, data-sharing policy before routing (third-party reviewer only with project opt-in, `8d899b5`), independent cross-vendor review, owner-only `apply` (not on MCP), no push or merge by Nexora, `--yes` for owner actions, untrusted sources can't shape learning (`governance.trusted_input`), skill front-matter injection blocked, RSS allow-list with redirect checks, artifact path checks (PR 6), audit in ledger.

## 2. Gaps
| # | Gap | Evidence | Severity | Fix (milestone) |
|---|---|---|---|---|
| S1 | No OS sandbox of Nexora's own; provider sandboxes not required or recorded | inventory row 61; Claude docs: Bash sandbox "isn't a security boundary"; Codex has Windows MXC sandbox | High | Policy `sandbox = provider/required`, registry records mechanism, refuse when unmet (M5 Core) |
| S2 | Provider tool permissions limited to read-only flag; provider web/browser tools ungoverned | `adapters/claude.py:45`, `codex.py:43` | High | Map Nexora policy to `--disallowedTools`/`--allowedTools` and Codex approval policy; deny web unless allowed (M5 Core) |
| S3 | CSV formula injection | `artifact.validate` (PR 6) | High for CSV/XLSX | Guard + tests (M5 Core, before merge use on shared files) |
| S4 | HTML artifacts accept active content | `artifact.validate` only checks `<` | Medium | Refuse/strip scripts, handlers, `javascript:` (M5 Core) |
| S5 | `gates.run_command` uses `shell=True` | `gates.py:40` | Medium (commands are owner/task-file written; Auto mode may propose a test command) | Arg-list execution for Nexora-proposed commands; shell only for owner-written gate strings, flagged in audit (M5 Core) |
| S6 | No cancel for tasks from CLI/MCP; child process trees may survive | inventory row 18 | Medium | Cancellation token + process-group kill (M5 Core) |
| S7 | Prompt injection via tool/connector/web output not handled generically | row 65 | High once MCP client and web search exist | Untrusted-content envelope; tool output never treated as instructions; tests per channel (before F01/G01) |
| S8 | No resource limits beyond timeouts | row 71 | Medium | Provider caps (`--max-turns`, `--max-budget-usd`), Windows Job Objects later (M5/M7) |
| S9 | MCP client (planned) can run arbitrary server commands | design | High | Per-project allow-list of server commands, approval on first use, env scrubbing |
| S10 | Vendor cloud features move code off-machine (`--cloud`, `--teleport`, remote agents) | registry §4 | Medium | Registry marks `blocked` by default per project |
| S11 | Flaky concurrency test in security suite | `test_m3_security.py::test_concurrent_worktrees_update_without_mixing` 1/7 fail | Low (test), unknown (code) | Investigate before M5 gate; never skip or quarantine |
| S12 | Antigravity unattended use | terms unclear | Compliance | Stay BLOCKED until owner decision |
| S13 | Artifact uploads to media services (ElevenLabs) send content to a third party | design | Medium | data-sharing check + per-call approval + budget |

## 3. Permission model (target)
Deny > Ask > Allow rules on `action(target)` (same precedence documented by Antigravity and Copilot CLI): actions `fs.read`, `fs.write`, `cmd.run`, `net.fetch`, `mcp.call`, `connector.call`, `service.call`, `git.commit`, `provider.run`. Presets: **Review** (default: sandbox where available, ask outside), **Auto** (owner's current VS Code Auto mode: changes run as Task and auto-apply when verified, still no push), **Locked** (read-only). Rules stored per project in `.agentforge/policy.toml`, versioned, changes audited.

## 4. Must hold in every milestone
No push, merge, deploy, paid call or install by Nexora without owner approval; independent review stays on for edits; project isolation; "do not claim a file exists unless validated".
