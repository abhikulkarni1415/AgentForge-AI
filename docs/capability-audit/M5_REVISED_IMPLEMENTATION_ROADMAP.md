# M5 Revised Implementation Roadmap (Phase 10)

Each batch can be approved on its own. Nothing starts until the owner approves that batch. Estimates are **estimates**, derived from comparable existing code (listed), not verified facts.

Estimation basis (verified sizes at `42eb215`): `artifact.py` 310 lines + 16 tests (built in one session with `chat_guard.py` 156 lines); `routing_policy.py` 308; `workflow.py` 446; `connectors.py` 489; `mcp_server.py` 395; M4 modules 87-387 lines each; extension 1,711 JS lines. One "session" ≈ one focused Claude Code thread of 1-3 hours.

## Batch 0: Stabilize (prerequisite, M5 Core Refinement) — P0
| Item | Matrix IDs | Work | Estimate |
|---|---|---|---|
| Owner review + merge PR 6, Windows run | A12, A13, H01 | owner action + Windows test run | owner time |
| Fix flaky concurrency test | S11 | investigate `test_concurrent_worktrees_update_without_mixing` | 0.5 session |
| CSV formula guard + HTML active-content check | H02, S3, S4 | extend `artifact.validate` (~60 lines + 8 tests) | 0.5 session |
| Pending verification: Windows M3/M4, Codex review of M3/M4 | — | needs approved live calls (Codex 2) | owner budget |

## Batch 1: One router and capability registry (M5 Core Refinement) — P0
Depends on Batch 0. IDs D07, F08, D08.
- `capabilities.py` (~250 lines) from `ProviderContract`; `providers capabilities --json`.
- `run` routed through `routing_policy.route()` in shadow, then switch; `router.py` becomes wrapper.
- Automatic experience capture after `run`/`ask` (calls existing `experience.sync`, ~40 lines).
- Estimate: 2 sessions; ~25 tests.

## Batch 2: Permissions and isolation (M5 Core Refinement) — P0
Depends on Batch 1. IDs I01, I02, I03, I07, I09, A07; S1, S2, S5, S6, S7, S8.
- Project `policy.toml` (Deny > Ask > Allow), mapping to Claude `--allowedTools/--disallowedTools`, Codex sandbox + approval policy; refusal when unmappable.
- Tool layer v1 (`tools.py`, ~350 lines): fs/cmd/git families, path guard, arg-list exec, output caps, cancellation token, process-group kill, audit rows.
- `agentforge cancel`, MCP `agentforge_cancel`; untrusted-content envelope.
- Provider caps `--max-turns`, `--max-budget-usd` where documented.
- Estimate: 3 sessions; ~40 tests incl. Windows process-tree kill.

## Batch 3: Artifact Engine core (M5 Capability Completion) — P1
Depends on Batch 2 (tool layer). IDs H03, H04, H09, H13, H14.
- Registry table, versions, content-plan schemas, XML/YAML/SVG/ZIP/Mermaid source, preview text, `artifact plan/create/validate/history/export/delete`, MCP `agentforge_artifact`.
- Estimate: 2-3 sessions (~600 lines, 40 tests). Stdlib only.

## Batch 4: Office formats (M5 Capability Completion) — P1, needs owner approval of optional extras
IDs H05-H08. Adapters for ReportLab, python-docx, openpyxl, python-pptx as `[office]` extra; macro and formula rules.
- Estimate: 2 sessions (~500 lines, 30 tests). Owner installs the extra on Windows.

## Batch 5: Executors and agents (M5 Core Refinement) — P1
Depends on Batch 1-2. IDs D02, D03, C09.
- Bind `workflow.py`/`collab.py` agent steps to `runner` through the operation layer; `workflow run` executes agent steps with approval gates.
- Estimate: 2 sessions; live proof in Scenario 1 and 7.

## Batch 6: Provider-native features via adapters (M5 Capability Completion) — P1/P2
IDs A03, A05, A08, A09, A15, C05, G01. Model/effort flags everywhere, session fork, image input (Codex `--image`), web search (Codex `--search`, Claude web tools) behind policy, security-review prompt profile.
- Each flag confirmed by `--help` probe first. Estimate: 1-2 sessions.

## Batch 7: MCP client and hooks (M5 Capability Completion) — P1/P2
IDs F01, F05. Stdlib stdio MCP client with allow-listed servers; lifecycle hooks (pre/post tool, post task) running through the tool layer.
- Estimate: 2 sessions. Requires Batch 2 (S7, S9).

## Batch 8: Checkpoints, unapply and small extension upgrades (M5) — P1
IDs A11, B10, B11, B13, A10, CLI_EXTENSION_INTEGRATION_PLAN §4. Git-based task checkpoints, `apply --files`, `unapply`, panel model/effort pickers, artifact preview card, per-file accept, Stop for tasks, context % indicator.
- Estimate: 2 sessions (~400 Python + ~400 JS lines).

## Batch 9: End-to-end validation (M5 exit gate)
`END_TO_END_VALIDATION_PLAN.md` offline arms in CI, then live arms within the approved budget on Windows.

## Later milestones
| Milestone | Content |
|---|---|
| **M6 Nexora Studio** | `M6_STUDIO_REQUIREMENTS.md`: session search/export/branching UI, per-hunk diff, graph view, workflow designer, dashboards, artifact gallery, approvals inbox |
| **M7 Production Readiness** | OS sandbox L2/L3 adapters, Windows Job Object limits, persistent workers (evaluate `claude --bg`/daemon), LSP/tree-sitter, network policy enforcement, CPU/RAM metrics, consolidation of duplicated modules (planners, handoffs, CLIs, eval harnesses), rebranding decision |
| **Future domain plugins / connectors** | embeddings + semantic search (after provider approval), browser automation (Playwright), media (ElevenLabs, FFmpeg; Remotion only after licence decision), data-analysis plugin (pandas), Gemini CLI and Copilot CLI adapters, Antigravity SDK adapter after terms |

## Dependency graph
```
B0 ─► B1 ─► B2 ─┬─► B3 ─► B4
                 ├─► B5
                 ├─► B6
                 ├─► B7
                 └─► B8
B3..B8 ─► B9 (E2E gate) ─► M6 / M7
```
Total M5 estimate: about 17-20 sessions plus owner test time (estimate).
