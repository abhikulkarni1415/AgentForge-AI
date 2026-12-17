# AgentForge Kernel for VS Code

This extension puts buttons on the AgentForge Kernel. It does not write code itself and it never merges. It
only runs the AgentForge command line (`python -m agentforge ...`) and shows you the results.

When AgentForge is off for a folder, the extension does nothing there, and Claude Code and Codex work exactly as
before.

## What you get

### 1. The AgentForge panel (right side bar, next to Claude Code and Codex, `Ctrl+Alt+A`)

A chat panel in the right-hand Secondary Side Bar, as a tab next to Chat, Claude Code and Codex, with the
AgentForge anvil logo. It has three tabs. If the right side bar is closed, press `Ctrl+Alt+A` or click the anvil
icon in the left activity bar → Open AgentForge Chat.

**Chat**
- Type a message and press Enter (Shift+Enter for a new line). Esc stops a running request.
- **Mode** picker:
  - **Ask · read-only**: the provider can read the project but cannot change any file.
  - **Plan · across repos**: in a multi-repo workspace, turns your request into a plan with a **Run this plan**
    button. Nothing runs before you click it.
  - **Task · isolated worktree**: changes code on branch `agentforge/<id>` in a separate worktree, runs your test
    command, gets an independent review, and stops for you. There is no test box: the panel uses the project's own test command when it finds one
    (`npm test`, `npm run build`, `python -m pytest -q`, `cargo test`, `go test ./...`); when there is none (for
    example a Markdown-only change), the task is checked by the independent review and `git diff --check` only. When the task is
    verified, the chat lists the changed files (click one for its diff). **Review changes** opens each file in VS
    Code's diff editor with Accept all / Accept chosen files / Reject. **Apply to my folder** writes the changes into
    your folder as uncommitted changes: they appear in Source Control and you commit them yourself. Nothing is
    committed or pushed for you; **Undo apply** takes them back out. A conflict with your own edits leaves your folder
    unchanged. In a workspace, Task makes a plan first.
  - **Create file · one new file**: enter a repository-relative path such as `docs/usage.md` and describe what
    the file should contain. To save your own content directly, paste a single fenced code block instead of a
    description. After Git applies the file, use **Open file** or **Undo apply**. If applying fails, use
    **Review changes** to inspect the saved result or **Retry apply** to try again.
  - **Auto · answer or change files** (the default): questions use Ask. Requests for a single new Markdown,
    HTML, CSV, or other supported file use Create file. Quote a path that contains spaces. Other change
    requests use Task and apply after tests and independent review pass. Auto applies uncommitted changes
    in Source Control and offers **Undo apply**.
- **Independent review** (setting `agentforge.independentReview`, on by default): a second provider reviews each Task before it counts as verified. Turn it off for faster, cheaper tasks; then only the tests and checks run. Changes still arrive uncommitted for you to review and commit.
- **Provider** picker: Auto, or any switched-on provider (claude, codex, agy, freellmapi, or ones you add).
  Follow-up messages continue the same provider conversation.
- **＠** adds the open file, or the selected lines, to your message. You can also select code in the editor and
  press `Ctrl+Alt+K`, or right-click → Add Selection to AgentForge Chat.
- **Chats**: the list at the top keeps your earlier chats for this folder. ＋ starts a new chat, 🗑 deletes one.
- While a provider works you see a status line such as `✻ Forging… (12s · claude · Esc to stop)`.
- Answers **stream in** word by word (Claude, Codex, FreeLLMAPI). Above the answer you see what the provider is
  doing, for example `⎿ Read src/calc.py` or `⎿ shell rg login`. When it finishes, these steps fold into
  "N steps", which you can open.
- Each answer shows which provider and model answered, **how long it took** (for example `9.4s · first 2.1s`:
  the whole answer, and when the first words appeared) and how many tokens it used, with a copy button.
- Slash commands: `/help`, `/clear`, `/plan <request>`, `/task <request>`, `/status`, `/usage`, `/providers`.
- **Tokens** button at the bottom opens the Usage tab.

