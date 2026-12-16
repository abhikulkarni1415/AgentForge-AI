# Post-M4 refinement backlog (deferred by the owner, 2026-12-16)

Token optimization and the efficiency targets are deferred until after M3 and M4. Evidence stays in
[EVALUATION.md](EVALUATION.md) (offline eval, Windows offline eval, live arms B/D/G) and in the owner's
`D:\ai_kernal\m2-windows-results.md`.

| Gap | Evidence | Next step after M4 |
|---|---|---|
| No token saving on the Claude CLI (B 1026, cold G ~1062 tokens per verified task) | live arms, EVALUATION.md | Measure where CLI tokens go (provider cache reads dominate); test smaller retrieval budgets per task class |
| 15% target, 5-point quality margin and 100-task break-even not evaluated | thresholds in EVALUATION.md | Re-run arms B-G with a fresh call budget once workloads are stable |
| API adapters (FreeLLMAPI) never measured live | provider table in M2_ACCEPTANCE.md | Run public-prompt arms on FreeLLMAPI |
| Arm G result contaminated by cache warmed in an invalid run | EVALUATION.md | Always clear the analysis cache between arms (`memory cache-clear`) |
| Break-even not computable (development tokens unknown) | EVALUATION.md | Record M3/M4 development usage in the ledger |
| Semantic cache, model-assisted compression, Tree-sitter/LSP analysis | ARCHITECTURE.md | Evaluate after M4 |
