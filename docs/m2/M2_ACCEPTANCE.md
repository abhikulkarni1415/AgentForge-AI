# M2 functional acceptance report

Owner decision (2026-12-16): deep token optimization and the 15% token-saving target are **deferred until after M3
and M4**. M2 is accepted on function, reliability and security. Efficiency evidence is kept unchanged in
[EVALUATION.md](EVALUATION.md); open optimization work is in [POST_M4_BACKLOG.md](POST_M4_BACKLOG.md).

Candidate: `feature/nexora-m2-intelligent-core`, base M1 `c5e2089`. No live provider call was made for this report.

## Regression status
| Where | Commit | Result |
|---|---|---|
| Linux (cloud) | this commit | 283 passed, ruff check + format clean, extension 17 pass / 0 fail |
| Windows (owner PC) | `e6152c5` (same code as `768e472`) | 281 passed, 1 skipped (symlink test needs a Windows privilege), ruff clean |
| Windows (owner PC) | `3bdc004` | 266 passed; M1 stable worktree `doctor` exit 0 (claude, codex, agy available) |

## Functional checklist
Verified = deterministic tests on Linux and Windows. Live = exercised against a real provider on the owner's PC.

| Function | Verified | Live | Evidence |
|---|---|---|---|
| M1 core: worktree, gates, independent review, human merge, retry/resume, ledger | yes | yes (M1 acceptance) | M1 tests, docs/M1_ACCEPTANCE.md |
| M2 off by default; M1 behaviour unchanged when off | yes | — | test_pipeline, all M1 tests |
| Model registry, lifecycle, nothing auto-enabled | yes | discovery not live | test_registry |
| Routing: modes, profiles, data sharing first, unattended guard, bounded escalation | yes | Claude (eval arms) | test_routing_policy, test_review_fixes 01-05 |
| Budgets (hard/advisory) and ledger v4 facts | yes | Claude usage recorded | test_benchmark_budget, test_accounting |
| Incremental index, retrieval, symlink and secret safety | yes | Windows offline eval (107 files) | test_index, test_review_fixes 07-08 |
| Context compose, protected kinds, evidence store | yes | Claude (arms D, G) | test_context_lifecycle |
| 10A controller: pressure, compaction, cooldown, thrash detection, recovery, pause | yes | native compaction signals not observed live | test_context_lifecycle, test_review_fixes 14-15 |
| Checkpoints: atomic, sha256, versioned, idempotent resume | yes | — | test_context_lifecycle, test_review_fixes 15 |
| Memory: kinds, trusted promotion, rescan, staleness, isolation | yes | — | test_memory_cache, test_review_fixes 10 |
| Analysis cache: exact key, dependency re-hash, no side effects | yes | Claude (arm G hits) | test_memory_cache, test_review_fixes 13 |
| Structured handoff, skills | yes | — | test_handoff_skills |
| `ask` pipeline (read-only, untrusted framing, redaction) | yes | Claude, before the review fixes | test_pipeline, test_review_fixes 09, 11 |
| `run` with M2 context (authorized for the author) | yes | — | test_review_fixes (end-to-end) |
| Evaluation harness with real call counting | yes | Claude arms B/D/G | test_m2_security, test_review_fixes 12 |
| Stdlib-only runtime | yes | — | test_m2_security |

## Provider capabilities
| Provider | Verified live | Not verified |
|---|---|---|
| Claude CLI | `ask`/eval calls (20), usage and context window reporting | native `compact_boundary` event, `ask` after the review fixes |
| Codex CLI | read-only `exec` review (1 call), M1 runs | model discovery, context facts in M2 |
| Antigravity (agy) | installed (`doctor`) | unattended use (terms); `ask` now refuses it (read-only not enforceable) |
| FreeLLMAPI | — | everything live (was off) |

## Independent review
Codex read-only review of the M2 diff: 15 findings (11 high, 4 medium), all fixed in `768e472` with one regression
test each; list in [SECURITY_REGRESSION.md](SECURITY_REGRESSION.md). **The fixes themselves have not yet had an
independent review** (needs one Codex call, which needs owner approval).

## Blockers
- Functional or reliability blockers: **none found** in the evidence.
- Open before the stable commit can be approved (security process, not code defects):
  1. Independent read-only review of the fix diff `3bdc004..768e472` (1 Codex call).
  2. One live `ask` smoke call on the fixed pipeline (1 Claude call), since the review fixes changed `ask`.

## Recommendation
Stable M2 candidate: the commit that adds this report (see the PR). Its code is identical to `768e472` plus one test.
Approve it as stable once items 1 and 2 pass; if either finds a real defect, fix it and re-run the gate first.
No merge and no M3 branch without the owner's approval.
