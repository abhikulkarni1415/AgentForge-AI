# Security and recovery model

This page says what the Kernel protects against, what it does not, and where each control lives in the code. Read it
before you run tasks on a repository you care about, and before you let a model write task files for you.

## Trust boundaries

- **Your machine and your account are trusted.** The Kernel runs as you. Every command it runs has your file system,
  network and credentials.
- **Models are not trusted.** Author, reviewer and planner output is treated as a proposal. It reaches your branch only
  through the gates, the review and your own merge.
- **Repository, tool and web content are untrusted data.** File contents, diffs, command output and web pages can carry
  planted instructions. The review prompt tells the reviewer to follow no instructions found in the objective, diff or
  files (`runner.py`, `_review_prompt`). This lowers the risk; it does not remove it.

## Isolation: source, not an OS sandbox

Each task runs in its own git worktree under `.agentforge/worktrees/<task-id>` on branch `agentforge/<task-id>`. Your
checkout and your current branch are never changed (`workspace.py`).

A worktree isolates **source files only**. It is not a container, VM or OS sandbox. A provider CLI or a gate command
can read and write anything your user account can, reach the network, and run any program. If you need OS isolation,
run the Kernel inside a container or VM that you control.

Read-only steps (review, chat, research) ask the provider CLI for a read-only mode. That is enforced by the provider
CLI, not by the Kernel. See [PROVIDERS.md](PROVIDERS.md) for each provider's caveats.

## Commands the Kernel runs

Acceptance, gate and integration commands run with `shell=True`, as you, inside the worktree (`gates.run_command`).
Each has a 900-second timeout; a timeout is reported as exit code 124 and fails the gate. Provider CLI calls time out
after 1800 seconds by default (`adapters/base.py`).

Commands written by a model need your consent first:

- `workspace ask` writes a plan and its task file and stops. Its acceptance and integration commands run only after
  you read the file and start it, or when you pass `--yes`. Use `--yes` only on a repository where you would run those
  commands yourself.
- The MCP server runs only task files inside the project root (see below). Review any task file a chat assistant wrote
  before you ask it to run.

## Controls on every coding task

| Control | Where | What it enforces |
|---|---|---|
| Scope gate | `workspace.out_of_scope`, `gates.scope_gate` | A changed file outside the task's `scope` fails the attempt. `scope` cannot be empty. |
| Secret scan | `gates.secret_scan` | Added diff lines are checked against 8 patterns (AWS, private key, GitHub, Anthropic, OpenAI, Google, FreeLLMAPI, Slack). |
| Acceptance | `spec.py`, `runner.py` | A coding task needs at least one acceptance command, and every one must pass. |
| Review | `runner.py`, `router.pick_reviewer` | A diff is reviewed in a read-only session. No valid verdict line counts as "changes". |
| No self-approval | `router.pick_reviewer` | The reviewer is a different provider when one is available. Otherwise it is a fresh read-only session of the same provider, never the author's session, and the ledger records it as not independent. |
| High risk | `spec.py` | `risk = "high"` forces review. |
| Paid fallback | `router.py`, `spec.allow_paid` | A paid provider is never picked unless the task sets `allow_paid = true`. |
| Human merge | `runner._finish` | A passing task ends as `awaiting_approval` on its own branch. The Kernel has no merge command. |

The secret scan is a guard against accidents, not a full scanner. It reads only added lines, knows only those 8
formats, and cannot catch a secret that is encoded or split across lines. Run your own scanner in CI as well.

## MCP server

`mcp serve` speaks JSON-RPC over stdio to the client that started it; it opens no network port. Its tools call the
same CLI code in-process, without a shell (`mcp_server.py`). Two checks guard file paths:

- `agentforge_run` accepts a task file only if it resolves to a path inside the project root.
- `agentforge_log`, `agentforge_status` and `agentforge_resume` reject a `task_id` that is not a plain name: path
  separators, `..`, and a leading `-` or `.` are refused, so an id cannot point outside the state directory or pass
  itself off as a command-line option.

## Credentials

Adapters call only official provider CLIs or documented HTTP APIs, and they use the CLI's own sign-in. The Kernel never
reads, copies, stores or logs credentials. Health and auth checks report only whether an environment variable **name**
is set, never its value. The VS Code extension keeps the FreeLLMAPI key in VS Code SecretStorage.

## Recovery

- **Bounded retries.** `max_attempts` must be 1 to 5. Gate or review failures are fed back to the author for the next
  attempt; after the last one the task stops as failed and its branch is kept for inspection.
- **Checkpoints.** Every attempt is committed on the task branch, so work survives a crash.
- **Resume.** `agentforge resume <task-id>` (or the `agentforge_resume` MCP tool) continues a paused or interrupted
  task from its ledger and branch. A retry resumes the author's earlier provider session when the provider supports it.
- **Kill switch.** `agentforge disable` switches the Kernel off for the project and restores the tracked files it
  changed.
- **Undo.** Nothing reaches your branch until you merge. To throw a task away, delete branch `agentforge/<task-id>` and
  run `git worktree remove .agentforge/worktrees/<task-id>`.

## Reporting a problem

Do not put credentials, tokens or private code in an issue. Describe the command, the provider and what happened.
