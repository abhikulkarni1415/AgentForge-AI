# M4 acceptance checklist (spec §22)

Candidate: head of `feature/nexora-m4-adaptive-core`, based on M3 `57ed97f`.

| Mandatory capability | Status | Evidence |
|---|---|---|
| Approved M1, M2 and M3 foundation | Met (M3 formal sign-off pending) | Based on `57ed97f`; 324 inherited tests pass |
| Versioned experience records | Met | `experience.py`, schema v1; [EXPERIENCE_AND_OUTCOMES.md](EXPERIENCE_AND_OUTCOMES.md) |
| Verified outcome evaluation | Met | `outcome.py`, 10 classes |
| Failure intelligence | Met | `failure.py`, 20 categories, fingerprints, retry suppression |
| Evidence-driven model recommendations | Met | `adaptive_routing.py`, `ask` hook behind an active policy |
| Adaptive retrieval recommendations | Met | `adaptive_retrieval.py` |
| Workflow improvement recommendations | Met | `workflow_learning.py` |
| Skill improvement proposals | Met | `skill_learning.py` |
| Controlled self-improvement lifecycle | Met | `evolution.py`, 15 stages |
| Candidate evaluation framework | Met | `experiments.py` (offline, shadow, gated live) |
| Versioned policy registry | Met | `policy_registry.py` |
| Human-governed policy activation | Met | owner-only approve/activate/rollback; tests |
| Capability lifecycle management | Met | `capability_lifecycle.py` |
| Opt-in scheduled learning framework | Met | `scheduler.py` |
| Explainability and owner controls | Met | `governance.py`, `agentforge adapt`, `learn ...` |
| Stable runtime isolation | Met by procedure | [WINDOWS_GUIDE.md](WINDOWS_GUIDE.md): separate worktree and venv; M4 off by default |
| Recovery and rollback | Met | atomic policy activation/rollback, capability rollback, skill rollback |
| Security and regression verification | Linux met; Windows pending | 421 passed on Python 3.11 and 3.13; ruff clean |
| Independent review | Partly met | Claude reviewer: 12 findings, all fixed; Codex review open |

## Not yet done (blocks calling M4 fully accepted)
1. Windows run of the full suite and `m4-eval` (owner asked for it at the very end).
2. Cross-vendor (Codex) review of `57ed97f..<M4 head>` (one approved live call).
3. Pushing the branch: auto mode blocked `git push` in the cloud session; the commits exist locally and in the
   bundle `kernel/m4/nexora-m4.bundle` in the project files until the owner approves the push.
4. Owner approval of the exact stable M4 commit, and the merges (PR 5, then M3, then M4), which stay with the owner.

## Claims not made
Nexora is not autonomous, self-training, production-ready or deeply optimized. No token, latency or quality gain is
claimed; the evaluation used synthetic data and shows mechanisms only.