**Providers**
- One card per provider, with an on/off switch, a status dot (green: ready, orange: needs setup, grey: off) and
  buttons:
  - **Claude Code, Codex, Antigravity**: **Sign in** opens a terminal with the provider's own official sign-in
    (`claude` then `/login`, `codex login`, `agy login`). AgentForge never sees those credentials. If the CLI is
    missing, **How to install** opens the official install page.
  - **FreeLLMAPI and other HTTP providers**: **Set key** stores the API key in VS Code's secret storage. The key
    is passed to AgentForge only as an environment variable when it runs, and is never written to a file.
  - **Model** (Claude, Codex, Antigravity) pins the model AgentForge asks for, for example `sonnet` or `opus` for
    Claude. Leave it empty to use the CLI's own default. Use this if you see "There's an issue with the selected
    model (auto)": the VS Code extension offers `auto`, but an older `claude` CLI on your PATH may not know it.
    Updating the CLI (`claude update`) also fixes it.
  - **Edit URL / model** changes where an HTTP provider lives. For FreeLLMAPI on another computer in your network,
    enter its IP, for example `http://192.168.1.50:3001/v1`. If you enter only `http://IP:3001`, AgentForge adds `/v1`
    (FreeLLMAPI shows its dashboard at `/` and serves the API at `/v1`). (Same as `python -m agentforge providers set
    freellmapi --base-url http://192.168.1.50:3001/v1`.)
  - **Speed** sets how chat answers trade speed for depth. Tasks are not affected; they keep the normal settings.
    - **Fast**: Claude uses Haiku and read-only tools, at most 4 tool turns.
    - **Balanced** (the default): Claude uses Sonnet and read-only tools (Read, Grep, Glob), Codex uses low reasoning effort, at most 8 tool turns.
    - **Thorough**: the CLI's own default model, 20 turns, and Claude gets all its tools and loads your MCP servers.
    - **Custom…**: choose the model and the turn limit yourself.
    The card shows what is in force, for example `chat: sonnet · 8 turns · fast start · tools: Read,Grep,Glob`. (Same as
    `python -m agentforge providers speed claude --model haiku --turns 4`.)
  - **Test** sends one tiny message ("Reply with OK") and tells you whether the provider answers. This uses a
    little of that provider's quota.
- **Add provider** adds any OpenAI-compatible service (for example OpenRouter, Groq, or another FreeLLMAPI). It asks for
  a short name, the base URL and the model, then for the key.

**Why chat can still take a few seconds, and what makes it faster**

Every message starts the provider's CLI fresh, and the CLI may read files before it answers. AgentForge already:
- streams the answer, so you can start reading while it is written;
- uses a faster model and at most 8 tool turns for chat (**Speed** → Balanced);
- starts Claude without your MCP servers in chat ("fast start", `--strict-mcp-config`). It does not use Claude's
  `--bare` mode, because bare mode ignores your Claude subscription login and needs an API key;
- gives Claude only read-only tools in chat (Read, Grep, Glob), so every prompt carries fewer tool definitions.
  Chat explains code; use a task to change it. (`python -m agentforge providers speed claude --tools default`
  restores the full set.)
- continues the same provider conversation, so the provider can reuse what it already read (cache tokens);
- asks Codex for low reasoning effort in chat.

What you can do:
- Pick **Speed → Fast** for quick questions, **Thorough** for hard ones.
- Name the file in your question, or attach it with **＠**, so the provider does not have to search for it.
- Use **FreeLLMAPI** for plain questions that need no files: it answers without starting a CLI.
- Keep the CLIs current (`claude update`, `npm i -g @openai/codex`): newer versions start faster.
- Start a new chat (＋) when you change topic; a long conversation makes every answer read more.

**Usage**
- Tokens per provider: runs, input, output and cache-read tokens, with a bar for each provider and a total.
- It counts everything AgentForge ran in this folder: chats, plans and tasks. A run whose provider reported no
  numbers is marked `(n?)` and is never counted as zero. Work you do directly in Claude Code or Codex is not
  included.

### 2. Status bar and task list

- **Status bar** (bottom left): `AgentForge: off`, `AgentForge: on` (one repository) or `AgentForge: workspace`
  (several repositories). Click it for the actions that fit.
- **Tasks** view (anvil icon in the left activity bar): every task with status, tokens and branch. A multi-repo task shows
  one child row per repository. Right-click to resume or to open a task's worktree.

### 3. Commands (`Ctrl+Shift+P`, type "AgentForge")

