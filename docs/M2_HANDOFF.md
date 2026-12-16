# M2 handoff

This is the starting point for Nexora AI M2. It records what M1 delivered and verified, the interfaces M2 can
build on, and what is still open. The M1 acceptance record is [M1_ACCEPTANCE.md](M1_ACCEPTANCE.md).

- Branch: `feature/nexora-m1-stable-core`, created locally from `4f43cc7`. It has not been pushed.
- M1 stable commit candidate: the commit that adds this file and M1_ACCEPTANCE.md. It waits for owner approval.
  Do not start M2 work until the owner approves that commit.
- Package: `agentforge-kernel` version `0.4.0.dev0`. Python 3.11+, standard library only at runtime.

## What M1 verified, and how

| Area | Verified by | Notes |
|---|---|---|
| Claude adapter | Live calls (P2 and P9) and tests | Read-only tool set for chat (`--tools`, default `Read,Grep,Glob`) |
| Codex adapter | Live calls (P2 and P9), including resume, and tests | Model discovery is `experimental` |
| Antigravity (agy) adapter | Tests only | Not run live: unattended use is not approved (terms §6) |
| FreeLLMAPI (OpenAI-compatible HTTP) | Tests only | Not run live: 0 of 40 calls used |
| Ledger v3 accounting | Tests; live for Claude per-call cost (T1) and cache writes (T3) | See "Usage ledger semantics" |
| Kernel overhead | Live benchmark (P9) | 0–40 ms per call; see [BENCHMARK.md](BENCHMARK.md) |
| Retry resumes the author session (T6) | Tests only | Codex follow-up resume (B2) was verified live |
| Security controls | [SECURITY.md](SECURITY.md) and tests/test_regressions.py | Self-review only; see "Pending" |

## Provider interfaces

- `src/agentforge/adapters/base.py`: `RunRequest`, `RunResult` and `class Adapter`. An adapter provides
  `build_command(req)`, `parse(stdout, stderr, returncode)`, `env()` and `stream_events(line)`, and inherits
  `available()`, `accounting()`, `declared()`, `discover_models()`, `health()`, `contract(probe=False,
  discover=False)` and `run(req)`.
- `src/agentforge/adapters/contract.py`: `Capability`, `ModelInfo` and `ProviderContract`, plus the helpers
  `probe_version`, `run_command`, `http_get_json`, the model parsers (`parse_codex_models`, `parse_agy_models`,
  `parse_openai_models`), `configured_models`, `merge_models`, `model_substituted` and `note_substitution`.
- Adapters: `claude.py`, `codex.py`, `agy.py`, `openai_compat.py` (FreeLLMAPI and other OpenAI-compatible
  endpoints) and `fake.py` (tests).
- [PROVIDERS.md](PROVIDERS.md) states each capability as verified, `unverified`, `unsupported` or `experimental`.
  `agentforge providers capabilities [--json] [--discover]` prints the same contract.

## Usage ledger semantics

The ledger is SQLite at `.agentforge/ledger.sqlite3` (WAL mode). The `usage` table holds one row per provider
call. `USAGE_VERSION` is 3.

- Every token field and `cost_usd` defaults to `None`. Unknown usage stays `None`. The Kernel never estimates.
- `input_tokens` is uncached input only. `cache_read_tokens` is input served from cache. `cache_write_tokens` is
  reported separately (Anthropic). `output_tokens` includes reasoning; `reasoning_tokens` is a subset of it.
- OpenAI-style usage reports cached tokens inside the input count, so `from_openai_style` subtracts them.
- Adding two usages keeps `None` only when both sides are `None`. A row is `measured` when input and output are
  both known.
- `provenance` is `provider_reported` or `none`. `completeness` is `complete`, `partial` or `missing`.
- Cost: Claude Code reports a running session cost on resume. That figure is kept as `reported_cost_usd`.
  `cost_usd` is the difference from the previous call in the same session, or `None` when that is unknown. It is
  never the running total.
- `auth_mode` and `billing_mode` are stored as given. A paid provider is always recorded as `paid_api`. The HTTP
  adapter records `api_key`. CLI adapters leave both `None`.
- v3 added `attempt_id`, `auth_mode`, `billing_mode`, `provenance` and `completeness`. Rows written before v3
  keep `NULL` in those columns.

## Benchmark baseline

- M1 post-benchmark: [BENCHMARK.md](BENCHMARK.md). Run on 2026-12-16 on Windows 11 with claude 2.1.348,
  codex 0.177.4 and agy 1.5.31 (1.5.32 by the end of the run).
