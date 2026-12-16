# M3 functional evaluation and regression report

## Method
Command: `agentforge m3-eval [--json] [--out file]` (module `m3_eval.py`).

- **Fixtures.** Four built-in repositories: a backend with endpoints, SQL, tests, docs, BR/REQ ids and config; a
  mobile client; an admin client; and an ops repository with no HTTP use.
- **Ground truth.** Written by hand.
- **No model calls.** Token use is therefore `unavailable`, not zero. Wall time and storage are measured.

**Honest limits.**
- The fixtures and the ground truth were written in the same session as the code.
- Three questions failed on the first run and the code was improved: file-name resolution, ranking, and endpoint
  carry-over for "dependents". One ground-truth edge (`orders.test.ts VALIDATES orders.ts`) was missing from the
  truth set and was added, because it is correct under the documented rule.

So the scores below show that the features work as specified on these fixtures. They are not evidence of accuracy
on unseen code.

## Results (Linux, after the review fixes)
### Summary

- binary_tasks_passed: 8/8
- relationship_precision: 1.0
- relationship_recall: 1.0
- retrieval_accuracy: 1.0
- impact_recall: 1.0
- impact_false_positives: 0

### Tasks

### relationship_correctness
```json
{
 "missed": [],
 "precision": 1.0,
 "recall": 1.0,
 "unexpected": []
}
```
### retrieval_accuracy
```json
{
 "questions": [
  {
   "expected": "tests/test_pricing.py",
   "fallback": false,
   "found": true,
   "question": "Which tests cover BR-1?"
  },
  {
   "expected": "GET /api/orders",
   "fallback": false,
   "found": true,
   "question": "Which APIs depend on fetch_orders?"
  },
  {
   "expected": "checkout",
   "fallback": false,
   "found": true,
   "question": "What depends on order_total?"
  },
  {
   "expected": "src/shop/pricing.py",
   "fallback": false,
   "found": true,
   "question": "Where is discount defined?"
  },
  {
   "expected": "commit",
   "fallback": false,
   "found": true,
   "question": "What changed recently in pricing.py?"
  },
  {
   "expected": "web/checkout.js",
   "fallback": false,
   "found": true,
   "question": "Which repositories depend on the /api/checkout endpoint?"
  },
  {
   "expected": "test_total",
   "fallback": false,
   "found": true,
   "question": "Which tests cover order_total?"
  },
  {
   "expected": "list_orders",
   "fallback": false,
   "found": true,
   "question": "What calls connect?"
  }
 ],
 "score": 1.0
}
```
### impact_correctness
```json
{
 "affected": 8,
 "evidence_complete": true,
 "false_positives": [],
 "recall": 1.0
}
```
### cross_repo_planning
```json
{
 "ok": true,
 "repos": [
  "backend",
  "mobile"
 ],
 "unaffected": [
  "admin",
  "ops"
 ],
 "writes_applied": false
}
```
### bug_fix_planning
```json
{
 "ok": true,
 "tests": [
  "shop/backend:tests/test_pricing.py"
 ]
}
```
### feature_planning
```json
{
 "files": [
  "shop/backend:src/shop/api.py",
  "shop/admin:web/checkout.js"
 ],
 "ok": true,
 "repos": [
  "shop/admin",
  "shop/backend"
 ]
}
```
### retrieval_after_change
```json
{
 "ok": true,
 "old_symbol_gone": true
}
```
### independent_review
```json
{
 "ok": true
}
```
### workflow_recovery
```json
{
 "ok": true,
 "runs": [
  "a",
  "b",
  "b",
  "c"
 ]
}
```
### connector_permissions
```json
{
 "checks": [
  true,
  true,
  true,
  true
 ],
 "ok": true
}
```
### non_software_workflow
```json
{
 "ok": true
}
```

### Resources

- graph_build_seconds: 0.3
- graph_db_bytes: 1874416
- graph_nodes: 57
- graph_edges: 88
- tokens: unavailable (no model calls in this evaluation)
- security_violations: 0

## Sanity run on a real codebase (this repository, 128 files)
| Measure | Value |
|---|---|
| Full graph build | 1.34 s; 1,466 nodes; 4,160 edges (1,856 verified, 2,304 inferred) |
| Incremental update, nothing changed | 0.03 s; 0 files re-extracted |
| "What depends on blob_hash?" | 6 call sites found, in `index.py`, `cache.py`, `graph_extract.py` and `memory.py` |
| `impact allowed` | Resolves two same-named functions (`sensitivity.allowed`, and a nested helper in `workspace.py`). Name-based call resolution cannot tell them apart; use `path::name` to be precise. This is a known limit of inferred CALLS edges |

## Regression
| Where | Commit | Result |
|---|---|---|
| Linux, Python 3.13 | `7741cf2` | 324 passed; ruff check and format clean |
| Linux, Python 3.11 | `7741cf2` | 324 passed |
| Windows (owner PC) | see [M3_ACCEPTANCE.md](M3_ACCEPTANCE.md) | |

283 tests were inherited from M1 and M2 and all of them still pass. One compatibility test was updated on purpose:
the MCP tool list now also contains `agentforge_graph_query` and `agentforge_impact`, and all earlier tool names are
unchanged. The M2 `ask` path is unchanged when `[m3]` is off (`test_ask_without_m3_is_unchanged...`).

## Not measured
- Live provider behaviour with graph context.
- Token savings, which are deferred to M5.
- Behaviour on large multi-language repositories, where non-Python analysis is `partial`.