| Command | What it does |
| --- | --- |
| Open Chat | Opens the AgentForge panel (`Ctrl+Alt+A`) |
| Add Selection to AgentForge Chat | Adds the selected code to your message (`Ctrl+Alt+K`) |
| Add Provider | Adds an OpenAI-compatible provider |
| Show Token Usage | Opens the Usage tab |
| Switch On/Off for This Project | Switches the Kernel on for one repository, or off again (tracked files are restored) |
| Make This Folder a Multi-Repo Workspace | Finds the git repositories inside the open folder and lets you pick them |
| Plan a Change Across Repositories | You type a request; AgentForge writes a plan and opens it |
| Run Task File | Runs the open `.toml` task or plan (also on right-click of a `.toml` file) |
| Review Changes of a Task | Diff per changed file, then Accept all, Accept chosen files or Reject (also on right-click of a verified task) |
| Apply Task to My Folder | Writes a verified task's changes into your folder as uncommitted changes (Source Control) after you confirm; you commit (also on right-click) |
| Resume Task | Continues a paused task (also on right-click in the task list) |
| Show Task Details | Prints the steps of a task (also by clicking it in the list) |
| Open Worktree in New Window | Opens the isolated copy a task worked in, to read its changes |
| Check Providers (Doctor) | Checks that Claude Code, Codex, Antigravity and FreeLLMAPI are installed |
| Nexora Commands (Routing, Knowledge, Learning, Policies) | One searchable list of the Nexora M2–M4 engine commands (see below). Also the 💡 button on the Tasks view and "Nexora commands" in the status bar menu |
| Nexora: Routing Recommendation / Learning Status / Impact Analysis | Shortcuts to the most used Nexora commands |
| Connect to Claude Code / Codex (MCP) | Lets the Claude Code and Codex chat panels use AgentForge tools ([guide](../docs/MCP.md)) |

All command output appears in the **AgentForge** output panel (View → Output → AgentForge).

### 4. Nexora M2–M4 commands

**AgentForge: Nexora Commands** lists the Nexora engine commands in four groups. Pick one; if it needs a value
(a request, a file, a task or policy id) an input box asks for it. The result is printed in the AgentForge output
panel. None of these commands calls a model provider, so they use no subscription quota.

| Group | Commands |
| --- | --- |
| M2 · Core | Runtime info, Explain routing, Model registry, Model profiles, Index status / update / search, Context status, Recall memory |
| M3 · Knowledge | Knowledge graph status / update / query, Impact analysis, Cross-repository status (workspaces), Plan a request, Agents, Skills, Workflows, Connectors health, Domain plugins, Knowledge report, M3 evaluation |
| M4 · Adaptive | Learning status, Record finished tasks as experience, Experience records, Task outcome, Repeated failures, Routing / provider / retrieval / workflow / skill recommendations, Adaptive plan, Policies and policy history, Experiments, Evolution proposals and suggestions, Capability changes and health, Scheduler status and audit, M4 evaluation |
| Owner actions | Switch learning on/off, Freeze/unfreeze learning, Approve / activate / suspend / roll back a policy |

- Learning is off by default. Recommendations and "Record finished tasks" answer "module is off" until you run
  **Switch learning on**.
- Owner actions open a confirmation dialog first. Only after **Confirm** does the extension pass `--yes`.
- If the list says your AgentForge package has no Nexora commands, update the Python package from the
  `feature/nexora-m4-adaptive-core` branch and run `pip install -e .` again.

### What the panel does not do

- It does not replace the Claude Code or Codex extensions. Keep using them as usual; the AgentForge panel sits
  next to them.
- Chat cannot edit your files. Code changes only happen in Task mode, in an isolated worktree, and you merge them.
- It does not show the providers' own plan limits (for example your Claude Max weekly limit). It shows the
  tokens that AgentForge recorded.

## Install (Windows)

1. **Install AgentForge** from the same checkout you use to build the extension:

   ```
   python -m pip install -e .
   python -m agentforge --version
   ```

2. **Build the extension file:**

   ```
   python vscode-extension\build_vsix.py
   ```

   This creates `vscode-extension\agentforge-kernel-0.5.13.vsix`. No Node.js or npm is needed.

3. **Install it in VS Code.** Use one of these:
   - `code --install-extension vscode-extension\agentforge-kernel-0.5.13.vsix`
   - In VS Code: Extensions view (`Ctrl+Shift+X`) → `...` at the top → **Install from VSIX...** → pick the file.

4. **Reload VS Code** (`Ctrl+Shift+P` → "Developer: Reload Window"). You should see `AgentForge: off` in the
   status bar, an anvil icon in the left activity bar, and an AgentForge tab in the right side bar.

5. **If VS Code cannot find Python.** If the output panel says "Could not start python", open Settings
   (`Ctrl+,`), search for **AgentForge: Python Path**, and enter the full path of the Python where you ran
   `pip install -e .`. You can find that path with `python -c "import sys; print(sys.executable)"`.

## Using it with one repository

