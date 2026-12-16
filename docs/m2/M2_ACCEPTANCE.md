# M2 acceptance checklist

| Capability (spec §19) | State | Evidence |
|---|---|---|
| Verified M1 foundation | Met | Phase 0 report; base `c5e2089` |
| Dynamic or configurable model registry | Met (live discovery unverified for agy/FreeLLMAPI) | REGISTRY.md |
| Model-specific reasoning profiles | Met (Claude, Codex) | ROUTING.md |
| Deterministic intelligent routing | Met | ROUTING.md |
| Model-specific usage accounting | Met (ledger v4) | BENCHMARK_BUDGET.md |
| Model benchmarking | Harness met; **live runs pending** | EVALUATION.md |
| Local context retrieval / incremental indexing | Met | INDEX_RETRIEVAL.md |
| Context budgeting | Met | CONTEXT_ENGINE.md |
| Compaction, anti-thrashing, bounded recovery, checkpoint validation (10A) | Met in deterministic tests; live native signals unverified | CONTEXT_ENGINE.md |
| Provider-independent persistent memory | Met | MEMORY_CACHE_HANDOFF.md |
| Safe analysis caching and invalidation | Met | MEMORY_CACHE_HANDOFF.md |
| Structured handoffs | Met | MEMORY_CACHE_HANDOFF.md |
| Bounded escalation | Met | ROUTING.md |
| Security and project isolation, data-sharing enforcement | Met (tests) | SECURITY_REGRESSION.md |
| Verified regression results | Met on Linux; **Windows pending** | SECURITY_REGRESSION.md |
| Independent review | **Open** | — |
| Reproducible token efficiency evaluation | Offline met; **live pending** | EVALUATION.md |
| Stable runtime and candidate isolation | Documented; **owner to set up** | PIPELINE_BOOTSTRAP.md, Phase 1 doc |

**Verdict: the Bootstrap Engine is not yet declared ready.** Open: Windows regression run, live benchmark/ablation
with an approved call budget, independent review, owner approval of thresholds, owner approval of the exact stable M2
commit. Optional integrations (Serena, Tree-sitter, LSP, Headroom, Claude-Mem, semantic cache) are not required.
