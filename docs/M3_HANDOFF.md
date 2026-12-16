# M3 status (Knowledge Core)

M3 adds a stdlib-only knowledge core to Nexora on `feature/nexora-m3-knowledge-core`. It covers the knowledge
graph, GraphRAG, impact analysis, cross-repo intelligence, the agent registry, bounded collaboration, skills,
workflows, connectors, domain plugins and the knowledge lifecycle. It is based on the approved M2 `8032a1f`.
Start with [m3/ARCHITECTURE.md](m3/ARCHITECTURE.md) and the gate in [m3/M3_ACCEPTANCE.md](m3/M3_ACCEPTANCE.md).

- Approved M1: `c5e2089`. Approved M2: `8032a1f` (PR 5 still open and unmerged).
- M3 candidate: head of `feature/nexora-m3-knowledge-core`. The stable M3 commit still needs the owner's approval.
- Tests: 324 passed on Linux (Python 3.11 and 3.13), and ruff is clean. Windows results are in the final report.
- Deferred: token optimization ([m3/M5_BACKLOG.md](m3/M5_BACKLOG.md)), live evaluation with graph context,
  and a cross-vendor review.
- Install and rollback: [m3/WINDOWS_GUIDE.md](m3/WINDOWS_GUIDE.md).

The M2 to M3 handoff that this file held before is in git history (`8032a1f:docs/M3_HANDOFF.md`).
