# Workflow SDK

Module: `workflow.py`. CLI: `agentforge workflow list|show|validate|run|resume|status|history|cancel`.

A workflow is versioned data (TOML, JSON or dict) with steps of these types:
- `tool`: a deterministic handler;
- `agent`: runs through an injected executor;
- `validate`: a check that must pass;
- `approval`: a human gate;
- `condition`: evaluates its `when` only.

Step fields: `needs`, `when` (`step.ok`, `not step.ok`, `step.key == 'v'`, `!=`), `writes`, `retries`,
`timeout_s`, `group` (parallel only when the engine has `allow_parallel=True`), `protected` and `params`.

**Validation before any execution:**
- duplicate ids, unknown types and unknown dependencies;
- cycles;
- conditions that read a step that is not an ancestor;
- inactive or unknown agents;
- unknown skills, and agent tools that do not cover the skill (missing capability);
- writes outside the agent's permissions (permission conflict);
- protected steps without an approval ancestor;
- conditional approvals that guard a protected step.

**Execution:**
- Checkpoints are written atomically after every step to `.agentforge/workflows/<run>.json`, and every event is
  appended to `<run>.log.jsonl`.
- Approvals pause the run (`awaiting_approval`). `resume --approve <step>` continues it.
- Retries are bounded. A timed-out step is never retried, because its handler cannot be cancelled; it is reported
  as "may still be running".
- Cancellation is checked between steps.
- Resume keeps completed steps and re-runs only failed or remaining ones.
- A protected step (any `deploy`) runs only when every approval ancestor was granted. Its `when` cannot bypass
  this.

**Built-in workflows:** bug-fix, feature, code-review, security-audit, cross-repo-change, research, documentation,
and deploy. Deploy is defined but has no handler and needs authorization. The research plugin adds research-brief.

The CLI runs deterministic workflows only. Workflows with agent steps run from the SDK, with an executor bound to
`agentforge run` for authored changes (isolated worktree, gates, independent review, human merge) or `ask` for
read-only work.
