# Policy registry, experiments and controlled evolution (M4 Phases 9-11)

## Policy registry (`policy_registry.py`)
Types: model_routing, reasoning_selection, context_retrieval, graph_traversal, workflow_selection, skill_selection,
agent_delegation, retry_escalation, failure_recovery, resource_recommendation.

Each version stores: id, version, type, scope (project), body, source evidence, created, author, validation,
approval, compatibility, status, previous stable version and rollback procedure.

```
draft -> candidate -> validated -> approved -> active -> suspended | retired
                \-> draft (failed validation)        rollback: active -> retired, previous_stable -> active
```
- A body containing a protected key anywhere (paid use, data sharing, permissions, approvals, review, credentials,
  secrets, unattended use, cross-provider escalation, sensitivity, tools, escalation limits, protected) is refused
  at creation and again before activation.
- Validation needs evidence (an experiment id) and only applies to a `candidate`; an engine can't validate its own
  policy. Approve, activate, retire, reject, rollback, freeze and preferences: `owner` only, and never the author.
- Activation and rollback are atomic (SQLite savepoint): an interruption leaves the previous policy active.
- Freeze blocks activation, suspension and rollback until the owner unfreezes.
- Owner preferences are a separate table that nothing learned writes to. Events are scoped per project.

Commands: `agentforge policy list|show|history|create <file.json>|validate <ref> <experiment>|approve <ref> --yes|
activate <ref> --yes|suspend <ref>|retire <ref> --yes|reject <ref> --yes|rollback <type> --yes`.

## Experiments (`experiments.py`)
- Dataset: the project's eligible experience ids, frozen at creation; deterministic hash split into a held-out set.
  Benchmark ids are always held out and never used as learning data.
- Contamination: refused when the candidate's sources (or the linked policy's `source_evidence`) overlap the held-out
  set.
- Offline replay: for each held-out experience the baseline and candidate rules name a choice; only experiences
  whose logged choice matches have a known outcome. The rest are reported as `unknown`, never imputed.
- Shadow: `shadow()` returns what the candidate would choose; it is never applied.
- Live: refused unless the owner approved it, and even then executed only through `ask`/`run` with the approved
  budget.
- Acceptance criteria: min samples (>= 5), min delta (>= 0.05), no extra security failures. Callers may tighten
  them, never loosen them. A policy can only be validated by an experiment linked to it.

Commands: `agentforge experiment list|create <file.json>|run <id>|show <id>|approve-live <id> --yes`.

## Controlled self-improvement (`evolution.py`)
Stages: observe, evaluate, identify, propose, owner_approval, candidate, implement, targeted_tests,
regression_security, independent_review, compare, final_approval, activate, monitor, rollback.

Required proposal fields: problem, evidence, components, change, expected benefit, uncertainty, security impact,
compatibility impact, effort, required tests, approvals, rollback plan.

| Guard | Rule |
|---|---|
| Order | One stage at a time; rollback only from activate or monitor |
| Owner stages | owner_approval, final_approval, activate, rollback: owner only, never the author |
| Isolation | `candidate` must record the isolated worktree or branch (implementation runs through `agentforge run`) |
| Evidence | targeted_tests, regression_security, compare need `passed: true` and evidence |
| Review | independent_review needs a reviewer that is not the author or an engine, and an approve verdict |
| Protected areas | security policy, approval, credentials, permissions, data sharing (matched loosely): an owner-approved security review before `implement` |
| Loops | One open proposal per (components, problem); 7-day cooldown after rejection; max 20 open; max 10 per day |

`agentforge evolve suggest` drafts proposal bodies from repeated failures; `evolve propose <file.json>` records one
(author `nexora`); `evolve advance <id> <stage> [--data JSON] [--actor reviewer] [--yes]` moves it on.
