# Experience data model and outcome evaluation (M4 Phases 2-4)

## Experience records (`experience.py`)
Table `m4_experiences` in `.agentforge/ledger.sqlite3`, unique per `(project, source_key)` so recording the same
attempt twice keeps one row. `schema_version` is 1.

| Spec field | Column / body key | Source |
|---|---|---|
| Experience ID | `id` (`exp-…`, always generated) | store |
| Project and repository scope | `project`, `repo` | `[project] name` or root folder |
| Task identity | `task_id`, `source_key` (`task:<id>`) | ledger task |
| Intent, complexity | `intent`, `complexity`, `task_class` | usage v4 `task_class`, else `routing_policy.signals` |
| Security and operational risk | `risk`, `sensitivity` | task spec, `sensitivity.classify` |
| Repository and runtime versions | `repo_commit`, `runtime_version` | task base commit, package version |
| Provider, model, reasoning | `provider`, `model`, `effort`, `mode`, `billing_mode` | latest ledger usage row |
| Agent, skill (+version), workflow (+version) | same names | caller context (M3 plan or workflow run) |
| Context and graph retrieval strategy | `retrieval_strategy`, `graph_strategy` | caller context |
| Context size | `context_chars` | caller context |
| Tool usage | body `tools` | caller context |
| Input, output, reasoning, cache tokens | **not copied**: body `usage_ids` | ledger usage rows; `ExperienceStore.usage()` sums them |
| Execution time | `duration_s` | sum of usage `duration_s` |
| Retries, escalations | `retries`, `escalations` | author attempts; escalations from context (else unknown) |
| Compaction, checkpoint, recovery events | `compactions`, `checkpoints`, `recoveries` | usage v4 compactions; others from context |
| Test outcomes | body `tests` | final gate run |
| Independent review findings | body `review` | review step |
| User feedback | table `m4_feedback` | owner/user only; corrections supersede |
| Final acceptance | body `acceptance` | `owner.accepted` / `owner.rejected` ledger events |
| Failure classification | `failure_category`, `failure_fingerprint` | `failure.classify` (real failures only) |
| Evidence provenance | `provenance` (`ledger`, `manual`, `import`, `synthetic`), body `evidence` refs | store |
| Data sensitivity | `sensitivity` | classification only; the objective text is not stored |
| Verification status | `verification` (`verified`, `unverified`, `disputed`) | outcome evaluator |

Rules: unknown stays `None`; only ledger-derived rows can be `verified`; only verified ledger rows are learning
evidence; another project's rows are never returned; ids can't be chosen by the caller.

Commands: `agentforge learn status|sync|record <task>|list|show <id>|feedback <id> <value> --yes|correct <fid>
<value> --yes|delete <id> --yes|export <file>`.

## Outcome evaluation (`outcome.py`)
| Outcome | When | Learning signal |
|---|---|---|
| `security_failure` | security validation failed | failure |
| `owner_rejected` | owner rejected (event or feedback) | failure |
| `regression_failure` | a previously passing check now fails | failure |
| `cancelled` | task cancelled | none |
| `blocked` | paused or waiting for a reviewer | none |
| `partial` | some acceptance checks passed, some failed | failure |
| `failed` | checks failed, review requested changes, or the run failed | failure |
| `verified_success` | acceptance/tests passed **and** independent review approved (or not required, or owner accepted) | success |
| `successful_execution` | checks passed, review still pending or unavailable | none |
| `unverified` | ran, but nothing independent verified it | none |

Model confidence, self-reported success, a zero exit code and low token use are recorded as ignored signals. A
reviewer outage ("reviewer error") is `unavailable`, not a verdict on the author.

## Failure intelligence (`failure.py`)
20 categories from the spec plus `unknown`. Structured evidence (security result, thrashing, failed gates, review
verdict) wins over text; then ordered regular expressions. The fingerprint is the category plus the error text
with paths, file names, hex ids, numbers and quoted values removed.

| Permanent (never auto-retried) | Transient (retry with backoff) |
|---|---|
| unsupported capability, invalid configuration, security violation, permission denial | timeout, rate limit, connector, tool |

A fingerprint seen 3 times (verified ledger rows only) suppresses retries and asks a human. Strategies never include
granting permissions, skipping review or approval, allowing paid use or sharing data (`FORBIDDEN_ACTIONS`, tested).
Compaction thrashing maps to "stop summarizing, resume from the last verified checkpoint".

Commands: `agentforge failures` (repeated fingerprints), `agentforge failures "<error text>"` (classify and advise).
