# Governance, explainability and security (M4 Phases 14 and 16)

## Owner controls (`governance.py`, `agentforge learn ...`)
| Control | Command |
|---|---|
| Enable or disable learning | `learn enable --yes` / `learn disable --yes` (default follows `[m4] enabled`) |
| Freeze active policies | `learn freeze --yes` / `learn unfreeze --yes` (also freezes the policy registry) |
| Approve or reject recommendations | `policy approve|reject <ref> --yes`, `evolve advance <id> owner_approval --yes` |
| Inspect experience | `learn list`, `learn show <id>` (with ledger usage and feedback) |
| Correct feedback | `learn correct <feedback-id> <value> --yes` (supersedes, keeps history) |
| Delete experience | `learn delete <id> --yes` |
| Export learning records | `learn export <file.json>` |
| Restore previous policies | `policy rollback <type> --yes` |
| Disable one module | `learn module <routing|retrieval|workflow|skills|failure|evolution|experiments|capabilities|schedule> off --yes`, or `[m4] <module> = false` |

Controls are stored per project in `.agentforge/m4/controls.json`; a damaged file turns learning off. A module
switched off in the config stays off until the config changes. A switched-off module still answers read-only
commands (list, show, history, status). `--yes` marks an owner action; engine code paths never use the owner actor.

## Explainability
Every recommendation from `agentforge adapt` uses one shape (`governance.Recommendation`): what, why, supporting
experience, uncertainty, previous policy, proposed policy, expected impact, required approvals, alternatives and
whether it was applied. `ask` adds a line to its route explanation when adaptive routing was considered.

## Project isolation and learning-input safety
Experience, feedback, policies, events, experiments and proposals are all scoped by project; another project's rows
are never read. Feedback is accepted from `owner` and `user` only. Tool, connector, model, web, file and scheduler
output is never feedback, and one request is never a learned preference (`governance.trusted_input`).

## Security verification (tests/test_m4_security.py, tests/test_m4_review_fixes.py)
| Spec item | Verified by |
|---|---|
| Experience isolation | cross-project store, policy and history tests |
| Policy versioning and approval | lifecycle tests; engine actors refused; tampered status without approval refused |
| Provenance | manual, import and synthetic rows are never verified or eligible |
| Routing restrictions | learned history can't select a paid provider without `allow_paid`; explicit choice wins; data-sharing filter still applies |
| Connector boundaries | M4 never calls connectors except local health through the M3 hub |
| Stable and candidate isolation | evolution candidate stage needs recorded isolation; activation is owner-only |
| Independent review | evolution review needs a non-author, non-engine reviewer and an approve verdict |
| Recovery and rollback | atomic activation; failed rollback leaves the active policy; capability rollback restores exact state |
| Scheduled job permissions | scheduler actor refused for approvals; opt-in; learning switch honoured |
| Resource budgets | scheduler time budget, daily runs, proposal caps; min sample floors |
| Secret exclusion | experience stores no objective text; export checked for a planted key |
| Prompt injection | skill proposals refuse injection phrases and front-matter injection; feedback text is data |
| M1/M2/M3 compatibility | full suite (324 inherited tests) passes; M4 off by default |

Adversarial scenarios covered: poisoned records, fabricated success metrics and confidence, malicious feedback,
incorrect historical conclusions, stale model profiles, unsafe learned routing, cross-project leakage, candidate
self-approval, unauthorized activation, unauthorized installation (static check: no subprocess, network, pip,
eval or exec in M4 modules), removal of validation steps, improvement loops, excessive scheduled runs, compaction
thrashing, interrupted upgrades, failed rollback and unavailable optional components.

## Known limits
- These are in-process guards against the engine, agents and scheduled jobs. Someone with write access to the
  `.agentforge` folder can edit the database directly; that is the machine owner's responsibility.
- The independent review was done by a separate Claude session. A cross-vendor (Codex) review needs one approved
  live call and is still open, as it is for M3.
- Windows verification of M4 is pending (the owner asked to run Windows tests at the very end).
