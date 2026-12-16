# Knowledge graph: schema, extraction and incremental updates

Modules: `graph.py` (storage), `graph_extract.py` (extraction). Storage: `.agentforge/graph.sqlite3`. It is derived
data: `agentforge graph rebuild` recreates it. Owner decisions and manual facts are the exception, and
`agentforge knowledge backup` keeps them.

## Schema (version 1)
- `nodes(id, ns, type, key, name, source, version, method, status, confidence, sensitivity, created, updated, invalid, attrs)`
- `edges(id, ns, type, src, dst, ...same provenance columns...)`
- `file_state(ns, path, blob)`: what was extracted, for incremental updates
- `history(at, ns, kind, ref, action, detail)`: version tracking
- `meta`: schema version, parser version and last update per namespace

**Identity.** The node id is `sha1(ns|type|key)`. The edge id is `sha1(ns|type|src|dst|origin)`. Both are stable
across re-extraction.

**Namespaces.** `<project>/<repo>` holds repository facts. `<project>/<repo>@<hash>` is a task worktree. `<project>`
holds project-level links. A repository edge cannot leave its namespace. A project edge may join only repositories
of its own project.

**Node types.** project, repository, module, file, symbol, function, class, interface, api_endpoint, db_table,
db_column, migration, configuration, external_service, business_rule, requirement, bug, test, commit,
architecture_decision, agent, skill, workflow, document, domain_entity. Plugins add `<plugin>.<type>`.

**Edge types.** CONTAINS, DEFINES, IMPORTS, CALLS, REFERENCES, DEPENDS_ON, IMPLEMENTS, EXTENDS, EXPOSES, QUERIES,
MODIFIES, AFFECTS, VALIDATES, FIXES, EXECUTES, DOCUMENTS, SUPERSEDES, RELATED_TO. Plugins add UPPER_CASE types.

**Status.** Every record has one of four statuses:
- `verified`: `ast` definitions, resolved static imports, git facts.
- `inferred`: line-pattern definitions, name-based calls, HTTP path matches, SQL mentions, test links, doc mentions.
- `hypothesis`: model or unverified claims.
- `decision`: approved by the owner.

A weaker claim never overwrites a `verified` or `decision` record. It is stored as a separate hypothesis with
`claims_about`.

## Extraction (deterministic)
The extractor reads only what the M2 index marked `ok`, and only while the file's blob still matches the index. This
means secrets, excluded paths, binaries and symlinks are never extracted.

| Source | Produces |
|---|---|
| index symbols | function, class, test nodes; DEFINES |
| Python `ast` | IMPORTS (absolute and relative), CALLS (by name, inferred), EXTENDS |
| JS/TS imports | IMPORTS between files (relative specifiers) |
| route decorators and `app.get(...)` | api_endpoint; EXPOSES from the file and the handler |
| HTTP client calls (`fetch`, `axios`, `requests`, ...) | DEPENDS_ON from the calling function to the endpoint |
| `.sql` and migration folders | db_table, db_column, migration; MODIFIES |
| SQL text in code, `__tablename__` | QUERIES from the enclosing function (inferred) |
| config files (toml/json/yaml/ini) | configuration with top-level keys |
| docs (.md/.rst/.txt) | document or architecture_decision; DOCUMENTS for `code` mentions |
| `REQ-n`, `FR-n`, `US-n`, `BR-n` ids | requirement and business_rule nodes; IMPLEMENTS and VALIDATES links |
| `git log` (last 30 commits) | commit; MODIFIES; FIXES for "fix #12" or "fixes ABC-7" |

## Incremental updates
1. `index.update` runs first. It detects additions, modifications, deletions, renames, dirty working-tree changes
   and branch switches.
2. Files whose blob differs from `file_state` are re-extracted. Removed files are dropped.
3. Dependency-aware relinking covers three groups of files:
   - files with link edges into a changed file;
   - files whose stored references mention a module or symbol that an added or removed file provides;
   - commit MODIFIES edges for re-extracted files, restored from the commit records.
4. A parser-version or schema-version change clears the namespace and rebuilds it.
5. If the graph file is corrupted, it is moved aside as `*.corrupt-<time>` and rebuilt. Owner decisions are then
   restored from the backup.

## Optional integrations
None of these is adopted in M3, because the core stays standard-library only and the native extractor met every
evaluation task. Licences below are from upstream project pages and were **not re-verified in this session**.
Re-check the licence, Windows support and maintenance before adopting any of them.

| Integration | Benefit | Concern | Recommendation |
|---|---|---|---|
| Tree-sitter (py-tree-sitter) | Precise non-Python symbols (today `partial`) | Native wheels per platform; grammar packaging | First candidate for M4/M5, behind an optional adapter |
| LSP / Serena | Precise references across languages | Runs a server process per language; much heavier | Evaluate after Tree-sitter |
| NetworkX | Graph algorithms | Not needed: bounded SQL traversal is enough | Not needed |
| Neo4j | Graph database at scale | Separate server; licence terms differ between editions | Not needed for one-owner scale |
| ripgrep | Faster text search | SQLite FTS5 already serves search | Optional speed-up only |
| sqlite-vec, pgvector, Qdrant, embeddings | Semantic retrieval | Embedding provider and data-sharing approval needed; core must not require them | Deferred (M5 backlog) |

Sources (unverified): [tree-sitter on PyPI](https://pypi.org/project/tree-sitter),
[Serena](https://github.com/oraios/serena), [Neo4j licensing](https://neo4j.com/licensing/),
[ripgrep](https://github.com/BurntSushi/ripgrep), [sqlite-vec on PyPI](https://pypi.org/project/sqlite-vec/0.1.7/).