1. Open the repository folder in VS Code.
2. Click `AgentForge: off` → **Switch on for this repository**. The status bar changes to `AgentForge: on`.
3. Write a task file, for example `task.toml`:

   ```toml
   [task]
   id = "fix-login-bug"
   objective = "Users with a + in their email cannot log in. Fix the email check."
   scope = ["src/**", "tests/**"]
   acceptance = ["pytest -q"]
   ```

4. With `task.toml` open, run **AgentForge: Run Task File** (or right-click the file → Run Task File).
5. Watch the progress in the output panel and the task list. When it finishes, the task shows
   `awaiting_approval` and the branch `agentforge/fix-login-bug`. Right-click → **Open Worktree in New Window**
   to read the change, then merge the branch yourself. If the tests passed but the reviewer stopped or returned
   an invalid verdict, **Resume Task** retries verification on the author’s existing changes.
6. To switch off: click `AgentForge: on` → **Switch off**.

## Using it with several repositories (your 4-repo folder)

1. Open the parent folder that holds the repositories (for example `D:\MyWork` with `api`, `web`, `mobile`,
   `shared`).
2. Click `AgentForge: off` → **Make this folder a multi-repo workspace**. All git repositories in the folder are
   ticked; untick any you want to leave out and press Enter. The status bar shows `AgentForge: workspace`.
   Nothing inside the repositories is changed.
3. Run **AgentForge: Plan a Change Across Repositories** and type what you want, for example
   "Add OTP to login in the API and the web app".
4. AgentForge reads a short summary of every repository (read-only, one model call) and opens the plan. The plan
   says which repositories change, what each part does, and which test commands prove it. Repositories that need
   no change are left out. Edit the plan if you want.
5. Click **Run this plan** in the notification (or run **Run Task File** with the plan open).
6. In the task list, the task shows one row per repository. Each repository gets the same branch name,
   `agentforge/<id>`. When all of them pass their tests, the integration checks and one independent review of
   the combined change, the task becomes `awaiting_approval`.
7. If a task pauses (quota, sign-in, timeout), right-click it → **Resume Task** later. Repositories that are
   already done are not repeated.
8. Review each repository's `agentforge/<id>` branch and merge it yourself.

## Using it from the Claude Code or Codex chat

Run **AgentForge: Connect to Claude Code / Codex (MCP)**:

- **Claude Code: write .mcp.json in this folder.** Then reload the Claude Code panel and approve the
  `agentforge` server when asked. Now you can type in the Claude chat: "Use AgentForge to plan ...".
- **Show settings for Claude Code and Codex.** This prints the block to paste into
  `C:\Users\<you>\.codex\config.toml` for Codex.

Details are in [docs/MCP.md](../docs/MCP.md).

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `agentforge.pythonPath` | empty (`python` on Windows, `python3` elsewhere) | The Python that has AgentForge installed |
| `agentforge.refreshSeconds` | 10 | How often the task list refreshes while a task runs; 0 turns it off |

## Troubleshooting

- **AgentForge panel still shows the old controls.** Install the 0.5.13 VSIX and reload the window. Confirm the
  version on the AgentForge Kernel details page in Extensions.
- **"command 'agentforge.chat.focus' not found":** the window still runs an older version, or the window was not
  reloaded. Reload the window. If it stays, update VS Code: the chat lives in the Secondary Side Bar, which needs a
  recent VS Code.
- **AgentForge reports an older kernel or rejects `--uncommitted`.** In the checkout used to build this VSIX,
  run `python -m pip install -e .` with the interpreter set in **AgentForge: Python Path**.

- **"error_max_turns" / the chat turn limit was reached:** the question needed more tool turns than the chat
  limit. Click **Speed** on the provider card and pick **Thorough**, or ask a narrower question.
- **"unknown option" after updating the extension:** your provider CLI is older than the streaming options. Run
  `claude update` (or update Codex). As a stopgap, turn fast start off:
  `python -m agentforge providers speed claude --fast-start off`.
- **The status bar item does not appear:** open a folder (not just a file), then reload the window.
- **"Could not start python":** set `agentforge.pythonPath` (Install, step 5).
- **The task list says nothing / "Could not read task status":** open the AgentForge output panel; the error is
  printed there. Usually AgentForge is not installed in the Python the extension uses.
- **"is not a multi-repo workspace":** run **Make This Folder a Multi-Repo Workspace** first.
- **A run stops when VS Code closes:** runs started from the extension belong to the VS Code window. Start long
  runs from the Claude or Codex chat (MCP), which runs them in the background, or resume them later.

## Development

`node --test test/*.test.js` runs the tests with a mock VS Code API. No npm packages are needed.
`python vscode-extension/build_vsix.py [output folder]` builds the `.vsix`.
