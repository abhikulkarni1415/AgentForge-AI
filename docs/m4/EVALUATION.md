# M4 functional evaluation and regression report (Phase 17)

## Functional evaluation (`agentforge m4-eval`)
Offline and deterministic. It builds a throwaway project with **synthetic, labelled** ledger tasks (fake providers
`author` and `second`) and checks each item of the spec's Phase 17 list. No model is called.

| Spec item | Check | Result (2026-12-16, Linux) |
|---|---|---|
| Experience is recorded after verified tasks | experience_recorded | pass |
| Successful and failed outcomes are distinguished | outcomes_distinguished (verified_success / failed / successful_execution) | pass |
| Repeated failures produce recovery recommendations | repeated_failure_advice (provider_timeout x3, retries suppressed) | pass |
| Model recommendations change with verified evidence | model_recommendation_changes (author -> second only after an owner-approved policy; before it: shadow note) | pass |
| Candidate policies can be evaluated offline | candidate_policy_offline_eval (held-out replay: baseline 0.24, candidate 0.92) | pass |
| Retrieval recommendations use relevant experience | retrieval_recommendation (graph beats measured hybrid; not applied) | pass |
| Workflow improvements are proposed, not silently activated | workflow_change_guarded (removing review refused) | pass |
| Approved policies can be activated and rolled back | policy_rollback | pass |
| Learning can be disabled | learning_disable | pass |
| Security and approval constraints can't be bypassed | constraints_not_bypassable (4 refusals) | pass |
| Scheduled learning stays opt-in | schedule_opt_in | pass |
| Existing M1/M2/M3 workflows stay functional | stable_fallback (+ full regression below) | pass |
| Ledger stays the source of truth | ledger_source_of_truth | pass |

13 of 13 passed. Resources: about 0.12 s wall time, 0 provider calls, tokens unavailable (no model call).

What this shows: the mechanisms work (record, evaluate, recommend, govern, activate, roll back). What it does not
show: that Nexora decides better on real work, uses fewer tokens, or improves continuously. Those claims need real
verified experience and a comparable live evaluation with an approved budget (see [M5_BACKLOG.md](M5_BACKLOG.md)).

## Regression
| Run | Result |
|---|---|
| Linux, Python 3.11, full suite | 421 passed (324 inherited M1-M3 + 97 M4) |
| Linux, Python 3.13, full suite | 421 passed |
| `ruff check src tests`, `ruff format --check src tests` | clean |
| Windows | pending: the owner asked for Windows tests at the very end (see [WINDOWS_GUIDE.md](WINDOWS_GUIDE.md)) |

M4 test files: `test_m4_experience.py` (Phases 2-4), `test_m4_adaptive.py` (5-8, 11), `test_m4_governance.py`
(9-10, 12-15, CLI), `test_m4_security.py` (16), `test_m4_review_fixes.py` (independent-review regressions).

## Independent review
A separate Claude reviewer session reviewed `57ed97f..81ec922^` and reported 12 findings (1 high, 9 medium, 2 low
groups). All were fixed in `81ec922`, each with a regression test:
1. Unverified tasks were classified as failures (high). 2. CLI-created policies could never be approved. 3. Workflow
checks missed agent swaps, new conditions and dropped dependencies. 4. Skill front-matter injection. 5. Learning and
module switches not enforced in the scheduler and commands. 6. Reviewer outages counted as failed work.
7. Experiment criteria could be loosened, contamination check used caller input, experiments weren't linked to
policies. 8. Policies could lower `min_samples`. 9. Routing could reorder providers that never beat each other.
10. Retrieval could recommend against an unmeasured default. 11. Failure counts included unverified rows.
12. Loose security-area matching, scheduler lock races, capability rollback state, unscoped history, non-atomic
validation, control-file robustness, id collisions, relative-path fingerprints.

A cross-vendor (Codex) review is still open: it needs one approved live call.
