# AgentForge Kernel documentation

This folder holds the design, usage and acceptance documents for the AgentForge Kernel and the Nexora
milestones built on it. Start with the project [README](../README.md) for installation and the quick start.
Each milestone has its own folder; the top-level files cover the Kernel (M1) and the milestone handoffs.

## Start here

| If you want to | Read |
| --- | --- |
| Use the Kernel from the Claude Code or Codex chat | [MCP.md](MCP.md) |
| See what each provider supports, and its caveats | [PROVIDERS.md](PROVIDERS.md) |
| Understand what the Kernel enforces and how to recover | [SECURITY.md](SECURITY.md) |
| Install on Windows | [m3/WINDOWS_GUIDE.md](m3/WINDOWS_GUIDE.md), [m4/WINDOWS_GUIDE.md](m4/WINDOWS_GUIDE.md) |
| Use the VS Code extension | [../vscode-extension/README.md](../vscode-extension/README.md) |

## Kernel (M1)

- [BENCHMARK.md](BENCHMARK.md): M1 post-benchmark
- [M1_ACCEPTANCE.md](M1_ACCEPTANCE.md): M1 acceptance checklist
- [REBRANDING.md](REBRANDING.md): rebranding plan, AgentForge Kernel to Nexora AI (nothing renamed yet)

## Milestone handoffs and status

- [M2_HANDOFF.md](M2_HANDOFF.md): what M2 starts from
- [M3_HANDOFF.md](M3_HANDOFF.md): M3 status (knowledge core)
- [M4_HANDOFF.md](M4_HANDOFF.md): M4 status (adaptive intelligence and controlled evolution)

## Nexora M2: intelligent core ([m2/](m2/))

- [ARCHITECTURE.md](m2/ARCHITECTURE.md): M2 architecture (start here)
- [REGISTRY.md](m2/REGISTRY.md): provider and model registry
- [ROUTING.md](m2/ROUTING.md): routing and reasoning policy
- [BENCHMARK_BUDGET.md](m2/BENCHMARK_BUDGET.md): benchmark and budget engine
- [INDEX_RETRIEVAL.md](m2/INDEX_RETRIEVAL.md): local retrieval and incremental index
- [CONTEXT_ENGINE.md](m2/CONTEXT_ENGINE.md): context budget, compression, compaction and anti-thrashing
- [MEMORY_CACHE_HANDOFF.md](m2/MEMORY_CACHE_HANDOFF.md): memory, analysis cache, structured handoff and skills
- [PIPELINE_BOOTSTRAP.md](m2/PIPELINE_BOOTSTRAP.md): request pipeline and bootstrap usage guide
- [EVALUATION.md](m2/EVALUATION.md): benchmark, ablation and break-even report
- [SECURITY_REGRESSION.md](m2/SECURITY_REGRESSION.md): security, privacy and regression report
- [M2_ACCEPTANCE.md](m2/M2_ACCEPTANCE.md): functional acceptance report
- [POST_M4_BACKLOG.md](m2/POST_M4_BACKLOG.md): post-M4 refinement backlog
- Data files: [bench-scenarios.toml](m2/bench-scenarios.toml), [eval-tasks.toml](m2/eval-tasks.toml),
  [incident-3x3.json](m2/incident-3x3.json)

## Nexora M3: knowledge core ([m3/](m3/))

- [ARCHITECTURE.md](m3/ARCHITECTURE.md): M3 architecture (start here)
- [KNOWLEDGE_GRAPH.md](m3/KNOWLEDGE_GRAPH.md): knowledge graph schema, extraction and incremental updates
- [GRAPHRAG.md](m3/GRAPHRAG.md): GraphRAG and hybrid retrieval
- [IMPACT_ANALYSIS.md](m3/IMPACT_ANALYSIS.md): dependency and impact analysis guide
- [CROSS_REPO.md](m3/CROSS_REPO.md): cross-repository architecture
- [AGENT_REGISTRY.md](m3/AGENT_REGISTRY.md): agent registry specification
- [SKILL_SDK.md](m3/SKILL_SDK.md), [WORKFLOW_SDK.md](m3/WORKFLOW_SDK.md), [CONNECTOR_SDK.md](m3/CONNECTOR_SDK.md),
  [PLUGIN_SDK.md](m3/PLUGIN_SDK.md): extension SDKs
- [WINDOWS_GUIDE.md](m3/WINDOWS_GUIDE.md): Windows installation and usage
- [EVALUATION.md](m3/EVALUATION.md): functional evaluation and regression report
- [SECURITY_PRIVACY.md](m3/SECURITY_PRIVACY.md): security and privacy report
- [M3_ACCEPTANCE.md](m3/M3_ACCEPTANCE.md): acceptance checklist
- [M5_BACKLOG.md](m3/M5_BACKLOG.md): M5 optimization backlog

## Nexora M4: adaptive intelligence, human-governed ([m4/](m4/))

- [ARCHITECTURE.md](m4/ARCHITECTURE.md): M4 architecture (start here)
- [EXPERIENCE_AND_OUTCOMES.md](m4/EXPERIENCE_AND_OUTCOMES.md): experience data model and outcome evaluation
- [ADAPTIVE_DECISIONS.md](m4/ADAPTIVE_DECISIONS.md): adaptive routing, retrieval, workflow and skill learning
- [CONTROLLED_EVOLUTION.md](m4/CONTROLLED_EVOLUTION.md): policy registry, experiments and controlled evolution
- [SCHEDULED_LEARNING.md](m4/SCHEDULED_LEARNING.md): scheduled learning and capability lifecycle
- [GOVERNANCE_SECURITY.md](m4/GOVERNANCE_SECURITY.md): governance, explainability and security
- [WINDOWS_GUIDE.md](m4/WINDOWS_GUIDE.md): stable runtime installation and rollback on Windows
- [EVALUATION.md](m4/EVALUATION.md): functional evaluation and regression report
- [M4_ACCEPTANCE.md](m4/M4_ACCEPTANCE.md): acceptance checklist
- [M5_BACKLOG.md](m4/M5_BACKLOG.md): consolidated M5 refinement backlog

## Critical fixes ([critical-fix/](critical-fix/))

- [COMPACTION_ROOT_CAUSE.md](critical-fix/COMPACTION_ROOT_CAUSE.md): compaction thrashing, root cause and fix
- [FILE_GENERATION_PERFORMANCE.md](critical-fix/FILE_GENERATION_PERFORMANCE.md): file generation performance
