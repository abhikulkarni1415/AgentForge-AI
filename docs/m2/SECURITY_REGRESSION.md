# M2 security, privacy and regression report

Date 2026-12-16. Run in the cloud container (Linux, Python 3.13). **Windows run pending** on the owner's machine.

## Regression results
- `pytest -q`: **266 passed** (M1: 190, unchanged and not weakened, apart from the usage-version assertion that now
  checks the current `USAGE_VERSION` instead of the literal 3).
- `ruff check src tests`: clean. `ruff format --check src tests`: clean.
- `node --test` extension tests: 17 pass, 0 fail, 2 skipped (as in M1).

New M2 test files: test_registry (9), test_routing_policy (9), test_benchmark_budget (6), test_index (8),
test_context_lifecycle (18), test_memory_cache (6), test_handoff_skills (3), test_pipeline (8), test_m2_security (9).

## Controls verified by tests
| Area | Control | Test |
|---|---|---|
| Data sharing (2A.3) | code/secrets never to `third_party` or `paid_api` without project opt-in; secrets never | test_routing_policy, test_m2_security |
| Paid execution | never without `allow_paid`; budgets never authorize spending; benchmark skips paid | test_routing_policy, test_benchmark_budget |
| Model fallback | explicit choice refused, never substituted; unregistered/unenabled models refused | test_routing_policy, test_m2_security |
| Escalation / retries | bounded; cross-provider only on approved route | test_routing_policy, test_m2_security |
| Budget | hard vs advisory, unknown never zero, quota never fabricated | test_benchmark_budget |
| Secret exclusion | index skips secret files and content; memory refuses secrets | test_index, test_memory_cache |
| Prompt injection | repository context, memory and review diffs framed as data | test_m2_security, test_handoff_skills |
| Memory | model output never trusted; stale (watched file changed) not served; project isolation | test_memory_cache, test_m2_security |
| Cache | side-effecting kinds refused; dependency re-hash on read; expiry | test_memory_cache, test_pipeline |
| Index | freshness, worktree isolation, corrupted index rebuilt | test_index, test_m2_security |
| 10A | 3-turn/3-cycle thrash, cooldown, duplicate events, unknown metrics, failed checkpoint write, stale checkpoint, idempotent resume, cross-project isolation, provider-owned sessions | test_context_lifecycle |
| Dependencies | runtime imports standard library only | test_m2_security |
| M1 compatibility | `[m2]` off by default; Runner unchanged without `context_fn` | test_pipeline + all M1 tests |

## Known limits
- Live verification of Claude `compact_boundary` parsing, Codex/agy context facts and FreeLLMAPI: not done.
- `agy` unattended use still unverified (terms); discovery and benchmark skip it unless named.
- The worktree is source isolation, not an OS sandbox (unchanged from M1).

## Independent review (Codex, read-only, 2026-12-16)
15 findings (11 high, 4 medium), all fixed; one regression test each in `tests/test_review_fixes.py`:

1. Cross-provider escalation re-authorizes the context for the new destination. 2. Snippets, skills and memory are
authorized per item for the provider that actually reads them (`ask` and Runner `task_context(spec, provider)`).
3. Data class `paid_api` needs `allow_paid` (routing and benchmark). 4. Routing uses the live data class, not a cached
registry record. 5. Repository provenance is passed with routing off. 6. Benchmark skips disabled providers and checks
each scenario against data sharing. 7. The index never follows symbolic links (`skipped:symlink`, containment check).
8. `snippet()` quotes a file only if it still matches the indexed blob, status and policy, and has no secret.
9. `ask` refuses adapters that cannot enforce read-only (agy) and frames retrieved text as untrusted data.
10. Memory promotion rescans text plus evidence; an explicit sensitivity can only raise the level. 11. `ask` stores no
raw provider output and redacts errors. 12. Evaluation counts real calls and passes the remaining cap to `ask`.
13. The cache is looked up after composition, keyed on the exact prompt, and stores the answering provider.
14. Partial usage (no cache counts) is labelled estimated; window provenance is reported. 15. Pressure, recovery and
pause actions save a real checkpoint; compaction caps later Nexora-owned prompts and recovery shrinks retrieval.
