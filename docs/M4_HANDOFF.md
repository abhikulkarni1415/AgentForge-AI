# M4 status (adaptive intelligence and controlled evolution)

M4 adds a stdlib-only adaptive layer on `feature/nexora-m4-adaptive-core`, based on the M3 stable candidate
`57ed97f`. It records verified experience from the ledger, evaluates outcomes, classifies failures, recommends
routing, retrieval, workflows and skills, and governs every change through a versioned policy registry, offline
experiments and a 15-stage improvement lifecycle with owner approvals. Start with
[m4/ARCHITECTURE.md](m4/ARCHITECTURE.md) and the gate in [m4/M4_ACCEPTANCE.md](m4/M4_ACCEPTANCE.md).

## Checkpoint (2026-12-16)
| Item | State |
|---|---|
| Phases 0-18 | Implemented and documented |
| Commits | `046c5db` (Ph2-4), `bad50cd` (Ph5-8, 11), `dd66e7f` (Ph9-10, 12-16), `81ec922` (12 review fixes), docs at head |
| Tests | 421 passed on Linux, Python 3.11 and 3.13; ruff clean; `m4-eval` 13/13 (synthetic data) |
| Independent review | Claude reviewer: 12 findings, all fixed with regression tests. Codex review open |
| Windows | Pending, run at the very end on the owner's PC ([m4/WINDOWS_GUIDE.md](m4/WINDOWS_GUIDE.md)) |
| Push | Blocked by auto mode in the cloud session; bundle in project files `kernel/m4/nexora-m4.bundle` |
| Approvals pending | push of the branch, exact stable M4 commit, Codex review call, merges (owner) |

## Decisions taken under the owner's blanket approval (2026-12-16 13:34)
- Base: M3 `57ed97f`. All phases run without stopping; one report at the end.
- No new runtime dependency, no provider calls, no paid use, no M5 branch, no merge.
- Learning is off unless `[m4] enabled = true`; even then recommendations are shadow-only until the owner activates
  a policy. Minimum 5 decided outcomes per option; policies can raise it, not lower it.

## Next steps
1. Owner approves pushing `feature/nexora-m4-adaptive-core` (or fetches the bundle).
2. Windows run: `pytest -q` and `agentforge m4-eval` in a separate worktree.
3. One Codex review call for `57ed97f..<M4 head>`.
4. Owner approves the stable M4 commit; merges stay with the owner.
5. M5 only with approval: [m4/M5_BACKLOG.md](m4/M5_BACKLOG.md).

The M3 to M4 handoff that this file held before is in git history (`57ed97f:docs/M4_HANDOFF.md`).
