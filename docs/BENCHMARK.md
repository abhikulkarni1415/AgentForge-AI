# M1 post-benchmark

This report compares the M1 branch (`feature/nexora-m1-stable-core`) with the P2 live baseline of 2026-12-15. It was
measured on 2026-12-16 on the same Windows 11 machine.

**Result: M1 passes the latency rule.** AgentForge is not slower than calling the CLI directly. The Kernel's own work
per call (setup plus recording) took 0 to 40 ms in every live run, under the 100 ms limit.

## Method

- Scratch project: a new git repository with one commit and a short `README.md`, set up with
  `python -m agentforge enable` and the default config.
- The Kernel ran from this branch's source tree (`PYTHONPATH=<repo>/src`), not from an installed package.
- Scripts: the owner's benchmark scripts from the baseline. They were run unchanged and stayed outside this repository.
  - `benchmark_providers.py --runs 2 --prompt Hi` starts each CLI directly and then through AgentForge. It reports
    time to the first output, time to the first text and total time, plus the Kernel stage times and usage.
  - `token_benchmark.py` runs four scenarios per path: greeting, general question, reading one file, and a follow-up
    that resumes the session.
- Versions:

  | Component | Baseline (P2) | Post (P9) |
  |---|---|---|
  | AgentForge | 0.4.0.dev0 | 0.4.0.dev0 (M1 branch) |
  | claude | 2.1.348 | 2.1.348 |
  | codex-cli | 0.177.4 | 0.177.4 |
  | agy | 1.5.31 | 1.5.32 |

Live model calls are rationed for M1. The ration and the count used are in [Calls used](#calls-used).

## Startup

| Measurement | Baseline | Post |
|---|---|---|
| Python start | 0.03 s | 0.04 to 0.06 s |
| Python plus AgentForge import | 0.19 s | 0.20 s (median of 15), 0.22 s (in benchmark) |
| `claude --version` | 0.05 s | 0.05 s |
| `codex --version` | 0.08 s | 0.55 s (CLI only, AgentForge not involved) |

Each `python -m agentforge` command pays the import cost once per process, not once per provider call. It is within
noise of the baseline.

## Latency

All times are in seconds: time to first output / time to first text / total.

### Claude

| Path | Run | Baseline | Post |
|---|---|---|---|
| direct | cold | 0.45 / 1.56 / 2.94 | 1.22 / 2.73 / 4.17 |
| direct | warm | 0.42 / 1.47 / 2.91 | 0.48 / 1.50 / 2.89 |
| AgentForge | cold | 0.20 / 1.67 / 2.98 | 0.22 / 1.56 / 3.11 |
| AgentForge | warm | 0.20 / 1.84 / 3.30 | 0.22 / 1.52 / 2.98 |

Median difference, AgentForge minus direct: baseline +0.09 s, post −0.48 s.

Kernel stages after the change: setup 0.02 s; recording 0.00 to 0.02 s.

### Codex

| Path | Run | Baseline | Post |
|---|---|---|---|
| direct | cold | 0.89 / 3.39 / 4.77 | 3.01 / 6.53 / 9.03 |
| direct | warm | 0.33 / 3.62 / 4.92 | 0.47 / 5.56 / 8.02 |
| AgentForge | cold | 0.27 / 3.72 / 4.86 | 0.23 / 5.45 / 7.86 |
| AgentForge | warm | 0.19 / 3.41 / 4.55 | 0.23 / 5.53 / 7.83 |

Median difference, AgentForge minus direct: baseline −0.25 s, post −0.68 s.

Kernel stages after the change: setup 0.01 to 0.02 s; recording 0.00 to 0.02 s.

Codex was about 3 s slower on this day on both paths, including the direct one. The cause is the provider, not the
Kernel. The fair comparison is AgentForge against direct on the same day, and there AgentForge was faster.

### How to read the overhead

The first output comes earlier through AgentForge because the Kernel prints its own status line before the CLI
answers. That is why first output is not used as the rule. The rule uses two other measures:

- total time against the direct call;
- the Kernel's own stages, setup and recording, against 100 ms.

Both pass. The time from starting the CLI to its first event (about 0.5 s for Claude) belongs to the CLI and appears
in the direct path too.

## Tokens and usage (Codex)

Each cell shows input / cache read / output. All eight calls succeeded.

| Scenario | Direct | AgentForge |
|---|---|---|
| greeting | 14878 / 14720 / 13 | 158 / 14720 / 13 |
| general | 14888 / 14720 / 50 | 3240 / 11648 / 63 |
| one file | 29909 / 26533 / 79 | 305 / 29605 / 79 |
| follow-up | 44976 / 41551 / 103 | 354 / 44624 / 103 |

The two paths count input differently. Direct "input" includes cached tokens. AgentForge reports uncached input and
cache reads separately. The totals match: 158 + 14720 = 14878, and 3240 + 11648 = 14888. For the one-file and
follow-up scenarios the totals differ by one token. The Kernel adds no prompt tokens.

Codex does not report cache writes or cost. AgentForge records both as unknown (`None`) and does not guess zero.

## Baseline defects, rechecked

| Id | Baseline defect | Post |
|---|---|---|
| B1 | Codex one-file call through AgentForge crashed in the parser (Windows text decoding) | Fixed: the call succeeded |
| B2 | Codex follow-up (resume) failed on option order | Fixed: the follow-up succeeded on both paths |
| T1 | Claude cost through AgentForge was low and added up across follow-ups | Fixed in Phase 2; the latency runs show per-call cost (0.0153 and 0.0067 USD). Not rechecked in a follow-up run (see below) |
| T3 | Claude cache writes showed as unknown through AgentForge | Fixed: 3552 and 1372 cache-write tokens reported |

## Not measured

- **Antigravity (agy):** no model calls. Unattended Antigravity use needs owner approval and is not approved yet.
  The baseline showed that agy does not stream and does not report usage. Both are still recorded as unknown.
- **FreeLLMAPI:** no calls. The key is held in the editor's secret storage, and the benchmark needs it in an
  environment variable. The key was not read or copied to get around this.
- **Claude token scenarios:** skipped to stay within the Claude call ration. T1 in a follow-up run is therefore not
  rechecked live. `tests/test_accounting.py` covers it.

## Calls used

| Provider | Ration for M1 | Used in total | Used in P9 |
|---|---|---|---|
| Claude | 20 | 19 | 4 (latency) |
| Codex | 20 | 19 | 12 (4 latency, 8 tokens) |
| FreeLLMAPI | 40 | 0 | 0 |
| Antigravity | 10 | 0 | 0 |
