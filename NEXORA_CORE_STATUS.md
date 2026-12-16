# Nexora Core Engine status: M1-M4 completion and M5 transition (2026-12-16)

Prepared from the repository (`abhikulkarni1415/agentforge-ai`, fetched 2026-12-16 14:10 UTC) and the existing
acceptance, evaluation and review records. No live provider call, benchmark or new audit was run for this report.
No code changed. This file is not committed (owner approval needed).

Status vocabulary:
- **VERIFIED**: deterministic tests pass on a recorded platform and, where the capability depends on a provider,
  it was exercised live.
- **IMPLEMENTED BUT UNVERIFIED**: code and tests exist, but live or platform verification is missing.
- **PARTIAL**: part of the requirement is implemented.
- **MISSING**: not implemented.
- **BLOCKED**: can't progress without an owner decision or an external condition.

## 1. Branches and commits
| Milestone | Branch | Head (remote) | Stable status | Tests at head |
|---|---|---|---|---|
| Kernel v0.1 to 0.4 (pre-M1) | `kernel-v0.1` (PR 1), `kernel-mcp` (PR 3), `kernel-vscode-extension` (PR 4) | `37a3cbf`, `1d1bd1a`, `4f43cc7` | Superseded by M1, which is built on `4f43cc7` | — |
| M1 stable core | `feature/nexora-m1-stable-core` | `c5e2089` | Approved (`192f92c` plus the handoff note) | 190 py (Windows 11 gate) |
| M2 intelligent core | `feature/nexora-m2-intelligent-core` (PR 5 into M1, open) | `8032a1f` | Accepted on function and security by the owner; formal stable sign-off and merge pending | 283 Linux; Windows 281 + 1 skip at code-equivalent `e6152c5` |
| M3 knowledge core | `feature/nexora-m3-knowledge-core` (no PR) | `57ed97f` | Candidate treated as approved by the owner; formal sign-off pending | 324 Linux (3.11, 3.13); Windows pending |
| M4 adaptive core | `feature/nexora-m4-adaptive-core` (no PR) | `02bb875` | **Recommended stable M4 commit** (see §14) | 421 Linux (3.11, 3.13); Windows pending |

Ancestry was checked with `git merge-base --is-ancestor`: `c5e2089` is in M2, `8032a1f` is in M3, and `57ed97f`
is in M4. So M4 `02bb875` contains all of M1 to M4. `main` (`02ee2b4`) holds only the initial commit. Nothing is
merged.

## 2. Requirement coverage by milestone
### M1: stable core (spec in project files `kernel/nexora-m1-prompt.md`)
| Capability | Status | Evidence |
|---|---|---|
| Worktree isolation, quality gates, independent reviewer, human merge | VERIFIED | M1_ACCEPTANCE #7, #10; live Claude and Codex runs (P2, P9) |
| Honest accounting (T1-T3, B1, B2), ledger v3 | VERIFIED (T1 by tests only) | M1_ACCEPTANCE #3 |
| Timing metrics, overhead 0-40 ms | VERIFIED | BENCHMARK.md |
| Provider capability contract | VERIFIED (unverified items labelled) | PROVIDERS.md |
| Retry and resume | VERIFIED (Codex live; Claude by tests) | M1_ACCEPTANCE #6 |
| Live verification of all providers | PARTIAL | Claude and Codex live; agy BLOCKED (unattended use not approved under its terms); FreeLLMAPI never live |
| Rebranding (AgentForge to Nexora) | BLOCKED by owner decision | Plan only (REBRANDING.md) |
| Independent review of M1 | PARTIAL | Original M1 gate item #11 was open; M2's Codex review covered the M2 diff only |
| CLI, multi-repo workspace, MCP server, VS Code extension 0.4.0 | VERIFIED (tests; extension 17 pass / 2 skip) | M1 regression report |

