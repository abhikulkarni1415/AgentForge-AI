# M5 handoff: deep refinement (from the M1-M4 Core Engine)

Status: M5 has **not started**. There is no M5 branch. Nothing in M5 begins without the owner's approval. Status
evidence for M1-M4 is in [NEXORA_CORE_STATUS.md](NEXORA_CORE_STATUS.md).

## Base to start from (once approved)
- Recommended stable base: `02bb875` on `feature/nexora-m4-adaptive-core` (contains M1 `c5e2089`, M2 `8032a1f`,
  M3 `57ed97f`).
- Suggested branch name (not created): `feature/nexora-m5-refinement`, from the owner-approved M4 commit.
- Keep the stable M4 runtime in its own worktree and virtual environment ([docs/m4/WINDOWS_GUIDE.md](docs/m4/WINDOWS_GUIDE.md)).

## Entry conditions (close before M5 work starts)
| # | Item | Why | Needs |
|---|---|---|---|
| 1 | Windows run of the full suite, `m3-eval` and `m4-eval` at `02bb875` | M3 and M4 are Linux-only so far | Owner's PC, small Remote Control steps |
| 2 | Codex review of `8032a1f..02bb875` (or M3 and M4 separately) | No cross-vendor review of M3/M4 | 1-2 approved Codex calls |
| 3 | One live end-to-end smoke: `run` (Claude author, Codex reviewer) with `[m2]`, `[m3]`, `[m4]` on, then `learn sync` | The integrated engine was never run live | ~3 approved calls |
| 4 | Owner sign-off of stable M2, M3, M4 commits | Formal baseline | Owner |
| 5 | Call budget for measurement (M5 items 1, 3, 4, 7) | Every efficiency claim needs comparable live runs | Owner-approved budget per provider |

## M5 backlog
The full backlog is [docs/m4/M5_BACKLOG.md](docs/m4/M5_BACKLOG.md) (24 items: tokens, routing accuracy, reasoning
allocation, startup and persistent sessions, context assembly, compaction, indexing, graph traversal, GraphRAG,
memory, cache, delegation, workflow efficiency, connectors, learning overhead, database, CPU/RAM/disk, technical debt,
dependencies, security hardening, cross-platform reliability, experience capture). It still includes the M2 and M3
backlogs ([docs/m2/POST_M4_BACKLOG.md](docs/m2/POST_M4_BACKLOG.md), [docs/m3/M5_BACKLOG.md](docs/m3/M5_BACKLOG.md)).

Items added by the M1-M4 status review:

| # | Item | Evidence | Module | Proposed investigation | Hypothesis | Risk | Benchmark | Priority |
|---|---|---|---|---|---|---|---|---|
| 25 | `run` uses the M1 router, not M2/M4 routing | runner.py `router.pick` | runner, router, routing_policy | Route author and reviewer through `routing_policy.route` behind `[m2]`, keeping M1 behaviour when off | One routing path, data-sharing rule for `run` too | Behaviour change in `run` | Existing M1 tests unchanged + new tests | P1 |
| 26 | No production executor for M3 workflows and collaboration | `workflow run` refuses agent steps | cli_m3, workflow, collab | Bind agent steps to `run` (write) and `ask` (read-only) with budgets | Multi-agent workflows usable from the CLI | Cost, loops (bounded by collab limits) | 3 workflow fixtures live with a call cap | P1 |
| 27 | Experience is not captured automatically | `learn sync` is manual | cli, experience | Record after `run`/`ask` when learning is on | Complete learning data | Double recording (unique key prevents it) | rows vs tasks | P2 |
| 28 | Duplicated modules | NEXORA_CORE_STATUS §10 | skills/skill_engine, handoff forms, planners, eval harnesses, CLIs | Consolidate behind stable interfaces, one at a time | Less code, fewer divergences | Compatibility | Full regression unchanged | P3 |
| 29 | Pending verification debt | M1 gate #11, M2 fix review, FreeLLMAPI never live, agy terms | adapters | Close with approved calls; keep agy blocked until the terms allow unattended use | Trustworthy provider table | Spending calls | PROVIDERS.md statuses | P1 |
| 30 | VS Code extension: M2–M4 commands are a command-palette menu only (added in 0.5.0, output panel text) | extension 0.5.0 | vscode-extension | Webview views for recommendations, policies and knowledge instead of output text | Easier review of learning results | Owner-only actions must keep the confirmation | Node tests + manual VSIX check | P2 |

## Rules that carry over
Stdlib-only core; no paid fallback without `allow_paid`; no self-approval; data sharing before preference; unknown
usage stays `None`; merging stays human; learned policies are owner-activated; no claims of savings without
comparable measurement; never use `claude --bare`; keep Remote Control steps small (earlier compaction thrash).

## First steps once M5 is approved
1. Close entry conditions 1-4.
2. Agree the measurement budget and the target metrics (tokens per verified task, success rate, latency).
3. Start with P1 items: 1 (token attribution), 13 (cache isolation for measurement), 22/29 (review and provider
   verification), 23 (Windows), 25 (one routing path), 26 (workflow executor).
