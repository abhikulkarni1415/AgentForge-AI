# M3 handoff (from Nexora M2)

Status: M2 functionally complete on `feature/nexora-m2-intelligent-core`; acceptance is functional (owner decision
2026-12-16: token optimization deferred to after M4, see [m2/POST_M4_BACKLOG.md](m2/POST_M4_BACKLOG.md)). See
[m2/M2_ACCEPTANCE.md](m2/M2_ACCEPTANCE.md). Do not start M3 until the owner approves the exact stable M2 commit.

## Commits
- Approved M1: `c5e2089` (code-identical to `192f92c`).
- M2 candidate: head of `feature/nexora-m2-intelligent-core` (commit list in [m2/ARCHITECTURE.md](m2/ARCHITECTURE.md)).
  Stable M2 commit: to be approved by the owner.

## Stable runtime installation (PowerShell)
```powershell
cd D:\ai_kernal\AgentForge-AI
git fetch origin feature/nexora-m2-intelligent-core
git worktree add --detach D:\ai_kernal\nexora-m2-stable <approved-sha>
cd D:\ai_kernal\nexora-m2-stable
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install .
.venv\Scripts\python -m agentforge runtime
```

## Verified capabilities (tests; live where stated)
Registry, routing with data-sharing enforcement, budgets, ledger v4, index/retrieval, context budget and 10A
controller, checkpoints, memory, analysis cache, structured handoff, skills, `ask` pipeline, evaluation harness.
Linux 283 and Windows 281 (+1 skipped) tests pass. Live: Claude ran M2 `ask` in evaluation arms B/D/G (before the
review fixes); Codex ran the independent review. agy unattended use and FreeLLMAPI remain unverified live; `ask`
refuses agy because it cannot enforce read-only.

## Supported models and provider interfaces
Claude (`--model`, `--effort`; no discovery), Codex (`codex debug models`, experimental), agy (`agy models`,
unattended use unverified), FreeLLMAPI/OpenAI-compatible (`/v1/models`, unverified live). See
[m2/REGISTRY.md](m2/REGISTRY.md) and [PROVIDERS.md](PROVIDERS.md).

## Benchmark evidence and savings
Offline: median 54% (Linux) / 49% (Windows) estimated context reduction, recall 1.0. Live on the Claude CLI: no token
saving (B 1026, cold G ~1062 tokens per verified task). Deferred to the post-M4 backlog by the owner.

## Known limitations
Independent review of the review fixes pending (1 Codex call, needs approval); native compaction signals unverified live;
non-Python symbol analysis is `partial`; semantic cache and model-assisted compression deferred; Claude internal
context remains opaque.

## Reusable contracts for M3
- `Registry` / `ModelRecord` (lifecycle, data class), `routing_policy.route()` / `escalate()`.
- `Index` (+ `retrieve`, `Hit` provenance) — the natural seed for the M3 knowledge graph (symbols, refs tables).
- `context.compose()` with protected kinds and `EvidenceStore`; `lifecycle.Lifecycle` and checkpoint API.
- `Memory` kinds and promotion rule; `AnalysisCache` key/validation rule.
- `structured_handoff.Handoff`; skills folder contract and the connector contract (`name`, `describe`, `fetch`).
- `Pipeline.ask()` stage switches under `[m2]`.

## Security requirements to keep
2A.3 data-sharing before any preference; no paid use without `allow_paid`; memory/repo text is data; facts need
test/tool/user evidence; side effects never cached; checkpoints before any reset; never clear provider sessions or
switch providers without approval; standard-library runtime.

## M3 extension points
Knowledge graph over `symbols`/`refs` (+ Tree-sitter adapter), cross-repo index, semantic retrieval with validation,
connectors, M4 self-improvement hooks via evaluation arms.

## Rollback
Keep `D:\ai_kernal\nexora-m1-stable` (pinned M1). To roll back a project: `[m2] enabled = false`, or use the M1
runtime path. The ledger is forward-compatible: M1 ignores the new tables and nullable columns.
