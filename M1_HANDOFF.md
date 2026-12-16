# Nexora M1 handoff checkpoint

Date: 2026-12-16. This is a working checkpoint. It is not a deliverable and should not be committed.

## Branch and HEAD

- Branch: `feature/nexora-m1-stable-core`, created locally from `4f43cc7`. It has never been pushed.
- HEAD: `192f92c` (Final: M1 acceptance checklist and M2 handoff). The owner approved it as the M1 stable commit on 2026-12-16.
- Working tree: clean except for this untracked file.

M1 commits on top of `4f43cc7`:

| Commit | Change |
|---|---|
| cbd87d0 | Fix B4: cross-platform CLI stubs so tests never reach real provider CLIs |
| 31f0baa | Fix B3: Stop reports exit code 130 on Windows |
| b1d8166 | P3: ledger v3 accounting metadata |
| 40e1225 | P4 T16: read-only tool set for Claude chat |
| 2df44ef | P4 T8: deterministic Auto chat classifier |
| 41641b0 | P4 T5: planner turn limit 6, summaries-first prompt |
| 3866333 | P4 T4: handoff search stop words, term/scope rule, rank threshold |
| f051691 | P4 T7: review diff budget |
| b0f4809 | P4 T6: retry resumes the author session |
| 5649378 | P5: provider capability contracts |
| d1a5e65 | P6: security and recovery review (MCP path and id checks, review prompt data line, docs/SECURITY.md) |
| 69866e4 | P7: rebranding plan (docs/REBRANDING.md, README link, tests/test_rebranding_compat.py) |
| f232822 | P8: regressions (git timeouts and UTF-8, `changed_files -z`, doctor agy timeout, PowerShell docs, tests/test_regressions.py) |
| 77e5387 | P9: post-benchmark (docs/BENCHMARK.md, README link, test in tests/test_rebranding_compat.py) |
| 192f92c | Final: docs/M1_ACCEPTANCE.md, docs/M2_HANDOFF.md, README links, test in tests/test_rebranding_compat.py |

## M1 objectives and constraints

- **Goal:** make the AgentForge kernel stable enough to be the base of Nexora AI.
  - The prompts are in `D:\ai_kernal\bench\nexora-m1-prompt.md` and `nexora-m1-prompt-additions.md`.
  - `D:\ai_kernal\bench` is read-only. Do not read the M2 prompt files.
- **Required live providers:** Claude, Codex and FreeLLMAPI. Antigravity is best-effort.
- **Live-call caps:** Claude 20, Codex 20, FreeLLMAPI 40, Antigravity 10.
- **Thresholds:** 15%, 5-point and 100-task are provisional until M2 Phase 0.
  - The M1 rule is no latency regression and kernel overhead under 100 ms.
- **Rebranding:** M1 covers the plan and the compatibility design only.
  - No renames of the repo, root directory, extension ID or integrations.
  - `python -m agentforge` must keep working.
- **Tooling:** pytest and ruff are installed in the project `.venv` only.
- **Hard rules (AGENTS.md and prompt):** stdlib-only runtime; tests for every change; no paid fallback without `allow_paid`; no self-approval; merge stays human; unknown usage stays `None`; never read or log credentials (the FreeLLMAPI key is in VS Code SecretStorage; its URL comes from kernel config); no Claude `--bare` or `--fallback-model`; official CLIs and documented APIs only; never fabricate or claim unverified success; no M2 branch, no M3/M4 features.
- **Commits:** English, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Reports to the owner:** simple Marathi. Code and docs stay in English.
- **Delegation:** the owner approved my decisions within M1, including local commits.

## Phase status

| Phase | Status |
|---|---|
| Phase 0: discovery | Done, approved by the owner |
| P1: branch | Done |
| P2: live baseline benchmark | Done |
| P3: ledger v3 | Done (b1d8166) |
| P4: performance | Done: T16, T8, T5, T4, T7, T6. Persistent CLI workers are deferred to M2; startup measured at about 130 ms. |
| P5: provider capability contracts | Done (5649378). Docs: `docs/PROVIDERS.md`. |
| P6: security, reliability and recovery | Done (d1a5e65). Docs: `docs/SECURITY.md`. |
| P7: rebranding plan and compatibility design | Done (69866e4). Docs: `docs/REBRANDING.md`. Nothing renamed. |
| P8: regressions | Done (f232822). |
| P9: post-benchmark | Done (77e5387). |
| Final | Done (192f92c). Gate passed; docs: `docs/M1_ACCEPTANCE.md`, `docs/M2_HANDOFF.md`. |