### M2: intelligent core
| Capability | Status | Evidence |
|---|---|---|
| Model registry and lifecycle | VERIFIED offline; discovery not live | test_registry |
| Routing (modes, data sharing first, paid gate, bounded escalation) | VERIFIED (Claude live in eval arms) | M2_ACCEPTANCE |
| Budgets, ledger v4 facts | VERIFIED | test_benchmark_budget |
| Index, retrieval, memory, analysis cache, structured handoff, skills | VERIFIED (tests; retrieval Windows offline eval) | M2_ACCEPTANCE |
| Context lifecycle and anti-thrashing (10A) | IMPLEMENTED BUT UNVERIFIED live (no native compaction signal observed) | M2_ACCEPTANCE |
| `ask` pipeline | IMPLEMENTED BUT UNVERIFIED after the review fixes (live before them) | M2_ACCEPTANCE blockers |
| 15% token-saving target | BLOCKED (deferred by the owner to M5); live CLI arms showed no saving | m2/EVALUATION.md |
| Independent review | PARTIAL: Codex 15 findings fixed; the review of the fixes was cancelled by the owner | M2_ACCEPTANCE, m3/ARCHITECTURE |

### M3: knowledge core
| Capability | Status | Evidence |
|---|---|---|
| Versioned graph, incremental updates, GraphRAG, impact, cross-repo | VERIFIED offline (m3-eval 8/8 on fixtures; sanity run on this repository) | m3/EVALUATION.md |
| Non-Python symbol precision | PARTIAL (name-based; JS/TS/Go/Java `partial`) | m3/EVALUATION.md |
| Agent registry, bounded collaboration, skills, workflows | VERIFIED as engines (tests) | M3_ACCEPTANCE |
| Workflow and collaboration execution with real providers | PARTIAL: no production executor is bound. `agentforge workflow run` refuses workflows with agent steps ("run it from the SDK with an executor bound to `agentforge run`") | cli_m3.py `cmd_workflow` |
| Connector SDK and reference connectors, plugins, knowledge lifecycle | VERIFIED (tests) | M3_ACCEPTANCE |
| Graph evidence in live `ask` | IMPLEMENTED BUT UNVERIFIED (no live call) | M3_ACCEPTANCE |
| Independent review | PARTIAL: Claude reviewer, 13 findings fixed; Codex review open | M3_ACCEPTANCE |
| Windows | IMPLEMENTED BUT UNVERIFIED (deferred by the owner) | thread decision 13:33 |

### M4: adaptive core
| Capability | Status | Evidence |
|---|---|---|
| Experience records, outcomes, failure intelligence | VERIFIED offline (tests, m4-eval) | docs/m4/EVALUATION.md |
| Adaptive routing, retrieval, workflow and skill recommendations | VERIFIED offline on synthetic data | m4-eval 13/13 |
| Policy registry, experiments, evolution lifecycle, capability lifecycle, scheduler, controls | VERIFIED offline (tests incl. adversarial) | tests/test_m4_* |
| Adaptive routing in live `ask` | IMPLEMENTED BUT UNVERIFIED live | — |
| Automatic experience capture after `run`/`ask` | MISSING (manual `learn sync` or the opt-in scheduler) | M5 backlog #24 |
| Real-world learning benefit | IMPLEMENTED BUT UNVERIFIED (no real experience yet) | m4/EVALUATION.md limits |
| Independent review | PARTIAL: Claude reviewer, 12 findings fixed; Codex review open | m4/EVALUATION.md |
| Windows | IMPLEMENTED BUT UNVERIFIED (deferred by the owner) | — |

## 3. Modules and integration status (64 modules, about 16,900 lines, stdlib only)
| Layer | Modules | Integrated into | Status |
|---|---|---|---|
| M1 kernel | runner, router, workspace, ledger, usage, gates, spec, handoff, reviewdiff, multirepo, planner, console, cli, mcp_server, config, adapters/(claude, codex, agy, openai_compat, fake, contract) | `agentforge run/chat/workspace/mcp`, extension | VERIFIED |
| M2 | registry, routing_policy, budget, benchmark, index, context, lifecycle, memory, cache, structured_handoff, skills, sensitivity, pipeline, evaluation, cli_m2 | `ask`; `run` gets M2 context only when `[m2] enabled` | VERIFIED offline; `ask` live before fixes |
| M3 | graph, graph_extract, graphrag, impact, crossrepo, agents, collab, skill_engine, workflow, connectors, plugins, knowledge, m3, m3_eval, cli_m3 | `ask` graph stage when `[m3] enabled`; `plan`; MCP graph_query and impact | VERIFIED offline; execution PARTIAL (see above) |
| M4 | experience, outcome, failure, learnstats, adaptive_routing, adaptive_retrieval, workflow_learning, skill_learning, policy_registry, evolution, experiments, capability_lifecycle, scheduler, governance, m4, m4_eval, cli_m4 | `ask` routing hook (active policy only); `adapt`, `learn`, ... | VERIFIED offline |

