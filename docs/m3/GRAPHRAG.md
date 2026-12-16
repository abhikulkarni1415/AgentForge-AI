# GraphRAG and hybrid retrieval

Module: `graphrag.py`. CLI: `agentforge graph query "<question>"`. MCP: `agentforge_graph_query`. In the M2 `ask`
pipeline it is the `graph` stage, enabled by `[m3] enabled = true`.

**Query planning.** A keyword classifier picks an intent, and the intent sets which edges are followed and in which
direction. "dependents" also carries the result outward to endpoints that a dependent handler EXPOSES.

| Intent | Example | Edges (direction) |
|---|---|---|
| tests | "Which tests cover BR-1?" | VALIDATES (in) |
| dependents | "What depends on fetch_orders?" | IMPORTS, CALLS, DEPENDS_ON, QUERIES, EXTENDS, REFERENCES (in) |
| implements | "Where is discount defined?" | IMPLEMENTS, DEFINES, EXPOSES, CONTAINS (in) |
| changes | "What changed recently in pricing.py?" | MODIFIES, FIXES (in) |
| repositories | "Which repositories depend on /api/checkout?" | DEPENDS_ON, CONTAINS (in) |
| general | anything else | CALLS, IMPORTS, VALIDATES, IMPLEMENTS, DEFINES, EXPOSES (both) |

**Entity resolution.** File names, endpoint paths, requirement and rule ids, and identifiers are looked up by exact
name or key. File names also match on a path suffix. Only namespaces the caller authorized are searched.

**Bounded traversal.** Breadth-first, with `[m3] max_depth` (default 2) and `max_nodes` (default 40). Hypothesis
edges are never followed.

**Ranking.** Items are ranked by depth, then status (decision > verified > inferred), then the product of edge
confidences. Graph evidence ranks above lexical hits. Results are capped at `max_items` (default 20).

**Hybrid merge.** The result also includes M2 lexical and symbol hits and project memory, which is filtered by the
2A.3 data-sharing rule. Duplicates are removed by file and line.

**Freshness.** A source file that changed on disk since extraction is listed under `stale`, and its items are
dropped.

**Fallback.** If no entity resolves, the graph is empty, or the graph raises an error, the M2 retrieval result alone
is returned (`fallback = true`). `ask` then behaves exactly like M2.

**Output.** Each item is a citation: type, name, file:line, status, and the edge path. Inferred hops are marked `?`.
The rendered block always starts with the untrusted-data notice. In `ask`, graph evidence passes `_authorized` like
any repository snippet, so it is withheld from third-party or paid providers unless the project allows it.
