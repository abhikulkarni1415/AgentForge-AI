# Agent registry specification

Module: `agents.py`. CLI: `agentforge agents list|show|validate|enable|disable`.

An agent is a configured execution role. It is not a process, and it does not imply an extra model call. Each
`AgentDefinition` has:
- identity: id, role, `agt_id`, objective, capabilities;
- tools: `allowed_tools`, drawn from a fixed list (read, search, graph, impact, edit, test, git-read, git-commit,
  web, connector, review);
- providers: `allowed_providers` and `allowed_models`;
- reasoning: `reasoning` (low, medium or high);
- budgets: `context_budget` and `resource_budget` (max_calls, max_minutes);
- data and permissions: `data_scope`, `read`, and `write` (path patterns; empty means read-only);
- contracts: `inputs`, `outputs`, `validation`, `escalation`;
- `version` and `status` (active, inactive, deprecated, registered).

**Built-in active roles**, with their immutable AgentForge ids:

| Role | Id |
|---|---|
| Orchestrator | AGT-014 |
| Research Agent | AGT-016 |
| Architect Agent | AGT-002 |
| Developer Agent | AGT-005 |
| Independent Reviewer | AGT-021 |
| QA Agent | AGT-006 |
| Security Agent | AGT-011 |
| DevOps Agent | AGT-008 |
| Knowledge Manager | no AGT id |
| Optimization Agent | AGT-017 |
| Documentation Agent | AGT-018 |
| Business Analyst | AGT-009 |

The other 16 AGT ids are kept as `registered`. They are known but not configured, and they cannot be activated
until they have a definition.

**Overrides.** `.agentforge/agents/<id>.toml` overrides fields of a built-in role or adds a new role. Enable and
disable state is kept in `.agentforge/agents-state.json`.

**Selection.** `select(capabilities)` picks the fewest active agents that cover the request. Agents are never all
invoked. The data-sharing rule (2A.3) applies to every agent, and an agent never widens it.

## Collaboration (`collab.py`)
A collaboration is a DAG of `CollabTask`s, run through an injected executor (M1 runner or M2 ask). It provides
sequential delegation, opt-in parallelism (`Limits.parallel`), structured handoffs to dependents, and result
consolidation.

Enforced limits and checks:
- `max_depth`, `max_agents`, `max_retries` and `max_calls`;
- dependency cycles and recursive delegation (same agent and objective in the chain);
- write permissions;
- conflicts: independent tasks with overlapping writes are refused up front, and writes that collide at run time
  are escalated;
- no self-approval: a review needs a different agent and, when providers are known, a different provider;
- a review that does not approve blocks everything that depends on it;
- data sharing per provider class.

Debate and speculative parallel runs are not provided.
