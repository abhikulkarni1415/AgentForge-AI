# M4 handoff (from Nexora M3)

Do not create the M4 branch until the owner approves the exact stable M3 commit.

## What M4 can rely on
- `graph.KnowledgeGraph`: a versioned SQLite graph with status levels (verified, inferred, hypothesis, decision)
  and history.
- `graphrag.HybridRetriever` and `impact.analyze`, which give evidence-backed context and change impact.
- `workflow.WorkflowEngine`: checkpoints, approvals (protected steps can't run without one), resume and cancel.
- `collab.Collaboration`: bounded DAG, independent review, and no self-approval.
- `connectors.ConnectorHub`: one gate for every external read or write, with approvals, audit and redaction.
- `plugins.DomainPlugin`: the contract for non-software domains.

## Open items carried into M4
1. Windows verification of the stable M3 commit, if it is not already recorded.
2. A cross-vendor (Codex) review of `8032a1f..<stable M3>`. Needs approval for one live call.
3. Live provider runs that use graph evidence (needs a budget approval).
4. Merging PR 5 (M2) and then M3. These merges are the owner's.
5. The optimization backlog: [m3/M5_BACKLOG.md](m3/M5_BACKLOG.md) and [m2/POST_M4_BACKLOG.md](m2/POST_M4_BACKLOG.md).

## Rules that stay
The core stays stdlib only. Never use paid fallback without `allow_paid`. No self-approval. Connector output is
untrusted. External mutations need approval. Unknown usage stays `None`. Merging stays with a human.
