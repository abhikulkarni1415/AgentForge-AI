# CLI, Extension and MCP Integration Plan (Phase 7)

Rule: the core implements capabilities once (operation layer); CLI, MCP, VS Code extension and future Studio only present them. No full UI rebuild in M5.

## 1. Current surfaces (at `42eb215`)
- **CLI**: 44 top-level commands across `cli.py`, `cli_m2.py`, `cli_m3.py`, `cli_m4.py` (list in inventory row 52).
- **MCP server**: 10 tools (`agentforge`, `_run`, `_resume`, `_status`, `_log`, `_repos`, `_plan`, `_handoff_search`, `_graph_query`, `_impact`); owner-only apply not exposed.
- **VS Code extension 0.5.1**: chat panel (Auto / Ask / Plan / Task modes, provider picker, ＠ attach, Stop, sessions, Tokens), Providers view, 19 commands including "Nexora Commands" menu, Apply to my folder; all calls go through `python -m agentforge` (`lib.js`, `controller.js`).

## 2. Capability exposure matrix (proposed)
| Capability | CLI | MCP | VS Code ext (M5, small) | Studio (M6) |
|---|---|---|---|---|
| Chat and agent modes | exists | `agentforge` (read-only) | exists | full |
| Model / effort selection | `providers speed` → add `--model/--effort` on chat/ask/run | arg on run | add model + effort dropdowns (data from registry JSON) | yes |
| File attachments | `--attach` path list (text) | path args | exists (text); images after A15 | yes |
| Artifact create / preview / open | `artifact create/validate/preview/history` | `agentforge_artifact` (create/validate) | preview card + "Open file" after apply | gallery |
| Diff review | `status --diff`, `apply --files` (partial apply) | `_status` | webview diff list with per-file accept (calls `apply --files`) | per-hunk |
| Tool activity | `log --tools` | `_log` | collapsible tool rows in log | timeline |
| Session history | exists (panel); add `sessions list/export` | — | export button | search |
| Task progress | `status` | `_status` | progress bar from ledger steps | yes |
| Approval prompts | `--yes` | returns `approval_required` | modal (exists for owner actions) | inbox |
| Cancel | `cancel <task>` (new) | `agentforge_cancel` (new) | Stop (exists, extend to tasks) | yes |
| Context visualization | `context show <task>` | — | chat_guard window % in footer | chart |
| Token usage | `usage`, `bench` | — | Tokens (exists) | dashboard |
| Knowledge Graph inspection | `graph`, `impact` | `_graph_query`, `_impact` | menu (exists) | graph view |
| Workflow execution | `workflow run` (after executor) | `agentforge_workflow` (read-only list + run with approval) | menu | designer |
| Connector / skill / agent management | `connectors`, `skills`, `agents` | — | menu (exists) | management pages |
| Capability registry | `providers capabilities --json` | `agentforge_capabilities` (read-only) | Providers view badges | yes |

## 3. Interface contract
All surfaces call the operation layer with the JSON request of `UNIFIED_CAPABILITY_ARCHITECTURE.md §4` (`agentforge op --json -` for the extension), and read NDJSON progress events (`op.*`, `tool.call`, `artifact.created`). This removes per-command parsing in `controller.js`.

## 4. M5 extension scope (small, owner can approve separately)
1. Model and effort dropdowns. 2. Artifact preview card and open. 3. Per-file accept in Apply. 4. Task Stop/cancel. 5. Context % indicator from chat_guard. Estimated 300-500 JS lines + node tests (current extension is 1,711 lines).
