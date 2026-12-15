# Using AgentForge from the Claude Code or Codex chat (MCP)

The MCP server lets the chat panel of Claude Code or Codex in VS Code use the AgentForge Kernel. You type a
request in the chat as usual. The agent calls AgentForge tools to plan the change, start it in isolated
worktrees, and report the status. AgentForge never merges anything; you do that yourself.

When you do not want the Kernel, do nothing: without the MCP entry, Claude Code and Codex work as before.

## What you need

- Python 3.11 or newer.
- AgentForge installed: in the AgentForge folder run `pip install -e .`
- Claude Code and/or Codex already signed in (the VS Code extension or the CLI).
- A project folder: either one git repository, or a folder that holds several repositories.

On Windows, use `python -m agentforge ...` everywhere below. That works even when the `agentforge` command
is not on your PATH.

## Step 1. Prepare the project folder

**One repository:**

```
cd D:\code\my-app
python -m agentforge enable
```

**Several repositories in one folder** (for example `D:\MyWork` with `api`, `web`, `mobile`, `shared` inside):

```
cd D:\MyWork
python -m agentforge workspace init api web mobile shared
python -m agentforge workspace list
```

`workspace init` writes `.agentforge\config.toml` in `D:\MyWork` and changes nothing inside the repositories.
Names are taken from the folder names; use `--name` to choose others.

## Step 2. Connect Claude Code

In the same folder run:

```
python -m agentforge mcp config --write
```

This writes `.mcp.json` in the folder. It contains the full path of your Python and of the folder, so the
server always starts in the right place. Open the folder in VS Code (or restart the Claude Code panel). The
first time, Claude Code asks you to approve the project's MCP server: approve `agentforge`.

To check: type `/mcp` in the Claude Code chat. `agentforge` should be listed as connected.

Alternative without a file: `claude mcp add agentforge -- python -m agentforge -C D:\MyWork mcp serve`

## Step 3. Connect Codex

Codex reads `~/.codex/config.toml` (on Windows `C:\Users\<you>\.codex\config.toml`). The Codex CLI and the
Codex VS Code extension share this file. Run:

```
python -m agentforge mcp config
```

and copy the printed `[mcp_servers.agentforge]` block into that file. It looks like this:

```toml
[mcp_servers.agentforge]
command = "C:\\Python312\\python.exe"
args = ["-m", "agentforge", "-C", "D:\\MyWork", "mcp", "serve"]
tool_timeout_sec = 900
```

Keep `tool_timeout_sec = 900`: planning makes one model call, and Codex's default limit is 60 seconds.
Restart the Codex panel afterwards.

## Step 4. Use it from the chat

Write to the agent in plain language. Examples:

- "Use AgentForge to plan: add OTP to login in the API and the web app."
  The agent calls `agentforge_plan`. You get a plan that says which repositories change, what each part does,
  and which test commands prove it. Repositories that need no change are left out. The plan is saved as
  `.agentforge\plans\<id>.toml`; you can open and edit it.
- "Looks good, run that plan with AgentForge."
  The agent calls `agentforge_run`. The run starts in the background and the tool answers at once with the
  task id.
- "What is the AgentForge status?" / "Show me the AgentForge log for add-otp-login-1a2b3c."
- "Resume the paused AgentForge task."
- "Search AgentForge handoffs for login." This finds notes from earlier verified tasks.

Your MCP client asks you to approve each tool call unless you have allowed it. Approve `agentforge_plan`
freely (it only reads). Approve `agentforge_run` only for a plan you have read.

## What happens during a run

1. Each repository gets its own worktree under `.agentforge\worktrees\` and the same branch name,
   `agentforge/<id>`. Your normal checkout is not touched.
2. Repositories run in order. Later ones see what earlier ones changed.
3. Each part must pass its own test commands. After that come the cross-repository integration checks, and
   then one independent review of the combined diff.
4. If something fails, the feedback goes back to the repository concerned, for a limited number of rounds.
5. If a provider hits its quota or needs a sign-in, the task pauses. Ask the agent to resume it later.
6. At the end each repository has branch `agentforge/<id>` with status `awaiting_approval`. Review it and
   merge it yourself.

## Tools

| Tool | What it does | Changes anything? |
| --- | --- | --- |
| `agentforge_repos` | Says whether this is one repository or a workspace, and lists the repositories | no |
| `agentforge_status` | Lists tasks with status, branch and tokens, or shows one task's steps | no |
| `agentforge_handoff_search` | Searches notes from earlier verified tasks | no |
| `agentforge_log` | Shows the end of a background run's log | no |
| `agentforge_plan` | Writes a plan file from a request (workspace only); one read-only model call | writes the plan file |
| `agentforge_run` | Starts a task file or plan in the background | yes: worktrees and branches |
| `agentforge_resume` | Resumes a paused task in the background | yes: worktrees and branches |

## Switching it off

- For one chat session: deny the tool calls, or turn the server off in `/mcp`.
- For a project: delete the `agentforge` entry from `.mcp.json` (Claude Code) or from `config.toml` (Codex).
  For a single repository you can also run `python -m agentforge disable`.

## Troubleshooting

- **Server not listed or "failed" in `/mcp`:** run the command from `.mcp.json` yourself, for example
  `python -m agentforge -C D:\MyWork mcp serve`. It should wait silently; press Ctrl+C to stop it. An error
  printed there tells you what is wrong (usually the wrong Python, or AgentForge not installed in it).
- **"is not a multi-repo workspace":** run `workspace init` in the folder first (step 1).
- **Planning times out in Codex:** raise `tool_timeout_sec`.
- **"already running":** a run for that task is still going. Watch it with the status and log tools.
- **Logs** of background runs are in `.agentforge\logs\<task id>.log`.

## Protocol details

The server speaks MCP over stdio with the Python standard library only. It supports protocol `2026-07-28`
(`server/discover`, per-request `_meta`) and the older `initialize` handshake (`2025-11-25` back to
`2024-11-05`), so current and older clients both work. Every line on stdout is a JSON-RPC message; logs go to
`.agentforge\logs`.