- P2 live baseline and audits: the benchmark folder outside this repository (`D:\ai_kernal\bench`), files
  `baseline-results-2026-12-15.md`, `baseline-latency.txt`, `baseline-tokens.txt`, `performance-audit.md`,
  `token-audit.md` and `optimization-plan.md`. Treat that folder as read-only.
- Live calls used in M1: Claude 19 of 20, Codex 19 of 20, FreeLLMAPI 0 of 40, Antigravity 0 of 10. Any call
  beyond these caps needs owner approval.

## Reusable modules

| Module | Purpose |
|---|---|
| `usage.py` | Usage record, arithmetic, provenance and completeness |
| `ledger.py` | SQLite ledger: tasks, steps, gates, events, handoffs (FTS5 search) and usage |
| `runner.py`, `gates.py`, `workspace.py` | Task run, verification gates and per-task git worktrees |
| `router.py` | Provider choice; no paid fallback without `allow_paid` |
| `reviewdiff.py` | Review diff budget (T7) |
| `planner.py`, `spec.py` | Plan from one request; task file parsing |
| `handoff.py` | Handoff notes and search (T4) |
| `multirepo.py` | Multi-repo workspace |
| `console.py` | Chat, with the Auto classifier (T8) |
| `mcp_server.py` | MCP server (see [MCP.md](MCP.md)) |
| `config.py`, `cli.py` | Per-project configuration and the `agentforge` command |
| `vscode-extension/` | Editor extension (Node tests in `vscode-extension/test/`) |

## Known limitations

1. FreeLLMAPI is not verified live. Its key is in editor secret storage, not in the shell environment.
2. Antigravity is not verified live. Its usage field names are not documented (T13). Reasoning, streaming and
   tools are `unsupported`; usage, quota, context limit and unattended use are `unverified`.
3. Claude model discovery is `unsupported`. Codex model discovery is `experimental`.
4. Codex reports neither a cache-write count nor a cost. Both stay `None`.
5. The Claude token scenarios were not rerun live in P9 (call limit). T1 is covered by tests only.
6. Multi-file tasks, review, multi-repo tasks and failure recovery were not benchmarked live.
7. The 100 ms Kernel-overhead rule is provisional.
8. Each provider call starts a new CLI process, about 130 ms (T9, persistent workers, deferred).
9. Two Node tests are skipped unless `AGENTFORGE_PYTHON` points at a Python that has the Kernel installed.
10. Nothing is renamed yet. Names, the package, the command and `.agentforge/` are still AgentForge; see
    [REBRANDING.md](REBRANDING.md).
11. The M1 security review was a self-review, not an independent one.

## Pending for M2

- Owner decisions from M1: approval of the stable commit, the independent review, FreeLLMAPI live verification
  and each deferral listed in [M1_ACCEPTANCE.md](M1_ACCEPTANCE.md).
- T9: persistent provider sessions (Claude via streaming input, Codex via its app server).
- T10: MCP tool definitions, about 585 tokens (estimated), cached after the first turn. Trimming is optional.
- T11: managed instruction block, about 90 tokens (estimated) per session. The audit rated it acceptable.
- T12: gate logs. Already bounded at 1,500 characters per failed gate, 8,000 in total and 6,000 in the prompt.
- T13: Antigravity usage field names are not documented.
- T14: FreeLLMAPI chat sends no history; each request is one message.
- T15: chat is already lean. No action planned.
- Fix the latency thresholds in M2 Phase 0.
- Rebranding, following [REBRANDING.md](REBRANDING.md), only after owner approval.

## Test commands

Bash (Git Bash on Windows), from the repository root:

```bash
.venv/Scripts/python -m pytest -q && .venv/Scripts/ruff check src tests && .venv/Scripts/ruff format --check src tests
node --test vscode-extension/test/controller.test.js vscode-extension/test/extension.test.js
```

Windows PowerShell 5.1 has no `&&`:

```powershell
pytest -q; if ($?) { ruff check src tests }; if ($?) { ruff format --check src tests }
node --test vscode-extension/test/controller.test.js vscode-extension/test/extension.test.js
```

## Safe bootstrap

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]" ruff
.venv\Scripts\python -m agentforge doctor
```

- `agentforge doctor` makes no provider calls. `doctor --live` sends one small prompt per provider and counts
  against the call caps.
- Do not push, merge, tag or publish without owner approval.
- Never read, print, copy or commit credentials. Check whether a key variable is set only as a yes/no test.
- In PowerShell, do not use `&&`, `||` or `export`. Use `; if ($?) { ... }` and `$env:NAME = "value"`.
- Keep the AGENTS.md rules: English only, no runtime dependencies without approval, tests for every change, and
  no weakening of the safety properties.
