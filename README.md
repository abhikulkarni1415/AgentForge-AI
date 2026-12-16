# AgentForge Kernel

The Kernel runs official coding-agent CLIs (Claude Code, Codex CLI, Antigravity CLI) and an optional
OpenAI-compatible free endpoint (FreeLLMAPI) as **measured, isolated, gated** tasks. It is the bootstrap core
of AgentForge AI: later Kernel versions and the rest of the platform are built with earlier stable versions.

Status: **v0.1 development build.** All logic is covered by tests that use a fake provider and documented JSON
output shapes. The real Claude, Codex and Antigravity adapters have not yet been run against live accounts:
run `agentforge doctor --live` on your machine to verify them.

## What a task run does

1. Validates a TaskSpec (objective, allowed paths, acceptance commands, risk, attempts).
2. Creates a git worktree and branch `agentforge/<task-id>` from the current commit. Your checkout is never touched.
3. Routes the task to an eligible provider by role. Paid providers are never used unless the task sets `allow_paid`.
4. Runs the provider headlessly and records its token usage in the ledger. Unknown usage is stored as unknown, not zero.
5. Commits a checkpoint, then runs gates outside the agent: scope check, secret scan, your acceptance commands.
6. On failure, retries with only the gate output as feedback (bounded by `max_attempts`).
7. Asks a different provider (or a fresh read-only session) to review the diff. The author never approves itself.
8. Writes a compact handoff for future tasks and stops at `awaiting_approval`. **Merging is always a human action.**

A later task's prompt gets an earlier handoff only when that handoff changed a file inside the task's scope, or when it
shares at least two meaningful words with the objective and ranks within half of the best match. Common words and handoff
boilerplate (task, files, gates, review, merge, ...) never count, and a catch-all scope such as `**` matches nothing.
`agentforge handoff search` stays lenient: any meaningful word may match.

The reviewer gets a diff of up to 8,000 characters whole. A larger diff becomes the `git diff --stat` summary plus the
full hunks of as many files as fit a 60,000-character budget. Lock files and generated or vendored files are left out.
Files that touch auth, secrets, CI, permissions, crypto, containers or dependency manifests are always inlined.
Every file left out is named, with the reason and its line counts, and the reviewer is told to open it read-only in the
worktree. The secret scan still reads the full diff.

When a gate or the reviewer sends a task back, and the same author provider supports session resume, the retry
continues that provider's last finished author session with a short follow-up prompt: the feedback, the scope and the
acceptance commands. If the resumed call fails, the attempt starts again in a fresh session with the full prompt. An
author step that failed or was interrupted is never resumed. The review always runs in a fresh, read-only session.

Quota, sign-in and timeout errors pause the task; `agentforge resume <id>` continues from the last checkpoint.

