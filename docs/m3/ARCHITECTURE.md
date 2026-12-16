# Nexora M3 architecture: knowledge core, collaboration and extensibility

Branch `feature/nexora-m3-knowledge-core`, based on the stable M2 commit `8032a1f` that the owner approved on 2026-12-16
(M1 base `c5e2089`). Standard library only at runtime. Deep token optimization is deferred to M5
([M5_BACKLOG.md](M5_BACKLOG.md)).

## Phase 0: verified baseline (2026-12-16)
| Item | Evidence |
|---|---|
| Approved M2 commit | `8032a1f` (head of `feature/nexora-m2-intelligent-core`, PR 5 open, not merged) |
| M2 regression at `8032a1f` | Linux: 283 passed, ruff check and format clean (re-run in this phase); Windows: 281 passed and 1 skipped (M2 report) |
| Independent review of M2 | Codex review: 15 findings, all fixed in `768e472`. The second review of those fixes (1 Codex call) was cancelled by the owner, so it remains a known M2 gap |
| Existing graph, workflow or connector code | None. M2 has `symbols`/`refs` index tables, a skill folder contract and a connector contract with no implementations |
| Branches | `main`, `feature/nexora-m1-stable-core`, `feature/nexora-m2-intelligent-core`, legacy `kernel-*`. `feature/nexora-m3-knowledge-core` was created at `8032a1f` |

## Module reuse matrix
| M3 capability | Reused from M1/M2 | New module |
|---|---|---|
| Knowledge graph | SQLite, `index.blob_hash`, state folder | `graph.py` |
| Extraction | `Index` file list, exclusion/secret/symlink rules, `symbols` table, `workspace.git` | `graph_extract.py` |
| GraphRAG | `index.retrieve` (lexical/symbol), `Memory.recall`, untrusted framing | `graphrag.py` |
| Impact analysis | graph | `impact.py` |
| Cross-repository | `[repos.*]` workspace config, `MultiSpec`/`WorkspaceRunner` for execution | `crossrepo.py` |
| Agents | `sensitivity.allowed` (2A.3), AGT registry from the AgentForge knowledge file | `agents.py` |
| Collaboration | `structured_handoff.Handoff`, data-sharing rule | `collab.py` |
| Skills | M2 `skills.parse_skill` (front matter stays compatible) | `skill_engine.py` |
| Workflows | atomic checkpoint pattern from `lifecycle` | `workflow.py` |
| Connectors | M2 connector contract (`name`, `describe`, `fetch`), `gates.SECRET_PATTERNS` | `connectors.py` |
| Plugins | agents, skills, workflows | `plugins.py` |
| Knowledge lifecycle | `Memory` kinds and records | `knowledge.py` |
| Request flow | `Pipeline.ask`, `_authorized`, `routing_policy.signals` | `m3.py`, `cli_m3.py`, `m3_eval.py` |

## Architecture
```
            CLI (cli.py, cli_m2.py, cli_m3.py)        MCP (mcp_server.py: + graph_query, impact)
                              |                                   |
        m3.plan_request (steps 1-10) ---- Pipeline.ask (M2; + graph stage when [m3] enabled)
          |        |         |          |            |
     graphrag   impact   skill_engine  workflow   agents/collab ----> M1 Runner / M2 ask (execution)
          |        |                      |              |
        graph <- graph_extract <- index (M2)          connectors (hub, audit, approvals)
          |                                              |
      knowledge (lifecycle)                          plugins (software, research)
```
Thin kernel: M3 modules only read the M1/M2 contracts. They never execute providers themselves. Agent and
workflow execution go through an injected executor, which in production is `agentforge run` or `ask`.

## Mandatory and optional scope
Mandatory, all implemented: versioned graph, incremental updates, hybrid GraphRAG, evidence-backed impact,
cross-repository intelligence, agent registry, bounded collaboration, versioned skills, workflows, connector SDK
with a reference set, plugin contract, knowledge lifecycle, security enforcement, checkpoint and recovery,
regression, independent review, and runtime identity.

Optional, evaluated but not adopted (the stdlib-only rule applies): Tree-sitter, LSP/Serena, NetworkX, Neo4j,
ripgrep, vector stores, and embeddings. See [KNOWLEDGE_GRAPH.md](KNOWLEDGE_GRAPH.md#optional-integrations).

## Dependency assessment
There are no new runtime dependencies. Test-only tools are unchanged (pytest, ruff). RSS uses `urllib` and `xml.etree`
with DTDs and entities refused, a size cap, and redirects checked against the host allow-list.

## Implementation sequence (as executed)
| Phase | Commit |
|---|---|
| 2-6 graph, extraction, GraphRAG, impact, cross-repo | `5ff09e0` |
| 7-10 agents, collaboration, skills, workflows | `7862c5c` |
| 11-13 connectors, plugins, lifecycle | `b7c8f48` |
| 14 pipeline, CLI, MCP | `f36c680` |
| 15-16 security tests, evaluation | `69e71e9` |
| Independent-review fixes | `7741cf2` |

## Resources used
All work ran in one cloud session, with no model-provider calls from Nexora. One independent review was done by a
separate Claude reviewer session. Graph build on this repository (128 files): 1.3 s for a full build and 0.03 s
for an incremental update with no changes (Linux).
