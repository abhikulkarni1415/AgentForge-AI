# Dependency and impact analysis guide

Module: `impact.py`. CLI: `agentforge impact <target> [--change "..."] [--json]`. MCP: `agentforge_impact`.

**Target.** A symbol name, `path::Qualified.name`, a file path, an endpoint path or a table name.

**Walk.** The walk goes backwards along dependency edges (CALLS, IMPORTS, DEPENDS_ON, QUERIES, EXTENDS, REFERENCES,
VALIDATES, IMPLEMENTS, DOCUMENTS) and forwards along EXPOSES. A changed file affects its symbols. A changed symbol
affects its file and module, but those containers are followed only to their importers. Defaults: depth 4, at most
200 nodes. Cross-repository contract links (project namespace) are followed when several repositories are
authorized.

**Report** (`to_markdown()` / `to_dict()`):
- proposed change and resolved targets;
- affected entities, each with its category (code, api, database, configuration, test, documentation,
  requirement, external) and the edge path that proves it;
- files to inspect and targeted tests;
- repositories involved;
- risks: API consumers, schema changes, security-sensitive paths, cross-repository changes, no tests, inferred paths;
- unknowns: unresolved targets, files with `partial` or `none` symbol analysis, and the fixed statement that static
  analysis cannot see dynamic dependencies;
- required approvals: owner merge plus the full regression gate, and, where relevant, per-repository write
  authorization, security review and schema migration approval.

Targeted tests are the tests to run first. They never replace the full regression gate.
