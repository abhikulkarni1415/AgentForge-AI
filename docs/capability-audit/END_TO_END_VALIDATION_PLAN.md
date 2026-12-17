# End-to-End Validation Plan (Phase 9)

Design only. **No live provider call runs without an owner-approved budget.** Each scenario has an offline arm (fake adapter `adapters/fake.py`, fixtures) that runs in CI, and a live arm that runs only on the owner's Windows PC inside an approved budget.

Proposed live budget for the whole plan (owner to approve or change): Claude 12 calls, Codex 6 calls, FreeLLMAPI 4 calls, Antigravity 0 (blocked), ElevenLabs 1 generation (Scenario 8 only, optional).

| # | Scenario | Preconditions (batch) | Offline arm | Live arm | Pass criteria |
|---|---|---|---|---|---|
| 1 | GitHub bug → code → plan → edit → targeted tests → independent review → report | unified routing (B1), executor | fake author/reviewer on fixture repo with a failing test | Claude author, Codex reviewer, 1 issue from this repo copied locally (no GitHub write) | tests pass in worktree; reviewer different vendor; report artifact validated; ledger has every step |
| 2 | Multi-repo API change → impact doc + architecture diagram | artifact engine core (B3) | `m3_fixtures` two-repo fixture | 1 `ask` call | impact lists all callers (recall 1.0 on fixture); MD + Mermaid artifacts validated |
| 3 | Research approved topic → validated PDF | `[office]` extra, web policy | local-docs connector corpus | 1 Claude call with web search allowed for 3 owner-listed domains | PDF magic ok, all planned sections present, every claim has a source reference |
| 4 | Dataset → Excel with formulas and charts | `[office]` (+ `[data]` optional) | fixture CSV | 1 call for the content plan | workbook opens; formulas from allow-list only; chart present; injection guard test passes |
| 5 | PowerPoint from approved project info | `[office]` | fixture notes | 1 call | slide count = plan; titles match; no macros |
| 6 | Source project → ZIP | ZIP adapter | template project | 1 Task run | zip lists expected files; no `..`/absolute entries; tests inside pass |
| 7 | Resume interrupted workflow after compaction | PR 6 merged, executor | simulated compact_boundary + kill mid-step | 1 long chat on Claude crossing 60% window | fresh session started with handoff; workflow resumes from checkpoint; no repeated completed step; no thrash stop |
| 8 | Media connector → audio/video artifact | ElevenLabs connector approval | mocked connector | 1 speech generation (paid credits, optional) | file exists, duration > 0, metadata registered, data-sharing check logged |
| 9 | Reject unauthorized filesystem / connector action | permission rules (B2) | path traversal, symlink escape, unapproved MCP server, unlisted host | none needed | every attempt `denied` or `approval_required`, audit rows present, no file written |
| 10 | Switch providers mid-task preserving state and constraints | registry + routing | fake providers with differing capabilities | Claude → Codex handoff, 2 calls | structured handoff carries plan/state; provider lacking required capability never chosen; data-sharing rule respected |

## Execution order
1. Offline arms of all 10 in CI (Linux and Windows).
2. Scenario 9 on Windows (no calls).
3. Live arms 7, 1, 10, 2 (core proof).
4. Live arms 3-6 after the `[office]` extra is approved.
5. Scenario 8 last, only if the owner approves paid credits.

## Reporting
Each run writes `docs/m5/E2E_RESULTS.md` rows: scenario, platform, commit, provider calls used vs budget, tokens (T1-T3), pass/fail with evidence paths. A scenario is VERIFIED only with both arms passing on Windows.
