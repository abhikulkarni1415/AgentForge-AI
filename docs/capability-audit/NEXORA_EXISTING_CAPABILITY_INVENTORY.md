# Nexora Existing Capability Inventory (Phase 0)

Prepared 2026-12-16 from a read-only checkout. No code changed, nothing installed, no provider call made.

## 1. Audit baseline

| Item | Value |
|---|---|
| Repository | `abhikulkarni1415/agentforge-ai` |
| Audited commit | `42eb215` (PR 6, branch `claude/project-thread-56q20e`, **NOT MERGED**) |
| Parent of audited commit | `e7970b3` = head of `feature/nexora-m4-adaptive-core` (contains M1 `c5e2089`, M2 `8032a1f`, M3 `57ed97f`, M4 `02bb875`) |
| Code size | 75 Python modules, 18,843 lines, `dependencies = []` (stdlib only); VS Code extension 1,711 JS lines, version 0.5.1 |
| Tests run here | Linux, Python 3.13.18, pytest 9.1.1: **472 passed** (77.8 s). Node 22: **28 pass, 2 skip** (`node --test vscode-extension/test/*.test.js`) |
| Flaky test found | `tests/test_m3_security.py::test_concurrent_worktrees_update_without_mixing` failed 1 of 7 runs (passed 6 of 7, and in the full run). New finding, see §5 |
| Windows | M1 and M2 verified on Windows earlier; M3, M4, PR 6 not run on Windows |
| Provider CLI versions on record | claude 2.1.348, codex-cli 0.177.4, agy 1.5.32 (`docs/PROVIDERS.md:37`, checked 2026-12-16 on the owner's PC) |

Commit legend used below: **M1** = `c5e2089`, **M2** = `8032a1f`, **M3** = `57ed97f`, **M4** = `02bb875` (later M4-branch commits `d2770dc`..`e7970b3` add the extension, apply and Auto mode), **PR6** = `42eb215` (unmerged).

Status values: **VERIFIED** (deterministic tests pass here and, if provider-dependent, it was exercised live in a recorded run), **IMPLEMENTED BUT UNVERIFIED** (code and tests, but no live or platform proof), **PARTIAL**, **MISSING**, **BLOCKED**, **NOT APPLICABLE**.

"Live" evidence comes from earlier recorded runs (`docs/M1_ACCEPTANCE.md`, `docs/m2/EVALUATION.md`, the owner's Windows runs noted in `NEXORA_CORE_STATUS.md`). This audit did not repeat them.

## 2. Inventory

### 2.1 Execution and providers

| # | Capability | Status | Source file : symbol | Test evidence | Commit |
|---|---|---|---|---|---|
| 1 | Execution kernel (isolated task run: author, gates, review, handoff, human merge) | VERIFIED | `runner.py:Runner`, `workspace.py:Workspace`, `gates.py:run_command/scope_gate/secret_scan`, `spec.py:TaskSpec` | `test_runner.py` (19), `test_retry_resume.py` (8); live Claude+Codex on Windows (M1_ACCEPTANCE #7, #10) | M1 |
| 2 | Owner apply of a verified task into the checked-out branch | VERIFIED (tests, owner used it on Windows) | `apply.py:apply_task`, `cli.py:cmd_apply` | `test_apply.py` (8) | `03a2b92` (M4 branch) |
| 3 | Provider adapters: Claude Code CLI, Codex CLI | VERIFIED | `adapters/claude.py:ClaudeAdapter`, `adapters/codex.py:CodexAdapter`, `adapters/base.py:Adapter` | `test_adapters.py` (10), `test_capabilities.py` (22); live M1, M2 | M1 |
| 4 | Provider adapter: Antigravity (`agy`) | BLOCKED | `adapters/agy.py:AntigravityAdapter` (unattended marked unverified: "terms are unclear about automated use") | `test_capabilities.py` | M1 |
| 5 | Provider adapter: OpenAI-compatible HTTP (FreeLLMAPI) | IMPLEMENTED BUT UNVERIFIED | `adapters/openai_compat.py:OpenAICompatAdapter` | `test_adapters.py`, `test_console.py`; owner used it in chat on Windows (no recorded verified run) | M1 |
| 6 | Provider capability contract (per-capability supported/unverified/unsupported) | VERIFIED | `adapters/contract.py:ProviderContract, Capability, probe_version` | `test_capabilities.py` (22) | M1 |
| 7 | Model registry and model discovery | VERIFIED offline; discovery PARTIAL (Claude unsupported, Codex experimental) | `registry.py:Registry, ModelRecord`; `adapters/contract.py:parse_codex_models/parse_agy_models/parse_openai_models` | `test_registry.py` (9) | M2 |
| 8 | Reasoning profiles (effort levels) | PARTIAL | `registry.py:ModelRecord.reasoning_levels`; `console.py:set_chat_speed` (`--effort low/medium/high`); `adaptive_routing.py:recommend_effort` (shadow) | `test_registry.py`, `test_console.py`, `test_m4_adaptive.py` | M2/M4 |
| 9 | Routing: M1 configured order (used by `run`) | VERIFIED | `router.py:pick, pick_reviewer` | `test_runner.py` | M1 |
| 10 | Routing: M2 policy (data sharing first, paid gate, escalation; used by `ask` only) | VERIFIED (Claude live in eval arms) | `routing_policy.py:route, escalate, signals` | `test_routing_policy.py` (10) | M2 |
| 11 | Adaptive routing from experience | IMPLEMENTED BUT UNVERIFIED (synthetic data only; shadow unless a policy is active) | `adaptive_routing.py:recommend_provider, profiles` | `test_m4_adaptive.py` (17), m4-eval 13/13 | M4 |
| 12 | Capability-based routing (refuse provider lacking a needed capability) | PARTIAL | `router.py:eligible` checks enabled/unattended/read-only; no general capability IDs | `test_runner.py` | M1 |

### 2.2 Sessions, streaming, accounting

| # | Capability | Status | Source file : symbol | Test evidence | Commit |
|---|---|---|---|---|---|
| 13 | Interactive chat (one read-only message per call) | VERIFIED (owner Windows use) | `console.py:chat, classify_chat`; `cli.py` `chat` | `test_console.py` (13) | M1 |
| 14 | Streaming output (CLI JSON streams to the panel) | VERIFIED (tests; used in panel) | `adapters/claude.py` stream-json parsing, `console.py:chat`; extension `controller.js` `onData` | `test_streaming.py` (10) | M1 |
| 15 | Bounded chat sessions (fresh session at 60% window / native compaction / 20 turns, handoff) | IMPLEMENTED BUT UNVERIFIED (**unmerged PR 6**, no Windows/live run) | `chat_guard.py:ChatGuard, GuardPolicy, ChatState` | `test_critical_fix.py` (16) | PR6 |
| 16 | Session persistence and history in the panel (multiple chats, switch, delete) | VERIFIED (node tests) | `vscode-extension/controller.js` `newSession/switchSession/deleteSession` | `vscode-extension/test/controller.test.js` | M1/M4 |
| 17 | Task resume after interruption | VERIFIED (Codex live; Claude by tests) | `runner.py:Runner.resume`, `cli.py:cmd_resume` | `test_retry_resume.py` (8) | M1 |
| 18 | Stop generation / cancel | PARTIAL | extension `controller.js:stop()` kills the child process; no CLI `cancel` command; no cancel for a running `run` from MCP | node tests | M1 |
| 19 | Conversation search | PARTIAL (handoff search only, not chat history) | `ledger.py:Ledger` FTS, `cli.py:cmd_handoff search`; MCP `agentforge_handoff_search` | `test_handoff_search.py` (9) | M1 |
| 20 | Session branching, session export | MISSING | — | — | — |
| 21 | Token accounting (T1-T3, B1/B2, provenance, completeness), ledger v4 | VERIFIED | `usage.py:Usage, provenance, completeness`, `ledger.py:Ledger` | `test_accounting.py` (12), `test_benchmark_budget.py` (6) | M1/M2 |
| 22 | Budgets and limits | VERIFIED | `budget.py:BudgetTracker, Limit` | `test_benchmark_budget.py` | M2 |
| 23 | Benchmarking (cost per verified task by arm) | VERIFIED | `benchmark.py:run_benchmark`, `cli.py:cmd_bench`, `evaluation.py` | `test_benchmark_budget.py`; live arms in `docs/m2/EVALUATION.md` | M2 |
| 24 | Usage display (tokens per provider) | VERIFIED | `console.py:usage_summary`, extension Tokens footer | `test_console.py` | M1 |
| 25 | Multimodal input / image attachments | MISSING | panel attach (`extension.js:394 addSelection`) adds only open file/selection text | — | — |
| 26 | Cross-provider handoff | VERIFIED (tests) | `structured_handoff.py:Handoff`, `handoff.py:build_handoff` | `test_handoff_skills.py` | M1/M2 |

### 2.3 Context and knowledge

| # | Capability | Status | Source file : symbol | Test evidence | Commit |
|---|---|---|---|---|---|
| 27 | Context engine (budgeted compose, bounded read, log filter, pagination, dedupe) | VERIFIED offline | `context.py:compose, bounded_read, filter_log, paginate, dedupe_paragraphs, EvidenceStore` | `test_context_lifecycle.py` (18) | M2 |
| 28 | Compaction detection + checkpoints + anti-thrashing (pipeline) | IMPLEMENTED BUT UNVERIFIED live (no native compaction event observed) | `lifecycle.py:Lifecycle, make_checkpoint, resume_plan` | `test_context_lifecycle.py` | M2 |
| 29 | Anti-thrashing in VS Code chat | IMPLEMENTED BUT UNVERIFIED (**unmerged PR 6**) | `chat_guard.py:ChatGuard` (stop after 2 rapid refills) | `test_critical_fix.py` | PR6 |
| 30 | Memory (project memory store, recall) | VERIFIED offline | `memory.py:Memory, render` | `test_memory_cache.py` (6) | M2 |
| 31 | Analysis cache | VERIFIED offline | `cache.py:AnalysisCache` | `test_memory_cache.py` | M2 |
| 32 | Semantic cache / embeddings / vector search | MISSING (by decision, no approved embedding provider) | — | — | — |
| 33 | Indexing (incremental, blob hash, Python + pattern symbols) | VERIFIED offline | `index.py:Index, retrieve, python_symbols, pattern_symbols` | `test_index.py` (8) | M2 |
| 34 | Knowledge Graph (versioned, incremental) | VERIFIED offline | `graph.py:KnowledgeGraph`, `graph_extract.py:Extractor, update_graph` | `test_m3_graph.py` (7), m3-eval 8/8 | M3 |
| 35 | GraphRAG hybrid retrieval with evidence | VERIFIED offline; in live `ask` UNVERIFIED | `graphrag.py:HybridRetriever, plan_query` | `test_m3_graph.py`, `test_m3_pipeline_cli.py` | M3 |
| 36 | Dependency / impact analysis | VERIFIED offline; non-Python PARTIAL (name based) | `impact.py:analyze`; MCP `agentforge_impact` | `test_m3_graph.py` | M3 |
| 37 | Cross-repository retrieval and change plans | VERIFIED offline | `crossrepo.py:CrossRepo`, `multirepo.py:WorkspaceRunner` | `test_multirepo.py` (9) | M1/M3 |
| 38 | Knowledge lifecycle (freshness, invalidation) | VERIFIED offline | `knowledge.py:KnowledgeLifecycle` | `test_m3_connectors_plugins_knowledge.py` (5) | M3 |
| 39 | Project instructions injection (handoff block in CLAUDE.md/AGENTS.md) | VERIFIED | `handoff.py:install_block, remove_block`; `cli.py:cmd_enable/disable` | `test_runner.py`, `test_rebranding_compat.py` | M1 |

### 2.4 Agents, skills, workflows, learning

| # | Capability | Status | Source file : symbol | Test evidence | Commit |
|---|---|---|---|---|---|
| 40 | Agent registry | VERIFIED (engine) | `agents.py:AgentRegistry, AgentDefinition` | `test_m3_agents_workflows.py` (9) | M3 |
| 41 | Multi-agent collaboration (bounded) | PARTIAL (engine only; no CLI-bound provider executor) | `collab.py:Collaboration, Limits` | `test_m3_agents_workflows.py` | M3 |
| 42 | Skill engine (manifest, import scan, select) | VERIFIED offline; two loaders (debt) | `skills.py:discover/select`, `skill_engine.py:SkillEngine, scan_imports` | `test_handoff_skills.py`, `test_m3_agents_workflows.py` | M2/M3 |
| 43 | Workflow engine | PARTIAL: deterministic steps run; agent steps refused by CLI | `workflow.py:WorkflowEngine, validate, builtin`; `cli_m3.py:cmd_workflow` | `test_m3_agents_workflows.py` | M3 |
| 44 | Connector hub (git, local-docs, rss allow-list, MCP descriptor) | VERIFIED (tests; no live external service) | `connectors.py:ConnectorHub, GitConnector, LocalDocsConnector, RSSConnector, MCPDescriptor, redact_secrets` | `test_m3_connectors_plugins_knowledge.py`, `test_m3_security.py` | M3 |
| 45 | Domain plugins (research-brief reference) | VERIFIED offline | `plugins.py:DomainPlugin, validate_plugin, research_tools` | `test_m3_connectors_plugins_knowledge.py` | M3 |
| 46 | Experience learning (records, outcomes, failures) | VERIFIED offline; capture is manual (`learn sync`) | `experience.py:ExperienceStore, sync`, `outcome.py:evaluate`, `failure.py:FailureIntel` | `test_m4_experience.py` (15) | M4 |
| 47 | Adaptive policies (registry, experiments) | VERIFIED offline | `policy_registry.py:PolicyRegistry`, `experiments.py:Experiments` | `test_m4_governance.py` (18), `test_m4_adaptive.py` | M4 |
| 48 | Controlled self-improvement (proposal stages, security review, owner approval) | VERIFIED offline | `evolution.py:Evolution`, `capability_lifecycle.py`, `skill_learning.py:apply_approved`, `governance.py:controls, trusted_input` | `test_m4_governance.py`, `test_m4_security.py` (16), `test_m4_review_fixes.py` (12) | M4 |
| 49 | Scheduled learning jobs | VERIFIED offline (opt-in, no OS scheduler installed) | `scheduler.py:job_*`, `cli_m4.py:cmd_schedule` | `test_m4_governance.py` | M4 |
| 50 | Plan generation (multi-repo plan, M3/M4 request plans) | VERIFIED (tests); three planners (debt) | `planner.py:make_plan`, `m3.py:plan_request`, `m4.py:adaptive_plan` | `test_planner_mcp.py` (15) | M1/M3/M4 |
| 51 | `ask` pipeline (route, retrieve, graph, compose, call, record) | IMPLEMENTED BUT UNVERIFIED live after M2 review fixes | `pipeline.py:Pipeline`, `cli_m2.py:cmd_ask` | `test_pipeline.py` (8) | M2-M4 |

### 2.5 Interfaces

| # | Capability | Status | Source file : symbol | Test evidence | Commit |
|---|---|---|---|---|---|
| 52 | CLI | VERIFIED (tests) | `cli.py:main` + `cli_m2/m3/m4.py:register`. Commands: `enable disable run resume status apply bench handoff doctor workspace{init,add,list,run,resume,status,ask} chat artifact providers usage mcp{serve,config} models route benchmark index context memory ask runtime eval graph impact xrepo agents skills workflow connectors plugins knowledge plan m3-eval learn outcome failures recommend policy experiment evolve capabilities schedule adapt m4-eval` | `test_cli.py`, `test_m3_pipeline_cli.py`, per-module tests | M1-PR6 |
| 53 | MCP server (stdio) | VERIFIED (tests) | `mcp_server.py:Server, TOOLS`: `agentforge`, `agentforge_run`, `agentforge_resume`, `agentforge_status`, `agentforge_log`, `agentforge_repos`, `agentforge_plan`, `agentforge_handoff_search`, `agentforge_graph_query`, `agentforge_impact` (owner-only `apply` deliberately not exposed) | `test_planner_mcp.py` | M1/M3 |
| 54 | MCP client (Nexora calling other MCP servers) | MISSING (`MCPDescriptor` health = "descriptor only") | `connectors.py:MCPDescriptor` | `test_m3_connectors_plugins_knowledge.py` | M3 |
| 55 | VS Code extension 0.5.1 | VERIFIED (node tests; owner Windows use of 0.5.0) | `vscode-extension/extension.js` commands: `openChat addSelection addProvider showUsage toggle initWorkspace ask runTask resume refresh showTask openWorktree doctor applyTask nexora nexoraRecommend nexoraLearning nexoraImpact setupMcp`; panel modes Auto / Ask / Plan / Task; provider picker; Tokens footer; Providers view | `vscode-extension/test/*.test.js` (28 pass, 2 skip), `test_vscode_extension.py` | M1-PR6 |
| 56 | Model picker in panel | PARTIAL (provider picker only; model/effort set via `providers speed`) | `chatView.js` `#provider`; `cli.py providers --effort` | node tests | M1/M4 |
| 57 | Inline completions, inline chat, diff preview with per-hunk accept/reject | MISSING (review via worktree + Apply button only) | — | — | — |
| 58 | Active-file / selection awareness | PARTIAL (manual ＠ attach of open file or selection) | `extension.js:226 activeTextEditor`, `addSelection` | node tests | M1 |
| 59 | Diagnostics, terminal output, git-changes awareness in chat | MISSING | — | — | — |

### 2.6 Security and governance

| # | Capability | Status | Source file : symbol | Test evidence | Commit |
|---|---|---|---|---|---|
| 60 | Project isolation (git worktree per task, scope gate) | VERIFIED | `workspace.py:Workspace, out_of_scope`, `gates.py:scope_gate` | `test_runner.py`, `test_m3_security.py` | M1 |
| 61 | OS-level sandbox | PARTIAL: provider-native only (Codex `--sandbox read-only/workspace-write`, Claude `--permission-mode plan/acceptEdits`); Nexora has no OS sandbox | `adapters/codex.py:43`, `adapters/claude.py:45` | `test_adapters.py` | M1 |
| 62 | Read-only execution | VERIFIED | `RunRequest.read_only` → provider flags; `chat` and `ask` read-only | `test_adapters.py` | M1 |
| 63 | Secret protection | VERIFIED (tests) | `gates.py:secret_scan`, `sensitivity.py:classify, redact`, `connectors.py:redact_secrets`, `reviewdiff.py:is_sensitive` | `test_m2_security.py` (9), `test_review_diff.py` (10) | M1/M2 |
| 64 | Data-sharing controls (third-party reviewer opt-in) | VERIFIED (tests) | `sensitivity.py:project_policy, allowed`; `routing_policy.py` data-sharing first; task reviewer rule `8d899b5` | `test_m2_security.py`, `test_review_fixes.py` (16) | M2/M4 |
| 65 | Prompt-injection defense | PARTIAL: connector text quoted as data, skill front-matter injection blocked, untrusted sources can't shape learning; no general tool-output injection filter | `plugins.py:research_tools`, `governance.py:trusted_input`, `skill_engine.py` | `test_m4_security.py`, `test_m3_security.py` | M3/M4 |
| 66 | Independent review (different provider reviewer) | VERIFIED (live M1) | `runner.py`, `router.py:pick_reviewer`, `reviewdiff.py:budget_diff` | `test_runner.py`, `test_review_diff.py` | M1 |
| 67 | Owner approval gates (human merge, owner-only apply, `--yes` owner actions, paid gate) | VERIFIED (tests) | `apply.py`, `cli_m4.py:register(--yes)`, `routing_policy.py` paid gate | `test_apply.py`, `test_m4_governance.py` | M1-M4 |
| 68 | Audit trail | VERIFIED (tests) | `ledger.py:Ledger` (tasks, steps, facts), `scheduler.py:audit`, `policy_registry` history | `test_accounting.py`, `test_m4_governance.py` | M1-M4 |
| 69 | Rollback | VERIFIED (tests) | `cli.py:cmd_disable` (restore tracked files), `policy rollback`, `capabilities rollback`, `skill_learning.py:rollback` | `test_m4_governance.py`, `test_runner.py` | M1/M4 |
| 70 | Network restrictions | PARTIAL: RSS host allow-list and redirect checks only; provider CLIs keep their own network | `connectors.py:RSSConnector` | `test_m3_security.py` | M3 |
| 71 | Resource limits (CPU/RAM) | MISSING (timeouts and output/byte limits only) | `gates.py:run_command` timeout; `artifact.py:MAX_BYTES` | — | — |

### 2.7 Artifact generation

| # | Capability | Status | Source file : symbol | Test evidence | Commit |
|---|---|---|---|---|---|
| 72 | Fast single-file artifact: TXT, MD, JSON, CSV, HTML (own branch, validate, secret scan, then apply) | IMPLEMENTED BUT UNVERIFIED (**unmerged PR 6**; Linux tests only) | `artifact.py:FORMATS, check_path, validate, write, generate`; `cli.py artifact write|generate|formats`; ext 0.5.1 Auto routing | `test_critical_fix.py` (16) | PR6 |
| 73 | Path-traversal / `.git` / absolute path protection for artifacts | VERIFIED (tests) | `artifact.py:check_path` | `test_critical_fix.py` | PR6 |
| 74 | Artifact validation depth | PARTIAL: JSON parse, CSV parse, HTML only checks for `<`; **no CSV formula-injection guard, no HTML script sanitization** | `artifact.py:validate` | `test_critical_fix.py` | PR6 |
| 75 | XML, YAML, SVG, PDF, DOCX, XLSX, PPTX, ZIP, diagrams, images, audio, video | MISSING | — | — | — |
| 76 | Artifact metadata registry, versions, previews, export | MISSING (branch + ledger step only) | — | — | — |
| 77 | Multi-file source code generation | VERIFIED via Task mode (author in worktree), not via an artifact engine | `runner.py` | `test_runner.py` | M1 |

### 2.8 Browser and research

| # | Capability | Status | Evidence |
|---|---|---|---|
| 78 | Web search, URL retrieval, browser automation, screenshots | MISSING in Nexora (provider-native tools may do it inside a provider run; Nexora neither exposes nor governs them) | no module |
| 79 | RSS / local-docs research brief | VERIFIED offline | `plugins.py:research_tools`, `connectors.py:RSSConnector` |

### 2.9 Performance and observability

| # | Capability | Status | Evidence |
|---|---|---|---|
| 80 | Timing metrics (TTFT, total, overhead) | VERIFIED (M1 BENCHMARK.md: overhead 0-40 ms) | `ledger.py` timings, `docs/BENCHMARK.md` |
| 81 | Persistent provider workers | MISSING (deferred; ~130 ms per CLI start, Codex cold start up to 3 s) | `NEXORA_CORE_STATUS.md §9` |
| 82 | Provider health / doctor | VERIFIED | `cli.py:cmd_doctor`, `capability_lifecycle.py:health`, `providers test` |
| 83 | CPU/RAM/disk/network usage metrics | MISSING | — |
| 84 | Usage dashboard | PARTIAL (Tokens view in panel; `bench`, `usage` CLI) | `console.py:usage_summary` |

### 2.10 Additional rows found while building the parity matrix

| # | Capability | Status | Source file : symbol | Test evidence | Commit |
|---|---|---|---|---|---|
| 85 | Background runs from MCP (detached process, log tail, resume) | VERIFIED (tests) | `mcp_server.py:Server._background`, tools `agentforge_run`, `agentforge_log`, `agentforge_resume` | `test_planner_mcp.py` | M1 |
| 86 | Workflow checkpoints (atomic JSON per step), cancel between steps, approval pause, resume | VERIFIED (engine tests; agent steps still lack a CLI executor) | `workflow.py:WorkflowEngine.resume`, `cancel` | `test_m3_agents_workflows.py` | M3 |
| 87 | Reasoning-token accounting ("of which" output tokens) | VERIFIED (tests) | `usage.py:Usage.reasoning_tokens`, `from_openai_style` | `test_accounting.py` | M2 |

## 3. Summary counts

| Status | Count (of 87 rows) |
|---|---|
| VERIFIED (incl. "VERIFIED offline") | 54 |
| IMPLEMENTED BUT UNVERIFIED | 7 |
| PARTIAL | 13 |
| MISSING | 12 |
| BLOCKED | 1 |

"VERIFIED offline" means deterministic tests only; for capabilities that call providers, live proof is still missing (see `NEXORA_CORE_STATUS.md §4`).

## 4. Integration gaps that matter more than the counts
1. `run` uses the M1 router; M2/M4 routing reaches only `ask` (`router.py` vs `routing_policy.py`).
2. Workflows and collaboration cannot execute agent steps from the CLI (`cli_m3.py:cmd_workflow`).
3. Experience capture is manual.
4. PR 6 (chat guard, artifact fast path) is not merged and not verified on Windows.
5. No unified capability IDs: capability knowledge is spread over `adapters/contract.py`, `registry.py`, `router.py:eligible` and `connectors.py:Capability`.
6. Nexora governs only what passes through its own code: tools used inside a provider CLI run (web fetch, shell) are governed by that provider's own permission flags, not by Nexora.

## 5. New findings from this audit
- Flaky test (1 of 7 runs failed): `test_m3_security.py::test_concurrent_worktrees_update_without_mixing`. Probable concurrency timing; needs investigation before M5 gates.
- `artifact.py:validate` lacks CSV formula-injection protection (`=`, `+`, `-`, `@` leading cells) and HTML active-content checks.
- MCP server has no cancel tool; a long `agentforge_run` cannot be stopped from an MCP client.

## 6. Known limitations carried forward
From `NEXORA_CORE_STATUS.md` (§4, §5, §9, §10) and `M5_HANDOFF.md`: Antigravity unattended BLOCKED by terms; FreeLLMAPI never verified live; no CLI token saving measured live; duplicated routers, skill loaders, handoffs, planners, CLIs; Windows runs for M3, M4, PR 6 pending; Codex cross-vendor reviews of M3 and M4 pending.
