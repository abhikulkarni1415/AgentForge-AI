# Nexora M4 architecture: adaptive intelligence and controlled evolution

Branch `feature/nexora-m4-adaptive-core`, based on the M3 stable candidate `57ed97f` (M2 `8032a1f`, M1 `c5e2089`).
Standard library only at runtime. "Learning" here means better *operational decisions* (routing, retrieval,
workflow, skills, recovery) from verified experience. No model is trained and no model weights change. Deep token
and performance work stays in M5 ([M5_BACKLOG.md](M5_BACKLOG.md)).

## 1. Verified baseline (Phase 0, 2026-12-16)
| Item | Evidence |
|---|---|
| M3 commit | `57ed97f` (head of `feature/nexora-m3-knowledge-core`, docs only on top of code `7741cf2`); owner treats it as approved, formal sign-off and merge are still the owner's |
| M3 regression at `57ed97f` | Linux, Python 3.11: 324 passed, `ruff check` and `ruff format --check` clean (re-run in this phase) |
| Acceptance reports | `docs/M1_ACCEPTANCE.md`, `docs/m2/M2_ACCEPTANCE.md`, `docs/m3/M3_ACCEPTANCE.md` |
| Branches and PRs | `main`, `feature/nexora-m1-stable-core`, `-m2-intelligent-core` (PR 5, open), `-m3-knowledge-core` (pushed, no PR), legacy `kernel-*`. No M4 branch existed |
| Provider and model registry | `registry.py` (`models.json`, lifecycle candidate/active/deprecated/missing, data class, owner enable) |
| Usage ledger and benchmarks | `ledger.py` usage v4 (tokens, effort, mode, task class, duration, compactions; unknown = NULL); `benchmark.profiles` and `routing_history` |
| Routing | `routing_policy.route()` with data-sharing filter, paid gate, explicit choice, `history` hook (reorder only, min 5 runs) and bounded `escalate()` |
| Context, memory, cache, compaction | `context.py`, `memory.py` (trust levels), `cache.py`, `lifecycle.py` (thrashing detection, checkpoints) |
| Graph and GraphRAG | `graph.py`, `graph_extract.py`, `graphrag.py`, `impact.py`, `knowledge.py` |
| Agents, skills, workflows | `agents.py`, `collab.py`, `skill_engine.py` (versioned), `workflow.py` (checkpoints, approvals, protected steps) |
| Connectors and plugins | `connectors.py` (hub, approvals, audit, injection markers), `plugins.py` |
| Independent review | M2: Codex review, 15 fixed. M3: Claude reviewer, 13 fixed; Codex review of M3 still open (needs a live call) |
| Existing learning | Only `routing_history` (success rate per provider and task class, from ledger steps). No experience model, outcome evaluator, failure classifier, policy registry or improvement lifecycle |
| M5 backlog | `docs/m2/POST_M4_BACKLOG.md`, `docs/m3/M5_BACKLOG.md` |

## 2. Gap analysis
| Spec need | Existing | Gap closed by |
|---|---|---|
| Experience records | ledger tasks/steps/gates/usage | `experience.py` (references ledger rows; no second database) |
| Verified outcomes | task status, gates, review step | `outcome.py` (10 classes; confidence and exit codes ignored) |
| Failure intelligence | step detail text, lifecycle thrashing | `failure.py` (20 categories, fingerprints, retry suppression) |
| Adaptive routing | `route(history=...)` | `adaptive_routing.py` feeds `history`; no second router |
| Adaptive retrieval | M2 retrieval, M3 GraphRAG | `adaptive_retrieval.py` (recommendations only) |
| Workflow learning | M3 engine checkpoints and logs | `workflow_learning.py` |
| Skill learning | M3 skill engine | `skill_learning.py` |
| Policy registry | none | `policy_registry.py` |
| Controlled evolution | none | `evolution.py` |
| Experiments | M2 offline/live eval harness | `experiments.py` (offline replay, shadow, gated live) |
| Capability lifecycle | registries with their own enable/disable | `capability_lifecycle.py` |
| Scheduled learning | none | `scheduler.py` |
| Explainability and controls | route explanations | `governance.py` |
| Integrated flow | M3 `plan_request`, M2 `Pipeline.ask` | `m4.py` (+ one hook in `ask`) |