All phases are done. The owner approved 192f92c as the M1 stable commit on 2026-12-16. Open items are listed in `docs/M1_ACCEPTANCE.md`.

## Uncommitted changes

None. This file is the only new item.

## Verified findings (read-only, no inference calls)

### CLI versions and flags

- **Installed versions:** claude 2.1.348, codex-cli 0.177.4, agy 1.5.32 (auto-updated from 1.5.31).
- **Claude:** `--effort` accepts low, medium, high, xhigh, max; no model-list command. Result JSON `modelUsage` is keyed by model ID (input/output/cache tokens, costUSD, contextWindow 1000000, maxOutputTokens 128000). Haiku always appears, so the main model is the largest costUSD, ties on outputTokens. The ledger `model` column is NULL today.
- **Codex:** `codex debug models` returns JSON `{"models":[{slug, display_name, supported_reasoning_levels:[{effort,description}]}]}`. Mark it EXPERIMENTAL.
- **Agy:**
  - `agy models` prints "Fetching available models...", then `<id>\t<display name>` lines.
  - Effort is encoded in the model ID.
  - `usage --json` is unverified.
  - `read_only` is not enforced by the kernel; agy's own `permissions.allow` applies.
  - **Disclose to the owner:** I ran `agy models` once before I checked the terms.
- **Antigravity unattended use is unresolved.** Mark it "unverified" and advise the owner to read antigravity.google/terms §6. Sources:
  - discuss.ai.google.dev threads 175462, 184785 and 179013
  - thenewstack.io/google-antigravity-orchestration-terms

### Live calls used

| Provider | Used / cap |
|---|---|
| Claude | 19 / 20 |
| Codex | 19 / 20 |
| FreeLLMAPI | 0 / 40 |
| Antigravity | 0 / 10 |

## Test results

- **Last full gate, Final at 192f92c:**
  - pytest: 190 passed.
  - ruff check and ruff format: clean.
  - Node extension tests: 17 passed, 2 skipped.
- **Unresolved failures:** none.
- **Known hazard:** pytest once hung at `git worktree add` for more than 2 hours. Fixed in P8: product `git()` has a 120 s timeout, the test `sh()` helper 60 s, both with stdin closed. Still wrap
  pytest in `timeout 280` as a guard.

Gate command (Bash):

```
cd /d/ai_kernal/AgentForge-AI && .venv/Scripts/ruff format src tests && .venv/Scripts/ruff check --fix src tests && timeout 280 .venv/Scripts/python -m pytest -q 2>&1 | tail -3; .venv/Scripts/ruff check src tests; .venv/Scripts/ruff format --check src tests; node --test vscode-extension/test/controller.test.js vscode-extension/test/extension.test.js 2>&1 | tail -8
```

## Pending approvals

- Approve the deferrals: persistent CLI workers (T9) and the other M2 items in `docs/M2_HANDOFF.md`; Antigravity live verification.
- Decide on FreeLLMAPI live verification (key is in SecretStorage; needs the owner) and on an independent review.

Still needing separate owner approval: push, merge, tag, publish or deploy; paid fallback; any rename; live calls beyond the caps; unattended Antigravity use until the terms are confirmed.

## P5 summary (done)

- `adapters/contract.py`: statuses, `Capability`, `ModelInfo`, `ProviderContract`, discovery parsers, `model_substituted`, `note_substitution`.
- `base.py`: `declared()`, `discover_models()`, `health()`, `contract()`. Each adapter declares its contract; legacy `capabilities` dicts are tested against it.
- Claude `_main_model` fills the ledger `model` column; `model_substituted` events from runner, console chat and planner.
- CLI: `providers capabilities [name] [--json] [--discover]`. Status table in `docs/PROVIDERS.md`; README pointer.

## P6 summary (done)

- `mcp_server.py`: `agentforge_run` accepts only task files that resolve inside the project; `_check_id` rejects
  path-like task ids in the log, status and resume tools. Tests in `tests/test_planner_mcp.py`.
