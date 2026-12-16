# Benchmark and budget engine (M2 Phase 4)

Modules: `benchmark.py`, `budget.py`; ledger v4 (`USAGE_VERSION = 4`).

## Ledger v4 (also closes the 2A.9 prerequisite gap)
New nullable `usage` columns: `effort`, `mode`, `task_class`, `ttfo_s`, `duration_s`, `context_window`, `num_turns`,
`compactions`, `compact_pre_tokens`. Older rows keep NULL. Runner, chat and planner calls fill them from what the
request and the provider reported.

- Claude: `context_window` from `modelUsage[main].contextWindow`, `num_turns` from the result.
  Native compaction: `system/compact_boundary` messages with `compact_metadata.pre_tokens` (Claude Agent SDK message
  type) are counted when present. **Status `unverified` on claude 2.1.348** until seen live; absence is `NULL`
  (unknown), never 0. Plain JSON output does not carry them.
- Codex, agy, FreeLLMAPI: no native compaction facts are parsed (none verified); columns stay NULL.

## Profiles
`python -m agentforge benchmark` groups ledger rows by adapter kind (`cli`/`api`), provider, model, effort and task
class: runs, measured/unmeasured runs, success rate, median tokens (input, output, cache read, reasoning), median time
to first output and total time, reported cost (only when reported). CLI and API rows are never pooled (2A.1).
Routing uses only measured rows, and only with ≥5 runs per candidate (Phase 3).

## Live harness (owner's machine only)
```powershell
cd D:\ai_kernal\nexora-m2
.venv\Scripts\python -m agentforge benchmark run docs\m2\bench-scenarios.toml --provider claude --provider codex --runs 2 --max-calls 12
.venv\Scripts\python -m agentforge benchmark
```
Read-only, `--max-turns 1`, no tools, hard call cap. Paid providers are never run. Providers with unverified
unattended use (agy) run only with `--named`. Scenario prompts contain no project code, so FreeLLMAPI may be used
(`--provider freellmapi`) once its key is in the environment.

## Budgets
`[budget]` in `.agentforge/config.toml`: `tokens`, `cost_usd`, `time_s`, `retries`, `tool_calls`; `advisory = [...]`
marks advisory dimensions; `block_on_unknown = true` makes unknown usage block hard limits.
Enforcement is **between calls** (no provider exposes exact usage before a call); `time_s` is also the per-call
timeout. Quota stays `unknown` (no provider reports remaining quota). Budgets never authorize paid use.
