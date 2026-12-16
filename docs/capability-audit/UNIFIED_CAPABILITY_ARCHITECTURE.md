# Unified Capability Architecture (Phase 4)

Design only. Nothing here is implemented. It keeps the Thin Kernel: stdlib-only core, providers as official CLIs or HTTP adapters, worktree isolation, gates, independent review, owner approval.

## 1. Goal
One Nexora operation ("chat", "plan", "edit files", "generate artifact", "review code", ...) works across providers where feasible, and **never** reaches a provider that lacks a required capability. When a capability is missing, Nexora refuses or falls back explicitly; it does not silently emulate behaviour that changes security or execution.

## 2. Layers and the existing modules they reuse
```
Interfaces       CLI (cli*.py) | MCP server (mcp_server.py) | VS Code extension | future Studio
                          │  same Operation request (JSON)
Operation layer  operations.py (NEW, thin): validate input → resolve capabilities → policy → route → execute → audit
                          │
Capability layer capabilities.py (NEW): capability IDs, Provider Capability Registry, matcher
   reuses        adapters/contract.py (Capability, ProviderContract, probe_version)
                 registry.py (models, reasoning levels), capability_lifecycle.py (scan/diff/health)
Policy layer     sensitivity.py (data sharing), routing_policy.py (paid gate, escalation),
                 governance.py (controls), budget.py (limits)  — unchanged, called in one place
Routing          routing_policy.route() becomes the ONLY router; router.py pick/pick_reviewer become wrappers
                 adaptive_routing.py feeds history (as today in ask)
Execution        runner.py (task in worktree), console.py (chat), artifact.py (artifacts),
                 workflow.py / collab.py (bound executor = runner), tool layer (UNIVERSAL_TOOL_EXECUTION_SPEC.md)
Record           ledger.py (facts, steps, audit), usage.py, experience.py (auto capture after each op)
```

## 3. Capability identifiers
Format `domain.verb[.qualifier]`, stable, lowercase. Initial set:

| ID | Meaning | Native or provider |
|---|---|---|
| `chat.read_only` | Answer without changing files | provider |
| `chat.stream` | Incremental output | provider |
| `session.resume` | Continue a provider session | provider |
| `session.fork` | Branch a provider session | provider |
| `model.select`, `reasoning.effort` | Choose model / effort level | provider |
| `plan.read_only` | Produce a plan without edits | provider (Claude `plan` mode, Codex read-only sandbox) |
| `edit.workspace` | Edit files inside an isolated worktree | provider + Nexora worktree |
| `exec.command.sandboxed` | Run shell commands inside an OS sandbox | provider (Codex sandbox, Claude sandbox on WSL2) |
| `exec.command.unsandboxed` | Shell without OS sandbox | provider; owner opt-in only |
| `tools.permission_rules` | Provider accepts allow/deny tool rules | provider |
| `web.search`, `web.fetch` | Live web access | provider or connector |
| `input.image` | Image input | provider |
| `review.diff` | Review a diff and return a verdict | provider (+ Nexora reviewdiff) |
| `output.json_schema` | Validated structured output | provider (Claude `--json-schema`) |
| `limit.turns`, `limit.budget_usd` | Provider-enforced caps | provider |
| `usage.report`, `usage.cache`, `usage.reasoning` | Token facts | provider |
| `context.window_report` | Context-window size or fill signal | provider |
| `artifact.<format>.create` | Create validated file of a format | Nexora native (Artifact Engine) |
| `knowledge.graph.query`, `knowledge.impact` | Graph/GraphRAG | Nexora native |
| `workflow.run`, `collab.run` | Execute workflows / collaboration | Nexora native, needs bound executor |
| `connector.<name>.<op>` | Connector operation | Nexora native connector hub |
| `mcp.client.call` | Call an external MCP tool | Nexora native (to build) |

## 4. Operation contract (input and output)
```json
// request
{"op": "artifact.generate", "project": "<project id>", "task_id": "<optional>",
 "inputs": {...op-specific...},
 "requires": ["artifact.pdf.create"], "prefers": ["chat.stream"],
 "policy": {"data_sharing": "project", "paid": false, "read_only": false},
 "limits": {"timeout_s": 600, "max_output_bytes": 2000000, "budget_tokens": null}}
// result
{"op": "...", "status": "ok|refused|failed|awaiting_approval|cancelled",
 "provider": "claude|codex|agy|openai_compat|native", "capabilities_used": [...],
 "outputs": {...}, "artifacts": [{"artifact_id": "..."}],
 "error": {"class": "capability_missing|policy_denied|timeout|provider_error|validation_failed|cancelled", "detail": "..."},
 "usage": {...usage.Usage...}, "audit_id": "<ledger step id>"}
```

## 5. Routing algorithm (capability first)
1. Expand `requires` from the operation definition (for example `edit.workspace` needs `exec.command.sandboxed` when the project policy says `sandbox = "required"`).
2. Candidate providers = enabled ∩ allowed by data sharing (`sensitivity.allowed`) ∩ paid gate ∩ **have every required capability at status `supported`** (unverified counts only if the project allows `unverified` for that capability).
3. Rank with `routing_policy.route()` (mode, signals, adaptive history from `adaptive_routing`).
4. If no candidate: return `refused` with `capability_missing` and the list of missing IDs. No fallback that changes security (for example never fall from `exec.command.sandboxed` to `unsandboxed`).
5. Allowed fallbacks (explicit, logged): next ranked provider with the same capabilities; native implementation of the same capability ID (for example `web.fetch` via connector when the owner enabled it).
6. Reviewer: `pick_reviewer` rule stays: different vendor than author, has `review.diff`, allowed by data sharing.

## 6. Availability, version compatibility and resource requirements
Each capability entry stores `status` (supported, unverified, unsupported, blocked), `min_version`, `verified_version`, `verified_at`, `evidence` (doc URL or test), `platforms`, `auth`, `billing` and `resources` (for example "needs WSL2"). `capability_lifecycle.scan/diff` already detects version changes; on a version change the entry drops to `unverified` until re-probed (no paid call needed for `--help`/`--version` probes).

## 7. Error handling
Error classes are shared with the tool layer: `capability_missing`, `policy_denied`, `approval_required`, `timeout`, `cancelled`, `provider_error` (with `adapters/base.py:classify` subtypes: auth, quota, overloaded, compaction), `validation_failed`, `resource_limit`. `failure.py:classify` stays the classifier for learning.

## 8. Audit events (ledger facts, one per stage)
`op.requested`, `op.capabilities_resolved`, `op.policy_decision`, `op.routed`, `op.refused`, `op.started`, `tool.call` (from tool layer), `artifact.created`, `op.finished`, `op.cancelled`, `experience.captured`. Each carries project, task, provider, capability IDs, and hashes instead of content where sensitive.

## 9. Migration path (no big bang)
1. Add `capabilities.py` reading existing `ProviderContract` data; no behaviour change.
2. Route `run` through `routing_policy.route()` behind a config switch; keep `router.py` as wrapper; compare decisions in shadow for a week of owner use.
3. Add `operations.py` and move CLI commands one by one (chat, ask, artifact, run).
4. Turn on capability refusal (`capability_missing`) once shadow shows no unexpected refusals.