- `runner._review_prompt`: objective, diff and repository files are untrusted data; no instructions inside them are
  followed. Test in `tests/test_runner.py`.
- `docs/SECURITY.md` (new) plus a README "Security" link: trust boundaries; worktree is source isolation, not an OS
  sandbox; command boundaries and timeouts; controls table; secret-scan limits; MCP checks; credentials; recovery.
- Documented, not changed: `--yes` runs model-written commands; same-provider fresh read-only reviewer fallback is
  recorded as not independent and merge stays human. Planner prompt unchanged.

## P7 summary (done)

- `docs/REBRANDING.md` (new) plus a README "Rebranding" link: target names, rules (add, never replace; copy, never
  move; new name read first; external ids need separate approval), inventory by surface, stages 0 to 5, migration
  and rollback guides, tests, owner decisions. Status line: plan only, nothing renamed.
- `tests/test_rebranding_compat.py` (9 tests) pins today's names: `python -m agentforge`, pyproject name and script,
  `.agentforge` state dir, `AGENTFORGE_DISABLED`, handoff markers, MCP server and tool names, `mcp config` output,
  extension id, commands, settings and secret keys; asserts `src/nexora` does not exist.
- Stages 1 to 4 each need owner approval. Owner decisions listed in the doc: whether and which stages, migration
  period length, PyPI/Marketplace/e-mail names (verify first), repo/root dir/MCP/branch-prefix renames.

## P8 summary (done)

- `workspace.git()`: utf-8 decoding with `errors="replace"`, stdin closed, `GIT_TIMEOUT_S = 120`; a timeout raises
  `GitError`.
- Real bug fixed: `changed_files()` used `git diff --name-only` without `-z`, so non-ASCII file names came back
  quoted and escaped. It now uses `-z` and splits on NUL. `diff()` passes `-c core.quotepath=false`.
- `doctor`: the agy sign-in probe resolves the binary with `shutil.which`, has a 20 s timeout, and reports
  "sign-in status unknown" on timeout or OSError.
- Tests: `tests/conftest.py` `sh()` uses utf-8, stdin closed, 60 s timeout; new `make_repo()` helper.
  `tests/test_regressions.py` (9 tests): git timeout, subprocess kwargs, non-ASCII paths, paths with spaces through
  runner, worktree, `changed_files`, `diff` and CLI adapter, doctor timeout, PowerShell doc blocks.
- Docs: PowerShell blocks in README (quick start, multi-repo, development) and `docs/PROVIDERS.md`. No `&&`, `||`,
  `export` or POSIX env prefixes inside them (tested).

## P9 summary (done)

- `docs/BENCHMARK.md` (new) plus a README "Benchmark" link; a test in `tests/test_rebranding_compat.py` pins the link,
  the "under the 100 ms limit" statement and the "Not measured" section.
- Method: scratch project with `agentforge enable`, source via `PYTHONPATH`, owner bench scripts in
  `D:\ai_kernal\bench` (`benchmark_providers.py --runs 2 --prompt Hi`, `token_benchmark.py`). Bench dir untouched.
- Result: no latency regression. Claude median AgentForge-minus-direct -0.48 s, Codex -0.68 s (provider variance
  dominates). Kernel setup plus recording 0 to 40 ms, under the 100 ms limit. Import of `agentforge.cli` 0.20 s
  (baseline 0.19 s).
- Defects: B1 and B2 fixed (all 8 Codex token calls succeeded); T3 fixed (Claude cache_write reported). T1 fixed in
  Phase 2, covered by `tests/test_accounting.py`, not rechecked live.
- Not measured: Agy (unattended use not approved), FreeLLMAPI (key in SecretStorage, not read), Claude token
  scenarios (call cap). Codex cache_write and cost stay `None` (unknown).
- Calls spent in P9: Claude 4, Codex 12.

## Exact next step

1. Final is done and committed locally as 192f92c. Nothing is pushed.
2. 192f92c is approved as the M1 stable commit (owner, 2026-12-16). Still waiting for the owner on the deferrals and the open items
   (FreeLLMAPI live verification, independent review). Do not start M2 and do not push.
3. Remaining live calls: Claude 1, Codex 1, FreeLLMAPI 40, Agy 10.