Integration gaps:
1. `agentforge run` still picks authors and reviewers with the M1 `router` (configured order), not M2
   `routing_policy` or M4 adaptive routing. Only `ask` uses M2/M4 routing.
2. M3 workflows and collaboration have no CLI-bound executor for agent steps (see M3 table).
3. M4 experience is not recorded automatically after tasks.

## 4. Mandatory functionality still incomplete
1. Independent cross-vendor review: M1 gate #11, M2 fix review, M3 and M4 Codex reviews. BLOCKED on owner approval
   of live calls.
2. Windows verification of M3 and M4. BLOCKED on the owner's timing (deferred to the end).
3. Live verification of the M2 `ask` path after the review fixes, and of M3/M4 additions to `ask`.
4. Formal owner sign-off of stable M2, M3 and M4 commits, and the merges.
Items 1-3 are verification gaps, not known defects. The three integration gaps in §3 are functional limits that
should be decided before calling the engine "complete end to end".

## 5. Functional, security and reliability blockers
- Functional: no known defect. Limits: §3 integration gaps; non-Python symbol precision PARTIAL.
- Security: no open finding. Every reported finding (M2 15, M3 13, M4 12) is fixed with a regression test. Open:
  cross-vendor review of M3/M4 and of the M2 fixes.
- Reliability: Remote Control sessions on the owner's PC hit `compaction_thrash` earlier (keep steps small).
  Antigravity unattended use stays BLOCKED by its terms. FreeLLMAPI has never been run live.

