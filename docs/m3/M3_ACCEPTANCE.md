# M3 acceptance checklist

The candidate is the head of `feature/nexora-m3-knowledge-core`. Base is M2 `8032a1f` (approved 2026-12-16) on top
of M1 `c5e2089`.

| Mandatory capability (spec §21) | Status | Evidence |
|---|---|---|
| Approved M1 and M2 foundation | Met | Based on `8032a1f`; 283 inherited tests pass |
| Versioned knowledge graph | Met | `graph.py`, schema v1, history table; [KNOWLEDGE_GRAPH.md](KNOWLEDGE_GRAPH.md) |
| Incremental graph updates | Met | add, modify, delete, rename, dirty tree, branch switch, worktrees, dependency-aware relink |
| GraphRAG / hybrid retrieval | Met | `graphrag.py`; retrieval 8/8 on fixtures |
| Evidence-backed dependency analysis | Met | `impact.py`; every affected item has an edge path |
| Cross-repository intelligence | Met | `crossrepo.py`; backend→mobile/admin scenario |
| Configurable agent registry | Met | `agents.py`; 12 active roles, 28 AGT ids preserved |
| Bounded multi-agent collaboration | Met | `collab.py`; depth, agents, retries, budget, loops, conflicts, no self-approval |
| Versioned skill engine | Met | `skill_engine.py`; 10 skills, composition, untrusted imports |
| Workflow orchestration | Met | `workflow.py`; 8 workflows plus research-brief, approvals, checkpoints, resume |
| Connector SDK and reference integrations | Met | `connectors.py`; git, local-docs, rss, MCP descriptors |
| Domain plugin contract | Met | `plugins.py`; software plus research reference |
| Knowledge lifecycle | Met | `knowledge.py`; freshness, provenance, duplicates, conflicts, expiry, re-verify, export, delete, recover |
| Security and permission enforcement | Met | [SECURITY_PRIVACY.md](SECURITY_PRIVACY.md) |
| Checkpoint and recovery compatibility | Met | Workflow checkpoints; graph corruption recovery; M2 checkpoints unchanged |
| Verified regression results | Linux met; Windows: see below | 324 passed on Python 3.11 and 3.13 |
| Independent review | Partly met | Claude reviewer: 13 findings, all fixed. A cross-vendor (Codex) review is still open |
| Exact stable runtime identity | Met | `agentforge runtime` reports the commit and milestones; to be approved by the owner |

## Windows verification
Pending. It runs on the owner's PC through Remote Control (see the final report in the project thread).

## Unverified or deferred
- Live provider behaviour with graph context.
- Non-Python symbol precision (`partial`).
- Optional integrations (Tree-sitter, LSP, vector stores).
- Token efficiency (M5).
- External connectors beyond the reference set.

## Owner decisions needed
1. Approve the exact stable M3 commit.
2. Whether to run one Codex review of `8032a1f..<stable>` (one live call).
3. Merge order: PR 5 (M2) first, then M3.
