# M1 acceptance checklist

This is the acceptance record for Nexora AI M1, which is built on the AgentForge Kernel. It lists every gate item,
the evidence for it and its state. Some items are **Open** or **Deferred**. M1 is not accepted until the owner
closes or approves each of those items and approves the stable commit.

- Branch: `feature/nexora-m1-stable-core`. It was created locally from `4f43cc7` and has not been pushed.
- Stable commit candidate: the commit that adds this file. Find it with
  `git log -1 --format=%H -- docs/M1_ACCEPTANCE.md`.
- Date of the gate run: 2026-12-16, on Windows 11 with Python in the project `.venv`.

## Gate

States: **Met**, **Partial**, **Deferred** (needs explicit owner approval) and **Open** (not done yet).

| # | Requirement | State | Evidence |
|---|---|---|---|
| 1 | Approved baseline and branch documented | Met | Base `4f43cc7`, branch above, commit table below. The P2 live baseline report is `baseline-results-2026-12-15.md` in the benchmark folder, outside this repository. |
| 2 | Existing functionality preserved | Met | The baseline had 69 Python tests and 16 JS tests. Now there are 190 Python tests and 19 JS tests (17 pass, 2 skipped). Nothing was renamed, and `python -m agentforge` still works (tests/test_rebranding_compat.py). |
| 3 | Accounting defects corrected | Met | T1, T2, T3, B1 and B2 are fixed, plus ledger v3 (P3). P9 verified B1, B2 and T3 live. T1 is covered by tests only (tests/test_accounting.py). |
| 4 | Timing metrics reliable | Met | [BENCHMARK.md](BENCHMARK.md): Kernel setup plus recording takes 0–40 ms, under the 100 ms limit. The thresholds are provisional; see the deferrals. |
| 5 | Provider capabilities accurate | Met | [PROVIDERS.md](PROVIDERS.md) and `agentforge providers capabilities`. Anything not checked is marked `unverified`, `unsupported` or `experimental` rather than claimed. |
| 6 | Session handling safe | Met | T6: a retry resumes the author session (tests/test_retry_resume.py). Codex resume was verified live in P9. Claude resume is covered by tests. |
| 7 | Automated tests pass | Met | See the regression test report below. |
| 8 | Live verification for owner-designated providers | Partial | Claude and Codex: verified live (P2 and P9). Antigravity (agy): **Deferred**, because unattended use is not approved (terms §6). FreeLLMAPI: **Open**, with 0 of 40 calls used. Its key is in editor secret storage and is not in the shell environment, so no live call was made. |
| 9 | Rebranding verified or explicitly deferred | Deferred | The owner decided on a plan only: [REBRANDING.md](REBRANDING.md) (P7). Nothing was renamed. |
| 10 | Security controls preserved | Met | [SECURITY.md](SECURITY.md) (P6) and the regression tests (P8). These still hold: no paid fallback without `allow_paid`, no self-approval, edits only inside the task worktree, unknown usage stays `None`, and merge stays human. |
| 11 | Independent review completed | Open | The P6 review was done by the same agent that wrote the code, so it is not independent. It needs a review by the owner, a user-triggered `/code-review`, or a Codex review using the 1 remaining Codex call. |
| 12 | Remaining limitations documented | Met | The "Known limitations" section of [M2_HANDOFF.md](M2_HANDOFF.md), and the "Not measured" section of [BENCHMARK.md](BENCHMARK.md). |
| 13 | Reproducible stable commit identified | Open | The candidate is the commit that adds this file. It waits for owner approval. |

A missing live benchmark is not reported as done. Multi-file tasks, review, multi-repo tasks and failure recovery
were not benchmarked live. Automated tests cover them, and BENCHMARK.md lists them under "Not measured".

## Deferrals that need owner approval

1. **Rebranding:** plan only, with no renames in M1. The owner has already decided this.
2. **T9, persistent CLI workers:** moved to M2. The measured startup cost is about 130 ms per call.
3. **Antigravity live verification and benchmark:** unattended use is not approved under the terms (§6).
4. **Claude token scenarios:** not rerun live in P9 because the call limit was reached. T1 is checked by tests only.
5. **Extra live workloads:** multi-file, review, multi-repo and failure recovery. Only automated tests cover them.
6. **Latency thresholds:** the 100 ms Kernel-overhead rule is provisional until it is fixed in M2 Phase 0.
7. **Codex usage gaps:** Codex reports neither a cache-write count nor a cost. Both stay `None` and are never
   estimated.

## Implementation plan, as delivered

| Phase | Commit(s) | Result |
|---|---|---|
| Phase 0: discovery | none | Audit approved by the owner |
| P1: branch | none | Branch created from `4f43cc7` |
| P2: live baseline | none | Baseline report in the benchmark folder |
| Fixes | `cbd87d0` (B4), `31f0baa` (B3) | Cross-platform CLI stubs, so tests never reach real provider CLIs. Stop reports exit code 130 on Windows. |
| P3: ledger v3 | `b1d8166` | Accounting metadata for each call |
| P4: performance | `40e1225` (T16), `2df44ef` (T8), `41641b0` (T5), `3866333` (T4), `f051691` (T7), `b0f4809` (T6) | See the audit status below |
| P5: provider contracts | `5649378` | [PROVIDERS.md](PROVIDERS.md) |
| P6: security and recovery | `d1a5e65` | [SECURITY.md](SECURITY.md) |
| P7: rebranding plan | `69866e4` | [REBRANDING.md](REBRANDING.md) |
| P8: regressions | `f232822` | Regression tests, and git timeouts so a stuck worktree cannot hang a run |
| P9: post-benchmark | `77e5387` | [BENCHMARK.md](BENCHMARK.md) |
| Final | this commit | This checklist and [M2_HANDOFF.md](M2_HANDOFF.md) |

## Audit status

The audit findings are in `performance-audit.md` and `token-audit.md` in the benchmark folder, outside this
repository.

| Item | State |
|---|---|
| T1, T2, T3, B1, B2 | Fixed before M1, at base `4f43cc7`. P9 verified B1, B2 and T3 live. T1 is checked by tests. |
| B3, B4 | Fixed in M1 |
| T4, T5, T6, T7, T8, T16 | Fixed in M1 (P4) |
| T9 | Deferred to M2 |
| T10, T11, T12, T13, T14, T15 | No action in M1. Listed as pending in [M2_HANDOFF.md](M2_HANDOFF.md). |

## Regression test report

These counts come from the gate run on 2026-12-16.

- `pytest -q`: 190 passed.
- `ruff check src tests`: all checks passed.
- `ruff format --check src tests`: all files formatted.
- `node --test` on the two extension test files: 19 tests, 17 pass, 0 fail, 2 skipped. Both skipped tests need
  `AGENTFORGE_PYTHON` to point at a Python that has the Kernel installed, so that they can call the real CLI.

| Test file | Tests |
|---|---|
| test_accounting.py | 12 |
| test_adapters.py | 10 |
| test_capabilities.py | 37 |
| test_cli.py | 4 |
| test_console.py | 21 |
| test_handoff_search.py | 9 |
| test_multirepo.py | 9 |
| test_planner_mcp.py | 21 |
| test_rebranding_compat.py | 11 |
| test_regressions.py | 9 |
| test_retry_resume.py | 8 |
| test_review_diff.py | 10 |
| test_runner.py | 16 |
| test_streaming.py | 10 |
| test_vscode_extension.py | 3 |

test_rebranding_compat.py includes one Final test, which checks that this file and the M2 handoff exist and are
linked.
