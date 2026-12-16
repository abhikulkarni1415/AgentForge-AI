# File generation performance

Date: 2026-12-16. Measured in the Linux cloud container, Python 3.13, with zero-latency fake providers (no live
provider call). Benchmark scripts: `kernel/critical-fix/bench_filegen.py` (before) and `bench_after.py` (after) in
the project files.

## How a "create a file" request ran before
VS Code Auto mode -> `lib.wantsChange` -> **full Task**:
1. Panel writes a task TOML; the test command is guessed: `git diff --check` for Markdown/text requests, but for
   anything else in a Python project `python -m pytest -q` (the **whole project test suite**).
2. `agentforge run`: idempotency check, new git worktree and branch.
3. M2 on: `task_context` updates the code index and retrieves code, memory and skills for the prompt.
4. **Provider call 1**: author session with edit tools (`acceptEdits`), up to `max_turns`, which writes the file.
5. Checkpoint commit, gates (scope, secret scan, the test command).
6. **Provider call 2**: independent reviewer (another provider) reads the diff.
7. On "changes", or a failed gate: a second author attempt and another review.
8. Panel auto-applies (`agentforge apply`, a local merge).

There was no local file generator for any format: every file, even user-supplied content, was written by an LLM.

## Stage times, before (fake providers, so provider time = 0)
| Stage | Small repo | 183-file repo, M2 on (cold) | Note |
|---|---|---|---|
| Worktree | 0.02 s | 0.04 s | |
| M2 context (index update + retrieval) | - | **0.55 s** (0.06 s warm) | irrelevant for a new data file |
| Gates with `git diff --check` | 0.09 s | 0.10 s | |
| Gates with the guessed `python -m pytest -q` | - | **75.5 s** (this repo, 441 tests) | runs for csv/json/html requests |
| Review step bookkeeping | 0.03 s | 0.04 s | plus a real reviewer call |
| Handoff | 0.04 s | 0.04 s | |
| Apply (merge) | 0.25 s | 0.24-0.29 s | |
| **Nexora total, no gate suite** | **0.60-0.62 s** | **0.72-1.26 s** | |
| Provider calls | 2 (author with tools + reviewer), up to 4 | same | |

Provider latency is not in the table. Earlier measurements on the owner's PC (2026-12-15): a trivial Claude
`-p` answer takes 2.9-3.8 s, Codex 4.6-4.9 s, FreeLLMAPI up to 47 s. An author session that reads and edits files
takes longer (not measured live); a one-file question used about 48.7k input tokens against 18k for a greeting.

## After: Artifact Fast Path
Auto mode sends a request that creates **one new** `txt`, `md`, `json`, `csv` or `html` file to
`agentforge artifact`, which skips author session, index retrieval, project tests and reviewer:
- content in a fenced block -> `artifact write` (deterministic, **0 provider calls**);
- otherwise -> `artifact generate`: **one** provider call, read-only, no tools (`--tools ""`), one turn, no MCP, and
  the prompt holds only the user's request (no repository text); the answer is written locally.

| Workload | Path | Nexora create | Apply | Total | Provider calls |
|---|---|---|---|---|---|
| Text file | write, cold | 0.33-0.34 s | 0.25 s | 0.59 s | 0 |
| Markdown report | write, warm | 0.30-0.35 s | 0.23-0.24 s | 0.53-0.59 s | 0 |
| CSV | write, warm | 0.30-0.34 s | 0.25 s | 0.55-0.59 s | 0 |
| JSON | write, warm | 0.29-0.35 s | 0.25 s | 0.55-0.60 s | 0 |
| AI-generated Markdown | generate (fake provider) | 0.35-0.38 s | 0.26 s | 0.61-0.64 s | 1 |

Inside `write`: validation 0.03 s, worktree + write + commit 0.20-0.25 s, checks (secret scan, scope, read-back)
0.06-0.08 s. Import time 0.06 s.

## Comparison (same workloads)
| | Before | After |
|---|---|---|
| Provider calls, user-supplied content | 2 (up to 4) | **0** |
| Provider calls, new content | 2 (up to 4) | **1** |
| Author tools | edit tools, multi-turn | none, 1 turn |
| Project test suite for csv/json/html | yes (75.5 s here) | no (format validation instead) |
| M2 index retrieval | yes (0.55 s cold) | no |
| Nexora's own time | 0.6-1.3 s + test suite | 0.53-0.64 s |

End-to-end time with real providers was **not measured** (no live call was approved in this run). Expected: user
content drops from "two provider runs (+ tests)" to about 0.6 s; new content drops to one tool-less provider call.

## Safety kept
Own worktree and branch, never the main folder before apply; apply is the owner's (Auto = standing consent, no
push); path checks (relative only, no `..`, no `.git`/`.agentforge`, no symlinked parent, inside the project); no
overwrite (`open(..., "x")`, tracked and untracked files refused); size limit 2 MB; UTF-8 and format validation;
secret scan and scope gate recorded in the ledger; the committed file is read back and must be byte-identical;
failure leaves the task `failed` and returns an error, never a success. Paid gate, eligibility and data-sharing
rules apply through `router.pick`/`router.eligible`. Cancel: the panel's Stop kills the CLI process as before.

## Formats
| Format | Before | After |
|---|---|---|
| TXT, Markdown, JSON, CSV, HTML | only via an LLM author Task | fast path with validation |
| PDF, DOCX, XLSX, PPTX, ZIP | not supported | not supported (needs new dependencies or a binary writer; not done without approval) |

Edits of existing files stay a Task, so a minor change is a diff by the author, not a full regeneration.

## Limits
- The HTML check is minimal (has tags). Generated HTML is not reviewed by a second provider; it is a new file
  that the owner applies.
- `generate` makes no retry: an invalid JSON/CSV answer fails with a clear message and no branch.
- The panel recognizes the request by words and one file name; anything else still runs as a Task.