## 6. Independent review and regression results
| Milestone | Review | Findings | Regression |
|---|---|---|---|
| M1 | Same-agent review only (gate #11 open) | — | 190 py + 17/2 JS (Windows 11) |
| M2 | Codex (read-only, 1 call) | 15 (11 high, 4 medium), fixed `768e472` | 283 Linux; Windows 281 + 1 skip |
| M3 | Separate Claude reviewer | 13, fixed `7741cf2` | 324 Linux 3.11 and 3.13 |
| M4 | Separate Claude reviewer | 12 (1 high, 9 medium, 2 low groups), fixed `81ec922` | 421 Linux 3.11 and 3.13; ruff clean |

## 7. Provider and connector capabilities (from PROVIDERS.md and acceptance reports)
| Capability | claude | codex | agy | freellmapi |
|---|---|---|---|---|
| Live verified in Nexora | yes (M1, M2 eval 20 calls) | yes (M1, 1 review call) | installed only | no |
| Unattended | supported | supported | unverified (BLOCKED by terms) | supported |
| Resume | supported | supported | supported | unsupported |
| Usage reporting | supported | supported (no cache-write, no cost) | unverified | supported |
| Context limit | supported | unverified | unverified | unverified |
| Model discovery | unsupported | experimental | supported | unverified |
| Persistent sessions | unsupported | unsupported | unsupported | unsupported |

Connectors (M3): git, local-docs, rss (allow-listed hosts, redirect checks), MCP descriptors (no client; health
"descriptor only"). All are VERIFIED by tests. None has been used against a live external service in a recorded run.

## 8. Optional integrations
| Integration | Status |
|---|---|
| MCP server (stdio, tools incl. graph_query and impact) | VERIFIED (tests) |
| VS Code extension 0.4.0 | VERIFIED (tests; VSIX in project files) |
| OpenAI-compatible HTTP adapter (FreeLLMAPI) | IMPLEMENTED BUT UNVERIFIED live |
| Multi-repo workspace and planner | VERIFIED (tests) |
| Tree-sitter, LSP/Serena, NetworkX, Neo4j, ripgrep | MISSING by decision (evaluated, deferred; stdlib-only rule) |
| Vector store and embeddings, semantic cache | MISSING by decision (needs an approved embedding provider) |
| Persistent CLI workers (T9) | MISSING (deferred) |
| OS scheduler integration for M4 learning | Documented (Task Scheduler, cron); not installed by Nexora |

## 9. Known token, context, compaction and performance limits
- Claude CLI live arms: B 1026, D 1221, G about 1062 (without warm cache hits) tokens per verified task: **no
  saving on the CLI**. Provider cache reads (1.73 M over 20 calls) dominate and Nexora's prompt-side reduction
  doesn't change them. API adapters were never measured live.
- Offline context reduction is an estimate (median 54% Linux, 49% Windows; 4 bytes per token; self-written tasks).
- Compaction: Nexora detects thrashing and checkpoints, but no native provider compaction event was observed live.
- Startup: about 130 ms per CLI call (new process each time); Codex CLI cold start up to 3 s (vendor side).
- Graph: 1.3 s full build / 0.03 s incremental on 128 files; large repositories not measured.
- M4: `eligible()` reads feedback row by row (N+1); fine at hundreds of rows, unmeasured at 10k+.

## 10. Technical debt and duplicated implementations
| Duplication | Where | Note |
|---|---|---|
| Two routers | `router.py` (M1, used by `run`) and `routing_policy.py` (M2, used by `ask`) | Main integration debt (§3) |
| Two skill loaders | `skills.py` (M2) and `skill_engine.py` (M3) | Same folder contract; two parsers |
| Three handoff forms | `handoff.py`, `structured_handoff.py`, ledger FTS handoffs | Overlapping roles |
| Two history sources | `benchmark.routing_history` and `adaptive_routing.profiles` | M4 replaces the first only behind a policy |
| Three planners | `planner.py` (multi-repo, model call), `m3.plan_request`, `m4.adaptive_plan` | Layered, not unified |
| Three eval harnesses | `evaluation.py`, `m3_eval.py`, `m4_eval.py` | Different purposes, shared patterns |
| Four CLI files | `cli.py`, `cli_m2.py`, `cli_m3.py`, `cli_m4.py` | Kept apart for compatibility |
| Change-intent regexes | `m3.CHANGE`, `m4._WRITES`, `routing_policy` signals | Small, but should be one helper |

## 11. Existing benchmark evidence
- BENCHMARK.md (M1, Windows): Kernel overhead 0-40 ms; Claude/Codex latency tables; Codex token scenarios.
- m2/EVALUATION.md: offline reduction table (8 tasks), live arms B/D/G on Claude (20 calls), Windows offline eval.
- m3/EVALUATION.md: 8/8 fixture tasks, graph sanity run on this repository.
- m4/EVALUATION.md: m4-eval 13/13 (synthetic), 0 provider calls.
- Outside the repository: `kernel/baseline-results-2026-12-15.md`, `performance-audit.md`, `token-audit.md`
  (project files), and the owner's `D:\ai_kernal\m2-windows-results.md`.

## 12. Can the complete M1-M4 engine run real-world tasks end to end?
- **Yes, for the M1 path** (`agentforge run task.toml`: isolated worktree, author, gates, independent review,
  handoff, human merge). It was verified live on Windows with Claude and Codex in M1, and its tests still pass at
  M4. With `[m2] enabled`, `run` adds retrieved context (tests only, not live).
- **Yes for read-only questions** (`agentforge ask`), live-verified on Claude before the M2 review fixes; after them,
  and with the M3 graph stage and M4 routing hook, it is IMPLEMENTED BUT UNVERIFIED live.
- **Not yet for multi-agent workflows**: M3 workflows and collaboration need an executor bound to `run`, which the CLI
  doesn't provide (PARTIAL).
- **Learning loop**: works when experience is synced manually or by the opt-in scheduler; not automatic.
Overall: IMPLEMENTED BUT UNVERIFIED as an integrated M1-M4 engine. The smallest proof is one approved live smoke on
Windows: one `run` task (Claude author, Codex reviewer) with `[m2]`, `[m3]` and `[m4]` on, then `learn sync`.

## 13. M5 refinement backlog
The consolidated, prioritized backlog (24 items with evidence, module, behaviour, investigation, hypothesis,
dependencies, risk, benchmark method and priority) is `docs/m4/M5_BACKLOG.md` at `02bb875`. Additions from this
review are listed in [M5_HANDOFF.md](M5_HANDOFF.md) (route `run` through M2/M4 routing, bind a workflow executor,
automatic experience capture, consolidate duplicated modules).

## 14. Recommendation
Approve **`02bb875`** on `feature/nexora-m4-adaptive-core` as the stable M4 commit. Its code equals `81ec922`
(all review fixes) plus documentation and the `M4` runtime milestone label. It contains M1 `c5e2089`, M2 `8032a1f`
and M3 `57ed97f`. Before calling it fully accepted: run the Windows suite and `m4-eval`, and decide on the Codex
review calls. Merge order stays with the owner: PR 5 (M2 into M1), then M3, then M4.
