# M5 deep refinement backlog (consolidated after M4)

This consolidates [../m2/POST_M4_BACKLOG.md](../m2/POST_M4_BACKLOG.md) and [../m3/M5_BACKLOG.md](../m3/M5_BACKLOG.md)
with what M4 adds. Every "expected benefit" is a hypothesis to test. Nothing here starts without owner approval, and
no M5 branch exists.

Priority: P1 = blocks trustworthy measurement, P2 = likely high value, P3 = later.

| # | Area | Existing evidence | Module | Current behaviour / limit | Investigation | Expected benefit (hypothesis) | Dependencies | Risk | Benchmark method | P |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Actual token consumption | M2 live arms: B 1026 vs cold G ~1062 tokens per verified task (Claude CLI) | ledger, pipeline | No CLI saving measured; API adapters never measured live | Split CLI tokens by source (cache reads, tool loop, prompt) | Find where tokens go before optimizing | approved call budget | spending budget on noise | same tasks, arms B-G, cache cleared between arms | P1 |
| 2 | Learning evidence volume | M4 eval is synthetic | experience | Real projects have few verified experiences | Run `learn sync` on real projects; count eligible rows per task class | Know when recommendations can leave fallback | owner projects | slow to accumulate | eligible rows per class per week | P1 |
| 3 | Model routing accuracy | `recommend_provider` (Wilson, min 5) | adaptive_routing | Conservative; ordering is per provider, not per model | Shadow-log recommendations vs outcomes for N weeks | Better first choice, fewer escalations | #2 | wrong provider for private data (guarded by route) | shadow agreement and verified success | P2 |
| 4 | Reasoning allocation | `recommend_effort` | adaptive_routing | Needs 5 outcomes per level | Compare levels on fixed tasks | Lower effort where not worse | budget | quality drop | held-out replay + live arms | P2 |
| 5 | M1 execution overhead and provider startup | performance-audit.md | runner, adapters | Cold CLI start per call | Measure startup vs work time | Lower latency | none | adapter changes | time-to-first-output per provider | P2 |
| 6 | Persistent session efficiency | baseline-results-2026-12-15 (Phase 4 deprioritized) | adapters | Resume used for retries only | Evaluate session reuse for multi-step tasks | Fewer re-sent tokens | provider support | session leakage across tasks | tokens per task with and without reuse | P3 |
| 7 | Context assembly | M2 offline eval: median 53.6% est. reduction, recall 1.0 | context, index | Estimates, not provider-measured | Per-intent budgets from M4 `recommend_budget` | Smaller prompts at equal success | #1, #2 | missing evidence | recall + verified success at budgets | P2 |
| 8 | Compaction effectiveness and anti-thrashing | lifecycle thrashing detection; RC compaction_thrash on owner PC | lifecycle | Detects and checkpoints; no tuning | Tune thresholds with real traces | Fewer thrash events | traces | lost context | thrash events per long task | P2 |
| 9 | Indexing performance | M3 graph: 1.3 s full / 0.03 s incremental (128 files) | index, graph_extract | Unknown on large repos | Benchmark 10k-file repo | Scales | large fixture | none | wall time, DB size | P2 |
| 10 | Graph traversal and GraphRAG | `graph_chars` single default 2,500 | graphrag | Name-based calls ambiguous (JS/TS partial) | Tree-sitter adapter (optional), per-intent budgets | Better precision | optional dep approval | dependency footprint | M3 fixtures + large repo | P2 |
| 11 | Relink cost on large repos | `_mentioning` scans file facts | graph_extract | O(files) on add/remove | Reverse index of unresolved names | Faster updates | none | correctness | incremental update time | P3 |
| 12 | Memory quality and storage | memory trust levels | memory | No dedupe across sessions | Measure duplicate and stale rates | Cleaner recall | none | dropping facts | stale/duplicate ratio | P3 |
| 13 | Cache correctness and hit rates | Arm G contaminated by warm cache | cache | Hit rate not tracked per intent | Clear between arms; per-intent stats | Valid measurements | none | stale answers | hit rate, invalidation errors | P1 |
| 14 | Agent delegation overhead | collab bounds | collab | No cost tracking per delegation | Record delegations as experience | Know when delegation pays | #2 | none | verified success vs calls | P3 |
| 15 | Workflow execution efficiency | workflow_learning analysis | workflow | Sequential by default | Measure approval waits and retries on real runs | Shorter cycle time | real runs | removing safety (guarded) | median run time, approval wait | P3 |
| 16 | Connector latency | connector audit | connectors | No latency stats | Add timings to audit | Spot slow sources | none | none | p50/p95 per connector | P3 |
| 17 | Learning overhead | m4-eval 0.12 s; `eligible()` reads feedback per row | experience | N+1 feedback queries | Join feedback in one query; index | Faster at 10k+ rows | none | none | time for profiles at 1k/10k/100k rows | P2 |
| 18 | Database performance | single SQLite file, WAL | ledger | M4 tables share the ledger file | Measure size growth and vacuum policy | Stable disk use | none | migration | DB size per 1k tasks | P3 |
| 19 | CPU, RAM, disk | not measured systematically | all | — | Profile `ask`, `graph update`, `learn sync` | Baselines | none | none | psutil-free stdlib timing + file sizes | P3 |
| 20 | Technical debt and duplicate abstractions | M2 `skills.py` and M3 `skill_engine.py`; `benchmark.routing_history` and M4 profiles | several | Two skill and two history paths | Consolidate behind one interface | Less code | owner approval (interface change) | compatibility | tests unchanged | P3 |
| 21 | Dependency footprint | stdlib only | all | — | Keep; evaluate optional extras only with evidence | — | owner approval | — | — | P3 |
| 22 | Security hardening | Claude reviews M2/M3/M4; Codex review of M3/M4 open | all | Cross-vendor review missing | Run Codex review (1 call each) | Independent findings | call approval | none | findings fixed | P1 |
| 23 | Cross-platform reliability | M2 Windows 281/1 skip; M3/M4 Windows pending | all | Windows not yet run for M3/M4 | Run suite and evals on Windows | Confidence | owner PC | RC compaction thrash (keep steps small) | pass counts | P1 |
| 24 | Experience capture automation | `learn sync` is manual or scheduled | experience, cli | `run` doesn't record automatically | Hook `run`/`ask` end to record when learning is on | Fewer gaps | none | double recording (guarded by unique key) | rows vs tasks | P2 |