## 3. Adaptive architecture
```
 CLI (cli_m4: learn, outcome, failures, recommend, policy, experiment, evolve, capabilities, schedule, adapt, m4-eval)
        |
   m4.adaptive_plan  ------------------>  m3.plan_request (evidence, impact, skill, workflow, agents)
        |                                         |
   governance (controls, Recommendation)    M2 Pipeline.ask --hook--> m4.adaptive_history --> routing_policy.route
        |                                                            (only with an ACTIVE owner-approved policy)
   adaptive_routing  adaptive_retrieval  workflow_learning  skill_learning  failure
        \______________________|_______________|_______________/
                         ExperienceStore (m4_* tables in ledger.sqlite3)  <-- outcome.evaluate <-- ledger rows
                               |
   policy_registry <-- experiments (offline/shadow)    evolution (15-stage lifecycle)    capability_lifecycle
                               |                                                            |
                          scheduler (opt-in, recommends only)                    existing registries (models,
                                                                                 skills, agents, connectors)
```
Thin kernel: M4 modules never call a provider, never install anything and never run shell commands (a test checks
this). Execution stays with `agentforge run` (M1 worktree, gates, review, human merge) and `agentforge ask` (M2).

## 4. Experience data model
See [EXPERIENCE_AND_OUTCOMES.md](EXPERIENCE_AND_OUTCOMES.md). Rows live in `m4_experiences` inside the ledger file.
Token counts are not copied: `usage_ids` reference ledger usage rows.

## 5. Learning policy design
- Evidence: only rows with provenance `ledger` and verification `verified`, with owner feedback applied.
- Success: `verified_success` only. `unverified`, `successful_execution`, `cancelled` and `blocked` are not evidence
  either way. Partial, failed, owner-rejected, security and regression failures count as failures.
- Statistics: 95% Wilson interval; at least 5 decided outcomes per arm; one option replaces another only when its
  lower bound beats the other's rate (`learnstats.better`). Otherwise the stable default stays.
- Profiles keep provider, model version, reasoning level, task class, domain and billing mode apart.
- Application: a recommendation is *applied* only through an active, owner-approved policy of its type. Without
  one it is shown as a shadow recommendation. See [ADAPTIVE_DECISIONS.md](ADAPTIVE_DECISIONS.md).

## 6. Security and governance design
See [GOVERNANCE_SECURITY.md](GOVERNANCE_SECURITY.md). In short: only the `owner` actor approves, activates, rolls back,
freezes, sets preferences or changes controls; engine actors can draft and propose only. Policies can't touch
immutable constraints. Learning, every module and scheduling are off unless the owner turns them on.

## 7. Implementation sequence (as executed, local commits)
| Phases | Commit |
|---|---|
| 2-4 experience, outcomes, failures | `046c5db` |
| 5-8, 11 routing, retrieval, workflow, skills, policy registry | `bad50cd` |
| 9-10, 12-16 evolution, experiments, capabilities, scheduler, governance, pipeline, CLI, security tests, eval | `dd66e7f` |
| Independent-review fixes (12 findings) | `81ec922` |
| Documentation | head of the branch |

## 8. Functional evaluation plan
`agentforge m4-eval`: 13 deterministic checks for the spec's Phase 17 list on synthetic ledger tasks. Results and
limits: [EVALUATION.md](EVALUATION.md).

## 9. Dependency assessment
No new runtime dependency. Test tools unchanged (pytest, ruff). Statistics are hand-written (Wilson interval).
Optional integrations considered and not adopted: scipy/statsmodels (not needed for Wilson bounds), APScheduler or
a daemon (the spec forbids assuming an always-on service; OS schedulers are documented instead).

## 10. Resources and risks
Built in one cloud session; no provider calls by Nexora. One independent Claude reviewer session.
`m4-eval` runs in about 0.1 s; the full suite in about 52 s on Linux.

| Risk | Mitigation |
|---|---|
| Too little real experience to change any decision | Fallback to M2/M3 behaviour is the default; nothing is applied without a policy |
| Poisoned or fabricated evidence | Only verified ledger rows count; trusted feedback actors only |
| Overfitting on small samples | Wilson bounds, minimum samples (policies can't lower them), held-out experiments |
| Self-reinforcing improvement loops | One open proposal per problem, rejection cooldown, daily and open caps |
| A local user with file access can edit the database | Out of scope for an in-process guard; the controls stop the *engine*, not the machine owner |
