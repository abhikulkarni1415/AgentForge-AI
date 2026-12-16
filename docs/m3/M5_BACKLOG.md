# M5 optimization backlog

The owner decided on 2026-12-16 that deep token optimization belongs to M5. M3 did no token work. The M2 gaps are in
[../m2/POST_M4_BACKLOG.md](../m2/POST_M4_BACKLOG.md), and all of them are still open. M3 adds these:

| Opportunity | Evidence | Next step |
|---|---|---|
| Measure live token effect of graph evidence in `ask` | Not measured: no live calls in M3 | Run arms with and without `[m3] graph` on the same tasks, within an approved call budget |
| Graph context budget per intent | `graph_chars` is a single default (2,500) | Tune it per intent from measured outcomes |
| Precise non-Python symbols (Tree-sitter) | JS/TS/Go/Java analysis is `partial`; name-based calls are ambiguous (`allowed` example in EVALUATION.md) | Optional Tree-sitter adapter, measured against these fixtures and a large repository |
| Type-aware call resolution (LSP/Serena) | Same-name ambiguity | Evaluate after Tree-sitter |
| Semantic retrieval (sqlite-vec plus embeddings) | Not needed by the evaluation tasks | Only with an approved embedding provider and data-sharing review |
| Relink cost on large repositories | `_mentioning` scans file facts when files are added or removed | Keep a reverse index of unresolved names |
| Skill and handoff compression | Skills render up to 1,500 characters each | Measure first |
