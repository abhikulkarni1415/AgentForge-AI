# Nexora M2 architecture (intelligent core)

M2 extends the approved M1 Thin Kernel (`c5e2089`, code-identical to `192f92c`). The Kernel still wraps official
CLIs and documented HTTP APIs; it does not own the CLI agents' model loop (2A.1). Runtime: Python 3.11+, standard
library only (enforced by `tests/test_m2_security.py`). Names stay AgentForge until a rebranding stage is approved.

## Modules

| Module | Phase | Builds on (M1) | Purpose | Doc |
|---|---|---|---|---|
| `registry.py` | 2 | provider contracts | model records, discovery, lifecycle, data class | [REGISTRY.md](REGISTRY.md) |
| `sensitivity.py`, `routing_policy.py` | 3 | `router.py`, T8 classifier | data-sharing rule, modes, profiles, escalation | [ROUTING.md](ROUTING.md) |
| `budget.py`, `benchmark.py`, ledger v4 | 4 | ledger v3 | budgets, profiles, capped harness, context facts | [BENCHMARK_BUDGET.md](BENCHMARK_BUDGET.md) |
| `index.py` | 5–6 | `workspace.git` | incremental index and retrieval | [INDEX_RETRIEVAL.md](INDEX_RETRIEVAL.md) |
| `context.py`, `lifecycle.py` | 7, 10A | ledger, handoff | budget/compression, compaction controller, checkpoints | [CONTEXT_ENGINE.md](CONTEXT_ENGINE.md) |
| `memory.py`, `cache.py` | 8–9 | ledger DB | typed memory, analysis cache | [MEMORY_CACHE_HANDOFF.md](MEMORY_CACHE_HANDOFF.md) |
| `structured_handoff.py`, `skills.py` | 10 | `handoff.py` | handoff format, minimal skills | [MEMORY_CACHE_HANDOFF.md](MEMORY_CACHE_HANDOFF.md) |
| `pipeline.py` | 11–12 | runner, adapters | `ask` pipeline, Runner context, runtime identity | [PIPELINE_BOOTSTRAP.md](PIPELINE_BOOTSTRAP.md) |
| `evaluation.py` | 13–14 | ledger | offline/live evaluation, break-even | [EVALUATION.md](EVALUATION.md) |
| `cli_m2.py` | all | `cli.py` | `models`, `route`, `benchmark`, `index`, `context`, `memory`, `ask`, `runtime`, `eval` | — |

Storage: one SQLite ledger per project (new tables `checkpoints`, `memory`, `memory_fts`, `analysis_cache`,
`cache_stats`; ledger v4 columns) plus derived files under `.agentforge/` (`models.json`, `index.sqlite3`,
`context/`, `checkpoints/`, `evidence/`, `eval/`). No second ledger.

## Contracts kept from M1
No paid fallback without `allow_paid`; no self-approval; worktree isolation; unknown usage stays `None`; merge stays
human; official CLIs and documented APIs only; credentials never read. With `[m2] enabled = false` (default) M1
behaviour is unchanged; every M2 stage can be switched off separately.

## Implementation as delivered (branch `feature/nexora-m2-intelligent-core`)

| Commit | Phase |
|---|---|
| 0840dfc | Ph2 registry |
| 9a92df1 | Ph3 routing and data-sharing enforcement |
| 8df7336 | Ph4 benchmark, budget, ledger v4 (2A.9 prerequisite: context window, turns, native compaction facts) |
| d660efd | Ph5–6 index and retrieval |
| dc046c9, 005d550 | Ph7 + 10A context engine |
| 80e4db9 | Ph8–10 memory, cache, handoff, skills |
| 11c8396 | Ph11–12 pipeline and runtime identity |
| cc06908 | Ph13–15 evaluation, security tests, index recovery |
| (this commit) | documentation, acceptance checklist, M3 handoff |

## External integration evaluation (2A.2)

| Integration | Interfaces / licence (from public docs, not installed here) | Decision |
|---|---|---|
| ripgrep | CLI, MIT/Unlicense, Windows builds | not added; FTS5 is enough at current sizes; can sit behind the index interface |
| Tree-sitter | library + compiled grammars, MIT | deferred; would upgrade non-Python analysis from `partial` |
| Language servers / Serena | per-language servers, MCP (Serena) | deferred to M3 |
| Headroom | proxy / SDK wrapper for API traffic | not added; cannot apply to subscription CLIs without a proxy, which is not allowed |
| Claude-Mem | Claude Code plugin with its own store | not canonical (spec); optional importer later |
| Semantic cache, model-assisted compression | — | deferred (no safe validation yet) |

Licences and Windows support of these tools were not re-verified in this session; verify before any adoption.
