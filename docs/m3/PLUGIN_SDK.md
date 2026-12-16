# Domain plugin SDK

Module: `plugins.py`. CLI: `agentforge plugins list|validate`.

## `DomainPlugin` fields
- id, name, version, and the core version range (`core`);
- `entity_types`, namespaced as `<plugin>.<type>`;
- `relation_types`, in UPPER_CASE;
- skills, agents, workflows and connectors;
- `validation_rules` and `permissions` (read, write, network, graph-write, connector-read, connector-write);
- `resources`.

## `validate_plugin` checks
- the id format, semantic version and core compatibility;
- namespaced entity types and UPPER_CASE relation types, so a plugin cannot redefine a core type;
- known permissions;
- that every workflow validates against core and plugin agents and skills;
- that required connectors are registered;
- that a connector permission is declared when connectors are used.

The graph accepts plugin types only when the plugin is loaded (`KnowledgeGraph.for_config(cfg, plugins=[...])`).

## Reference plugins
**`software`** is the primary domain. It uses the core graph types and the built-in agents, skills and workflows.

**`research`** is the non-software reference:
- types: `research.source`, `research.claim`, `research.topic`;
- relations: `CITES`, `SUPPORTS`;
- one deterministic workflow, `research-brief`: collect through `local-docs`, extract claims with figures or
  dates, check that every claim cites a source line, and write a brief.

Lines that look like injected instructions are flagged in the brief and never followed. Run it with
`agentforge workflow run research-brief --inputs '{"query": ""}'`.