When a task is verified, `agentforge apply <id> --yes` writes its changes into your folder as **uncommitted
changes** (the VS Code panel shows this as **Apply to my folder**). Nothing is committed and nothing is pushed: the
changes show in your editor's Source Control (changed files as modified, new files as untracked), and you review and
commit them yourself. Apply needs `--yes`, is not offered to agents over MCP, keeps your own unrelated edits, and is
all or nothing: if the changes do not apply cleanly (you edited the same lines), nothing changes.
`agentforge unapply <id> --yes` takes them back out again (refused when you edited those files since; then use Source
Control's Discard). The old behaviour, a merge commit, is `apply --commit` or `[apply] mode = "commit"` in
`.agentforge/config.toml`; unapply of such a commit removes it while it is your newest commit (`git reset --keep`) and
reverts it after newer commits.

To take only part of a task, `agentforge changes <id>` lists its files with line counts and
`agentforge apply <id> --yes --files <path> ...` brings in just those (all or nothing: if one file does
not apply cleanly, nothing changes). `agentforge checkpoints <id>` lists the commit of each attempt. VS Code: **Choose
files…** under a verified task, **Undo apply** after an apply, and both in the task list. **Review changes** shows
each changed file in VS Code's diff editor (your branch on the left, the task on the right) with Accept all, Accept
chosen files and Reject; the chat also lists the changed files of a verified task, and a click opens the diff.

`agentforge cancel <id>` stops a task. A background run (started over MCP) ends at once together with its provider
processes; a run in another terminal stops before its next step. The task becomes `cancelled`, its branch and
worktree are kept, and `agentforge resume <id>` continues it. VS Code: **Cancel Task** in the task list, or Stop
while a task runs. MCP clients get `agentforge_cancel`.

Project permission rules in `.agentforge/config.toml` apply to every provider run (tasks, chat, ask, plan,
artifact generation):

```toml
[permissions]
web = "deny"          # no web search/fetch: Claude --disallowedTools WebFetch WebSearch, Codex -c web_search="disabled"
mcp = "deny"          # no MCP servers: Claude --strict-mcp-config (Codex has no per-run switch, so it is skipped)
sandbox = "required"  # file-changing runs only on a provider with an OS command sandbox (Codex --sandbox)
```

A provider that cannot enforce a rule is never chosen, and naming it explicitly is refused; nothing is emulated.
`agentforge permissions` shows the rules and which providers can honour them. Defaults (`allow`, `allow`,
`provider`) keep the previous behaviour.

Provider features for one chat message, each passed through a documented CLI option and only to a provider that
declares it (`agentforge providers registry` shows `input.image`, `output.json_schema`, `session.fork`,
`budget.max_usd`, `tools.web_search`). With Auto, routing picks a provider that has the feature; a named provider
without it is refused.

```bash
agentforge chat "what is wrong in this screenshot?" --image shot.png      # Codex --image
agentforge chat "list the endpoints" --json-schema schema.json           # Claude --json-schema, Codex --output-schema
agentforge chat "latest release notes of X?" --search                    # Codex web_search="live"; Claude WebSearch
agentforge chat "try another approach" --resume <id> --fork              # Claude --fork-session
agentforge chat "summarize" --max-budget-usd 0.20                        # Claude --max-budget-usd
```

VS Code: the **web** checkbox and the image button beside the send button.

`agentforge artifact` also creates XML, SVG, YAML and Mermaid (`.mmd`) files and zips:
`agentforge artifact zip dist/src.zip src README.md` packs tracked files only, with fixed timestamps.
XML/SVG refuse DTDs and entity declarations; SVG refuses scripts and event handlers. YAML is fully checked when
PyYAML is installed, otherwise only basically (`validation: basic`); Mermaid gets a basic check.
`--replace` makes a new version of an existing tracked file; `agentforge artifact list` shows every version.

Office files (DOCX, XLSX, PPTX, PDF) need the optional extra: `pip install "agentforge-kernel[office]"`
(python-docx, openpyxl, python-pptx, reportlab; the core stays standard-library only). They are built from a small
JSON spec, `agentforge artifact build report.docx --from spec.json`, or generated with one provider call
(`artifact generate deck.pptx "five slides on ..."`), which returns the spec. No macros or embedded objects; xlsx
cells that would run as formulas become text; PDF output is reproducible and gets a basic structural check.

Workflows with agent steps run with `--agents` (they call providers):
`agentforge workflow run bug-fix --agents --run-id fix-1 --inputs '{"request": "...", "acceptance": ["pytest -q"]}'`.
An agent that may write files runs as a Task (own worktree and branch; later authored steps start from the previous
one's commit); a read-only agent makes one routed provider call; the reviewer sees the run's combined diff and is
never the provider that wrote it. Approval steps stop the run: `workflow resume ... --agents --approve <step>`.
`--max-agent-steps` (default 8) caps the agent steps of one run. VS Code: **Run a Workflow with Agents**.

External MCP servers (Nexora as an MCP client), configured by the owner:

```toml
[mcp_servers.docs]
command = ["npx", "-y", "@acme/docs-mcp"]  # no shell
env = ["DOCS_TOKEN"]                        # variables passed through; values are never read or logged
allow_tools = ["search"]                    # optional allow-list
```

`agentforge mcp-client tools docs` lists the tools; `agentforge mcp-client call docs search --args '{"q": "x"}'`
calls one. A tool the server does not mark read-only needs `--yes`; output is returned as data; `[permissions]
mcp = "deny"` blocks the client too.

Task hooks run the owner's commands: `[hooks] pre_task = [...]` (task worktree, before the run; a failure pauses
the task before any provider call), `post_task = [...]` (after the run, with `AGENTFORGE_TASK_STATUS`),
`post_apply = [...]` (project folder, after `agentforge apply`). Hooks come from the project config, like
acceptance commands: only use a config you trust.

## Quick start

```bash
pip install -e .            # Python 3.11+, no runtime dependencies
cd /path/to/your/project    # any git repository
agentforge enable           # creates .agentforge/ (git-ignored via .git/info/exclude)
agentforge doctor           # which CLIs are installed and signed in
agentforge doctor --live    # one tiny prompt per provider; uses a little quota
agentforge run task.toml --tag arm:kernel
agentforge status <task-id>
agentforge bench            # tokens and cost per verified task, by arm tag
agentforge handoff search "billing rounding"
agentforge disable          # tracked files return to their exact state before enable
```

On Windows, if `agentforge` is "not recognized", the Python Scripts folder is not on PATH: use
`python -m agentforge <command>` instead (for example `python -m agentforge enable`).

The same steps in Windows PowerShell (5.1 or 7). Quote paths that contain spaces:

```powershell
pip install -e .
Set-Location "D:\My Projects\my app"      # any git repository; quotes keep the spaces
python -m agentforge enable
python -m agentforge doctor
python -m agentforge run task.toml --tag arm:kernel
python -m agentforge status <task-id>
python -m agentforge disable
```

Set `AGENTFORGE_DISABLED=1` to switch the Kernel off for one shell session without touching the project.
`agentforge enable --instructions` also adds a clearly marked block to AGENTS.md, CLAUDE.md and GEMINI.md;
`disable` removes it byte-for-byte.

## Task file

```toml
[task]
id = "fix-invoice-rounding"
objective = "Invoice totals must round half-up to 2 decimals. Add a regression test."
kind = "coding"                 # coding | review | research | summaries
scope = ["src/billing/**", "tests/billing/**"]
acceptance = ["pytest -q tests/billing"]
risk = "medium"                 # low | medium | high (high always requires review)
max_attempts = 2
```

## Provider configuration

`.agentforge/config.toml` sets each provider's role, turn cap and timeout, and the routing order per role.
Defaults follow the approved plan: Claude for coding, Codex for review, Antigravity for research, FreeLLMAPI
(off by default) for summaries. Sign in to each CLI yourself; the Kernel never reads or stores credentials.

Chat (`agentforge chat`, used by the VS Code panel) has its own speed settings so quick questions stay quick:
at most 8 tool turns, Sonnet for Claude, low reasoning effort for Codex, and Claude started without MCP servers and with read-only tools
(`Read,Grep,Glob`: chat answers questions about code; tasks change it).
Change them per provider with `agentforge providers speed NAME [--model M] [--turns N] [--effort low|medium|high]
[--fast-start on|off] [--tools LIST]`; `default` as a model, effort or tool list removes the setting, and
`--tools ""` gives chat no tools at all. Tasks keep the normal settings.
`agentforge chat --stream` prints JSON lines as the provider works: `start`, `text` (answer deltas), `tool`
(for example `Read src/app.py`), `turn`, `status`, and finally `done` with the answer, usage and `elapsed_s`.

Chat with provider `auto` (the default) sorts each message without a model call. A short message (up to 200
characters and 3 lines) with no sign of code goes to a provider that only answers text: the `chat` routing role
when set (`[routing] chat = ["freellmapi"]`), otherwise text-only providers in `summaries` order. Everything
else, and anything in doubt, goes to the `plan` providers, which can read the project. A switched-off, missing
or paid provider is never picked this way, and a message that continues a session stays with that provider.
The `start` and `done` events and the result carry `route`: `text`, `code`, or `null` for a provider named
explicitly. The VS Code panel stays on the last provider only while that provider has a session to continue.

A text-only provider such as FreeLLMAPI can also be the task reviewer: put it first in `[routing] review`. The
reviewer gets the diff in its prompt, so the data-sharing rule applies: a `third_party` reviewer is skipped (the
next reviewer in the list is used) unless the project sets `[data_sharing] allow_third_party_code = true`.
Secrets never go to it. It cannot be a task author, because it cannot edit files.

## Multi-repo workspace

Use this when one change spans several repositories (for example an API, a web client and a shared library).

```bash
mkdir my-workspace && cd my-workspace
python -m agentforge workspace init ../api ../web ../shared   # or paths inside this folder
python -m agentforge workspace list
python -m agentforge workspace run change.toml
python -m agentforge workspace status api-v2
python -m agentforge workspace resume api-v2                 # after a quota or sign-in pause
```

In Windows PowerShell 5.1, `&&` is not available; run the first line as two commands:

```powershell
New-Item -ItemType Directory -Force my-workspace | Out-Null; Set-Location my-workspace
python -m agentforge workspace init ..\api ..\web ..\shared
python -m agentforge workspace run change.toml
```

The workspace folder does not need to be a git repository. `init` writes `.agentforge/config.toml` in it with a
`[repos.<name>]` entry per repository and changes nothing inside the repositories. Use `--name` to pick short names.

```toml
[task]
id = "api-v2"
objective = "Move the API to version 2 and update the web client to match."
integration = ["python check_contract.py"]   # runs from the workspace folder, after every repo passes

[[task.repos]]
name = "api"
objective = "Bump the API to version 2."
scope = ["src/**", "tests/**"]
acceptance = ["pytest -q"]

[[task.repos]]
name = "web"
objective = "Use API version 2 in the client."
acceptance = ["npm test"]
```

How it runs:

1. Repositories run in the listed order. Each one gets an ordinary task (`api-v2--api`, `api-v2--web`) with its own
   worktree, checkpoints and gates, and all of them use the same branch name, `agentforge/api-v2`.
2. Later repositories see the handoffs of earlier ones, so the web part knows what the API part changed.
3. Integration commands run once every repository passes. Each worktree path is in an environment variable:
   `AGENTFORGE_API_DIR`, `AGENTFORGE_WEB_DIR`, and so on.
4. One independent reviewer reads the combined diff of all repositories, read-only.
5. Integration failures go back to every repository; review issues go only to the repositories they name. Rounds are
   bounded by `max_rounds` (default 2).
6. If a repository pauses (quota, sign-in, timeout) the whole task pauses; `resume` skips repositories that are done.
7. Nothing is merged. Each repository ends with branch `agentforge/<id>` awaiting your review and merge.

## Four ways to use it

| Way | Where you work | Start with |
| --- | --- | --- |
| 1. CLI, one repository | terminal | `python -m agentforge enable`, then `run task.toml` |
| 2. CLI, multi-repo workspace | terminal | `workspace init ...`, then `workspace ask "..."` or `workspace run plan.toml` |
| 3. MCP server | the Claude Code or Codex chat in VS Code | `python -m agentforge mcp config --write` |
| 4. VS Code extension | status bar, Explorer view, command palette | [vscode-extension/README.md](vscode-extension/README.md) |

All of them use the same Kernel, ledger and safety rules. Switching a project off leaves Claude Code and Codex unchanged.

### Plan from one request (`workspace ask`)

```bash
python -m agentforge workspace ask "Add OTP to login in the API and the web app"
```

One read-only model call (routing role `plan`) reads a short summary of every repository and writes
`.agentforge/plans/<id>.toml`: which repositories change, what each part is, and which commands prove it.
Repositories that need no change are left out. Nothing runs until you run that file (or pass `--yes`).

The planning call is told to rely on those summaries and gets at most 6 tool turns, not the provider's coding
limit (`max_turns`). Set `plan_max_turns = <1-100>` under a provider to change it. Only the Claude CLI enforces a
turn limit today (`--max-turns`); for the other providers the summaries-first instruction is the only limit.

### Provider capabilities

`python -m agentforge providers capabilities [name] [--json] [--discover]` shows what each provider supports.
The status table and the provider caveats are in [docs/PROVIDERS.md](docs/PROVIDERS.md).

### MCP server

`python -m agentforge mcp serve` lets the Claude Code or Codex chat call the Kernel. The full setup and usage guide,
including Windows steps, is in [docs/MCP.md](docs/MCP.md).

### Security

A worktree isolates source files, not your machine: commands run as you. What the Kernel enforces, what it does not,
and how to recover are in [docs/SECURITY.md](docs/SECURITY.md).

### Rebranding

The planned move to the Nexora AI name is documented, but nothing has been renamed yet. The migration plan, the
compatibility rules and the rollback guide are in [docs/REBRANDING.md](docs/REBRANDING.md).

### Benchmark

The M1 post-benchmark against the P2 live baseline, including the Kernel overhead and what was not measured, is in
[docs/BENCHMARK.md](docs/BENCHMARK.md).

### M1 acceptance

The M1 acceptance checklist, with each gate's state and the open items, is in
[docs/M1_ACCEPTANCE.md](docs/M1_ACCEPTANCE.md).

### M2 handoff

What M2 starts from, including the provider interfaces, the usage semantics and the known limitations, is in
[docs/M2_HANDOFF.md](docs/M2_HANDOFF.md).

## Nexora M2 (intelligent core)

M2 adds a model registry, deterministic routing with data-sharing rules, budgets, a local index, a context budget and
anti-thrashing controller, memory, an analysis cache and an `ask` pipeline. It is off by default (`[m2] enabled`).
Start at [docs/m2/ARCHITECTURE.md](docs/m2/ARCHITECTURE.md); acceptance status in
[docs/m2/M2_ACCEPTANCE.md](docs/m2/M2_ACCEPTANCE.md); M3 handoff in [docs/M3_HANDOFF.md](docs/M3_HANDOFF.md).

```powershell
python -m agentforge ask "why does add() in src\calc.py fail?" --explain
python -m agentforge context status
python -m agentforge eval offline docs\m2\eval-tasks.toml
```

## Development

```bash
pip install -e '.[dev]' ruff
pytest -q && ruff check src tests && ruff format --check src tests
```

In Windows PowerShell 5.1 (no `&&`):

```powershell
pip install -e ".[dev]" ruff
pytest -q; if ($?) { ruff check src tests }; if ($?) { ruff format --check src tests }
```

Architecture and decisions: see the AgentForge bootstrap-first Core Engine architecture proposal.

## Nexora M3 (knowledge core)

M3 adds a versioned knowledge graph, GraphRAG retrieval, evidence-backed impact analysis, cross-repo links, an agent
registry, bounded collaboration, skills, workflows with approvals and checkpoints, connectors, domain plugins and
knowledge lifecycle tools. The core stays stdlib only, and none of these commands calls a model.
Start at [docs/m3/ARCHITECTURE.md](docs/m3/ARCHITECTURE.md). Acceptance is in
[docs/m3/M3_ACCEPTANCE.md](docs/m3/M3_ACCEPTANCE.md) and the M4 handoff in [docs/M4_HANDOFF.md](docs/M4_HANDOFF.md).

```powershell
python -m agentforge graph update
python -m agentforge graph query "which tests cover order_total?"
python -m agentforge impact fetch_orders
python -m agentforge plan "fix the bug in discount"
python -m agentforge m3-eval
```

## Nexora M4 (adaptive intelligence, human-governed)

M4 records verified task experience (from the existing ledger), classifies outcomes and failures, and recommends
better routing, retrieval, workflows and skills. Recommendations are explained and stay in shadow mode until the
owner activates a versioned policy; improvement proposals follow a 15-stage lifecycle with owner approvals and
independent review. Learning and scheduled jobs are off by default (`[m4] enabled = true` turns learning on). No
model is trained, nothing is installed, and none of these commands calls a model.
Start at [docs/m4/ARCHITECTURE.md](docs/m4/ARCHITECTURE.md); acceptance is in
[docs/m4/M4_ACCEPTANCE.md](docs/m4/M4_ACCEPTANCE.md) and the status in [docs/M4_HANDOFF.md](docs/M4_HANDOFF.md).

```powershell
python -m agentforge learn sync
python -m agentforge failures
python -m agentforge recommend routing --task-class code:normal
python -m agentforge adapt "fix the bug in discount"
python -m agentforge m4-eval
```
