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
- Review of M2 so far is self-review by the authoring agent: **an independent review is still required**.
