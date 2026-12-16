# Nexora Capability Gap Analysis (Phases 2-3 summary)

Inputs: `NEXORA_EXISTING_CAPABILITY_INVENTORY.md` (87 Nexora capabilities with evidence), `AI_TOOLS_FEATURE_RESEARCH.md` (10 tools, official sources), `FEATURE_PARITY_MATRIX.csv` (103 rows, categories A-J of the owner's taxonomy). This file does not repeat the matrix; it explains what the gaps mean and how each should be closed.

## 1. Headline
| Nexora status in matrix (103 rows) | Count |
|---|---|
| VERIFIED | 35 |
| PARTIAL | 33 |
| MISSING | 31 |
| IMPLEMENTED BUT UNVERIFIED | 4 |

Priorities assigned to gaps: **P0 9**, P1 33, P2 19, P3 9 (33 rows are existing capabilities with no gap).

Nexora is strong where single-vendor tools are weak: cross-vendor independent review, honest token accounting across providers, data-sharing policy before routing, knowledge graph with evidence, controlled self-improvement with owner approval, and multi-repo changes. It is weak where every leading tool is now strong: checkpoints/rewind, MCP client, hooks, per-change diff review, OS sandboxing, permission rules, web search, and document artifacts.

## 2. P0 gaps (functional or security blockers)
| ID | Gap | Why P0 | Closing approach |
|---|---|---|---|
| A12, A13 | Compaction control and recovery are unmerged / unverified | Compaction thrash was the owner's critical complaint | Merge PR 6 after owner review; Windows run; one approved live check |
| H01 | Fast artifact path (TXT/MD/JSON/CSV/HTML) unmerged | Owner's slow-file complaint | Same as above |
| H02 | No CSV formula-injection guard | Opening a generated CSV in Excel can run formulas | Native: prefix risky cells with `'` (configurable), tests |
| D07 | `run` uses M1 router; M2/M4 routing only in `ask` | Two different decisions for the same task; adaptive learning never reaches `run` | Native: one `route()` entry used by run, ask, chat, artifact |
| F08 | No capability IDs or discovery shared by router | Prerequisite for capability-based routing (owner rule: never route to a provider lacking a capability) | Native: Provider Capability Registry (see `PROVIDER_CAPABILITY_REGISTRY.md`) |
| I01 | No OS sandbox; worktree is not a security boundary | Every peer tool documents an OS sandbox; Claude says its Bash sandbox "isn't a security boundary" | Provider-native via adapter (Codex Windows MXC sandbox; Claude sandbox on WSL2); Nexora policy requires sandboxed mode where available and records it; optional container adapter later |
| I02 | Only a read-only flag reaches providers | Nexora's own policy can't restrict provider tools (web, shell) | Provider-native via adapter: map policy to `--disallowedTools`/`--allowedTools`, Codex approval policy and sandbox; refuse when unmappable |
| I07 | Prompt-injection defense is partial | Connector, web and tool output will grow with MCP client and web search | Native: untrusted-content envelope, no instruction following from tool output, tests per channel |

Also P0 for hygiene: flaky test `test_m3_security.py::test_concurrent_worktrees_update_without_mixing` (1 of 7 runs failed here).

## 3. Gap classes (owner's classification 1-7)
| Class | Examples (matrix IDs) | Rule |
|---|---|---|
| 1 Native Nexora | A07 cancel, A11 checkpoints, B10 per-change accept, B11 unapply, D02/D03 executor, D07 routing, D08 auto capture, F01 MCP client, F05 hooks, H02-H09, H13-H14 artifacts, I07 | Stdlib core; optional libs behind adapters |
| 2 Provider-native via adapter | A03 resume, A05 fork, A08/A09 model and effort, A15 images, C05 security review, G01 web search, I01 sandbox, I02 permissions, I09 turn/budget caps, J02 persistent workers | Expose only if the provider documents it; record capability; never emulate silently |
| 3 Optional connector | B12 LSP, E04 tree-sitter, E05 embeddings, G02 URL fetch, G03 browser, H10-H12 media | Off by default; owner enables; own approval and data-sharing rules |
| 4 Optional domain plugin | research brief (exists), future data-analysis plugin for Scenario 4 | Plugin SDK from M3 |
| 5 IDE-specific | A16, B01, B02, B05, B09, F06, J07 | Extension or Studio only; core exposes data |
| 6 Unsupported/unavailable | Antigravity unattended (terms), Claude/Codex "artifacts" pages (account-bound), cloud agents (vendor clouds) | Document, do not build |
| 7 Unnecessary duplication | B06 inline completions, B07 inline chat, F03 second skill loader | Use the IDE's own tools; consolidate duplicates |

## 4. Capabilities deliberately not pursued
- Inline completions and next-edit suggestions: Copilot, Grok Build and Devin Desktop own the editor keystroke loop; Nexora adds no value there.
- Vendor cloud agents (Claude cloud sessions, Codex cloud, Copilot cloud agent, Antigravity remote agents): they move code to the vendor's cloud and bypass Nexora isolation. Nexora may list them as provider capabilities but must not route to them without owner opt-in per project.
- Rebuilding provider subagents, skills, plugins and hooks inside each provider: use the provider's own when running a single provider; Nexora's own versions exist for cross-provider work.

## 5. Duplications inside Nexora to consolidate (from `NEXORA_CORE_STATUS.md §10`, still present at `42eb215`)
Two routers, two skill loaders, three handoff forms, three planners, four CLI files, three eval harnesses, three change-intent regexes. The router and skill loader merges are in the M5 Core batch; the others are P2.

## 6. Unverified claims to resolve before calling M1-M4 complete
1. Windows run of M3, M4 and PR 6.
2. One live `ask` and one live `run` with `[m2] [m3] [m4]` on (needs an approved budget).
3. Cross-vendor (Codex) review of M3/M4 diffs (needs an approved live call).
4. Antigravity SDK/CLI terms reading by the owner.
