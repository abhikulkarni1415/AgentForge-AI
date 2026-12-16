# Capability Audit Handoff

Date: 2026-12-16. Thread: "Audit Nexora capabilities and feature parity". Owner approved all audit phases ("direct final report"). Audit is documentation only: no code changed, nothing installed, no provider or paid call, no merge.

## 1. Baseline
Audited `42eb215` (PR 6, branch `claude/project-thread-56q20e`, **unmerged**), which contains M4 branch head `e7970b3` and therefore M1 `c5e2089`, M2 `8032a1f`, M3 `57ed97f`, M4 `02bb875`. Tests here: 472 Python pass (Linux, py 3.13.18), 28 node pass / 2 skip. One flaky test found.

## 2. Deliverables (all in `kernel/capability-audit/` in project files, and `docs/capability-audit/` on branch `claude/project-thread-0008d6`)
| # | File | Content |
|---|---|---|
| 1 | NEXORA_EXISTING_CAPABILITY_INVENTORY.md | 87 capabilities, status + file:symbol + tests + commit |
| 2 | AI_TOOLS_FEATURE_RESEARCH.md | 10 tools from official docs; market changes (Cursor → Grok Build, Windsurf → Devin Desktop, Antigravity CLI + SDK) |
| 3 | FEATURE_PARITY_MATRIX.csv | 103 rows × 22 columns, statuses DOC / DOC-PARTIAL / UNKNOWN / N/A |
| 4 | NEXORA_CAPABILITY_GAP_ANALYSIS.md | P0 list, gap classes 1-7, not-pursued list |
| 5 | UNIFIED_CAPABILITY_ARCHITECTURE.md | capability IDs, operation contract, capability-first routing |
| 6 | ARTIFACT_ENGINE_SPECIFICATION.md | 13+ formats, contract, lifecycle, security |
| 7 | UNIVERSAL_TOOL_EXECUTION_SPEC.md | tool contract, pipeline, isolation levels |
| 8 | PROVIDER_CAPABILITY_REGISTRY.md | schema + initial registry per provider |
| 9 | CLI_EXTENSION_INTEGRATION_PLAN.md | exposure matrix, small M5 extension scope |
| 10 | INTEGRATION_COMPATIBILITY_REPORT.md | versions, licences, smallest set |
| 11 | SECURITY_AND_PERMISSION_GAP_REPORT.md | S1-S13 gaps, target permission model |
| 12 | END_TO_END_VALIDATION_PLAN.md | 10 scenarios, offline + live arms, proposed budget |
| 13 | M5_REVISED_IMPLEMENTATION_ROADMAP.md | Batches 0-9 with estimates and dependencies |
| 14 | M6_STUDIO_REQUIREMENTS.md | ST-1..ST-14 |
| 15 | CAPABILITY_AUDIT_HANDOFF.md | this file |
Checkpoint log: `CHECKPOINT.md` (same folder).

## 3. Key findings
1. Nexora's differentiators are real and verified offline: cross-vendor review, honest cross-provider accounting, data-sharing-first routing, knowledge graph with evidence, controlled self-improvement, multi-repo.
2. P0 gaps: merge+verify PR 6; one router for run/ask; capability registry; OS sandbox and provider permission mapping; CSV formula injection; prompt-injection envelope; flaky security test.
3. Biggest parity gaps: checkpoints/rewind, MCP client, hooks, per-change diff review, web search, office artifacts.
4. Unused documented provider flags offer cheap wins: Claude `--json-schema`, `--max-turns`, `--max-budget-usd`, `--fork-session`, `--allowedTools`; Codex approval policy, `--image`, `--search`.
5. Antigravity: an official Python SDK now exists; the unattended block should be re-checked against its terms by the owner.

## 4. Owner decisions needed
1. Approve the roadmap and which batches to start (Batch 0 first).
2. Merge PR 6 after review, and the Windows run.
3. Live budget for validation (proposed in `END_TO_END_VALIDATION_PLAN.md`).
4. Optional `[office]` extra (4 MIT/BSD libraries) for Batch 4.
5. Antigravity SDK/CLI terms reading; Remotion licence (do not use until decided).

## 5. Not verified by this audit
Provider `--help` outputs on the owner's PC; Antigravity CLI auth/headless; Copilot and Gemini CLI on the owner's PC; any live behaviour.
