# Context engine: budget, compression, compaction and anti-thrashing (M2 Phase 7 and spec 10A)

Modules: `src/agentforge/context.py` (budget and compression), `src/agentforge/lifecycle.py` (controller and
checkpoints). Command: `python -m agentforge context status|auto on|off|compact|resume|simulate`.

## Ownership and what Nexora can control (2A.1, 2A.9)

| Context | Owner | Nexora can |
|---|---|---|
| Composed prompt and handoff for a CLI agent | Nexora | budget, dedupe, filter, compact, checkpoint |
| Full conversation for API adapters (FreeLLMAPI, OpenAI-compatible) | Nexora | all of the above |
| A CLI agent's own session (Claude Code, Codex, agy) | provider | observe reported usage and native events only; recommend checkpoint + fresh session (owner approval) |

Nexora never intercepts CLI traffic, never edits provider session files, never forwards `/compact` to a provider,
never clears a provider session or switches provider by itself.

## Provider capability limits (verified status)

| Provider | Per-call usage | Context window | Native compaction signal | Status |
|---|---|---|---|---|
| Claude Code 2.1.348 | reported (ledger) | `modelUsage.contextWindow` (reported after a run) | `system/compact_boundary` with `pre_tokens` in stream-json; PreCompact/PostCompact hooks exist | parsing implemented; **unverified live** |
| Codex 0.177.4 | reported | not parsed | App Server compaction events documented, not used (exec mode) | unverified |
| agy | not documented | unknown | unknown | unknown |
| FreeLLMAPI | reported (OpenAI style) | registry/config only | none (Nexora owns the context) | n/a |

Unknown stays unknown: utilization without a reported or estimated size is `unknown` and never triggers compaction.

## Budget and compression (Phase 7)
- Estimates only (about 4 bytes per token, provenance `estimated`); provider usage stays in the ledger.
- Order: paragraph dedupe (repeated instructions), log filtering for tool output (error lines with context + tail),
  then whole low-priority items dropped (history first, then tool output, memory, snippets…).
- Never cut: `security`, `constraint`, `acceptance`, `error`, `evidence`, `decision`, `approval` items. If they alone
  exceed the budget the result is marked `over_budget` instead.
- Every dropped or shortened item keeps an `evidence:<sha256>` reference (`.agentforge/evidence/`).
- Bounded tools: `bounded_read` (line and byte caps, `next` pointer), `paginate`, `filter_log`, index snippets.
- Model limit provenance: provider-reported > registry > `[context] default_limit_api|cli` > default (API 32k; CLI none).
- Headroom: evaluated on paper only. It works as a proxy/SDK wrapper for API traffic; it cannot transparently compress
  subscription CLI traffic, and a proxy in front of subscription CLIs is not allowed (2A.9). Not integrated; native
  deterministic reduction is used instead. Model-assisted summaries: not implemented (optional, deferred).

## Lifecycle controller (10A)

```
normal -> pressure -> checkpoint -> compact -> validate -> normal
             |   rapid refill / failed validation / thrashing
             +--> recovery (batch halved, no oversized reads) --(max_recovery)--> paused
```

Policy (`[context]`, per model `[context.models."provider/model"]`): `high_water` 0.75, `target` 0.35,
`hysteresis` 0.10, `cooldown_turns` 2, `max_attempts` 2, `max_recovery` 2, `thrash_refill_turns` 3, `thrash_cycles` 3,
`rapid_growth` 0.25, `auto`. These are proposals, not universal defaults; validated `0 < target < high_water < 1`.

- Pressure: utilization ≥ high water, or rapid refill (two consecutive growth steps ≥ `rapid_growth` after a
  compaction). Message count alone never triggers.
- Refill cycle: turns between two consecutive compactions (native or Nexora). Thrashing: the last 3 cycles each
  ≤ 3 turns (the owner's incident) → recovery.
- Cooldown: no Nexora compaction within `cooldown_turns` of any compaction, including a native one (no duplicate
  summarization). Duplicate native events are ignored by id. Unchanged content is not compacted twice (content hash).
- Recovery: halve the next context batch, stop oversized reads, clear cycle history; bounded by `max_recovery`, then
  `paused` with the next action.

## Checkpoints
Fields: objective, requirements, approvals, branch, HEAD, worktree, changed files, verified facts, hypotheses, failed
attempts, test evidence, completed steps, pending tasks, exact next step. Stored in the existing ledger
(`checkpoints` table, one transaction, versioned per key, sha256) plus an atomic JSON copy under
`.agentforge/checkpoints/`. A failed write rolls back and pauses; nothing is discarded.
Resume validates integrity, schema and repository freshness (HEAD); a stale checkpoint needs `--accept-stale`.
Resume is idempotent: the same version is resumed once; completed steps are not repeated.

## Recovery runbook (PowerShell)

```powershell
# 1. See the state
python -m agentforge context status --key my-task
# 2. Save a checkpoint before any reset (repeat --requirement/--approval/--fact/--pending as needed)
python -m agentforge context compact --key my-task --objective "..." --requirement "..." --approval "..." --next "..."
# 3. Start a fresh Claude Code or Codex session yourself, then print the resume handoff and paste it there
python -m agentforge context resume --key my-task
# Optional: switch auto-compaction off for a session
python -m agentforge context auto off --key my-task
# Reproduce the 3-turn/3-cycle pattern with synthetic data (no provider calls)
python -m agentforge context simulate docs\m2\incident-3x3.json
```

This does not fix Claude Code's internal compaction behaviour; it detects the pattern, preserves work and stops loops.
