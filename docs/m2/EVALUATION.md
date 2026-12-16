# M2 benchmark, ablation and break-even report

Status: **offline measurements done; live ablation not run** (live provider calls are only possible on the owner's
machine; M1 caps had 1 Claude and 1 Codex call left). Nothing below is a measured token saving.

## Offline (no provider calls) — 2026-12-16, Linux, Python 3.13, this repository at cc06908
Command: `python -m agentforge eval offline docs\m2\eval-tasks.toml` (8 tasks; the tasks file is excluded from the
index).

| Task | Naive prompt (est. tokens) | M2 composed (est.) | Reduction |
|---|---|---|---|
| ledger-usage | 4,995 | 3,269 | 35% |
| router-paid | 5,196 | 1,669 | 68% |
| classify-chat | 5,270 | 2,898 | 45% |
| review-diff | 5,923 | 2,049 | 65% |
| secret-scan | 4,767 | 1,795 | 62% |
| mcp-path-check | 3,757 | 2,803 | 25% |
| worktree-timeout | 5,178 | 3,174 | 39% |
| multirepo-resume | 7,994 | 1,330 | 83% |

- Median estimated **context reduction 54%**; retrieval recall of expected files 8/8 (1.0).
- Index: 101 files in 0.28 s initial, 0.04 s no-change update, about 1.6 MB.
- Cache lookup overhead: about 0.4–0.7 ms per lookup.
- Caveats: estimates (4 bytes/token); the naive baseline pastes whole named files; tasks were written by the same
  agent that wrote the retrieval code (possible bias); small sample. This applies fully only to API adapters; for
  CLI agents it is only the composed prompt (2A.1). Context reduction is not net token savings.

## Live ablation plan (owner's machine; needs a call budget)

Arms: A direct (owner's `benchmark_providers.py`/`token_benchmark.py`), B M1 behaviour, C routing, D + retrieval,
E + memory/cache, F + compaction controller, G complete M2. Calls: 8 tasks × 6 arms = **48 calls per provider**
(cold cache), plus 8 per provider for a warm-cache run of arm G. Proposed: Claude 20 + Codex 20 (arms B, D, G only;
24 calls each would exceed 20, so 6 tasks per arm), FreeLLMAPI 40 (public prompts only).

```powershell
cd D:\ai_kernal\nexora-m2
foreach ($arm in "B","D","G") { .venv\Scripts\python -m agentforge eval live docs\m2\eval-tasks.toml --arm $arm --max-calls 6 }
.venv\Scripts\python -m agentforge eval report
```
`eval report` groups by arm and adapter kind, counts failed tasks and their tokens, and excludes unmeasured runs
(stating how many). Provider cache reads are already outside ledger input tokens, so they are not counted as savings.

## Break-even (Phase 14)
`break_even(investment, baseline_per_task, m2_per_task)` refuses to answer when the investment is unknown or the
saving is not positive. Today: **not computable** — the development tokens of this cloud session are not exposed
(unknown), and no comparable live runs exist. Runtime overheads measured: index 0.28 s initial / 0.04 s incremental,
cache lookup < 1 ms, Kernel overhead unchanged from M1 (no new per-call work on the lightweight path).

Proposed targets (owner to approve): ≥15% fewer measured tokens per verified task on API adapters; no critical
quality/security regression; ≤5-point quality margin; break-even within 100 tasks. If a target is missed: report it,
name the module, switch that stage off under `[m2]`.
