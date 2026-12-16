# M6 Nexora Studio Requirements

Studio is a presentation layer over the M5 operation layer. It implements no capability itself. Requirements only; technology choice (desktop vs local web UI vs VS Code webview growth) is an owner decision for M6.

## 1. Principles
- Calls the same JSON operation API as CLI/MCP/extension; reads NDJSON events.
- Local-first; binds only to localhost; no telemetry; no remote upload.
- Every external or irreversible action shows an approval prompt with what, where, and cost.

## 2. Functional requirements
| ID | Requirement | Depends on (M5) |
|---|---|---|
| ST-1 | Chat with Auto/Ask/Plan/Task modes, provider, model and effort pickers | B1, B6 |
| ST-2 | Session list with search, rename, archive, export (MD/JSON), branch from a message | A04-A06, B6 |
| ST-3 | Task board: running, awaiting approval, completed; progress from ledger steps; cancel | B2 |
| ST-4 | Diff review per file and per hunk; accept/reject; apply; unapply | B8 |
| ST-5 | Approvals inbox (owner actions, external actions, paid calls, MCP first use) | B2, B7 |
| ST-6 | Artifact gallery: preview, validation status, versions, open, export, delete | B3, B4 |
| ST-7 | Context and token view: window %, compactions, T1-T3 usage, cache, reasoning tokens, budget left | PR 6, B1 |
| ST-8 | Knowledge Graph explorer: search nodes, impact view, evidence links | M3 graph |
| ST-9 | Workflow designer and runner with step status and checkpoints | B5 |
| ST-10 | Connector, skill, agent, plugin and MCP server management with health | B7 |
| ST-11 | Provider capability registry view with evidence links and versions | B1 |
| ST-12 | Policy editor (Deny/Ask/Allow) with audit history | B2 |
| ST-13 | Learning dashboard: experiences, recommendations, policies, experiments | M4 |
| ST-14 | Usage dashboard per provider/project/day | J07 |

## 3. Non-functional
Windows first; open in under 2 s; no blocking calls on the UI thread; accessible keyboard navigation; all text English; data from the project's own ledger only (project isolation).

## 4. Out of scope for M6
Inline completions, a code editor, vendor cloud agents, multi-user collaboration.
