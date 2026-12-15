# AgentForge Kernel for VS Code

This extension puts buttons on the AgentForge Kernel. It does not write code itself and it never merges. It
only runs the AgentForge command line (`python -m agentforge ...`) and shows you the results.

When AgentForge is off for a folder, the extension does nothing there, and Claude Code and Codex work exactly as
before.

## What you get

- **Status bar** (bottom left): `AgentForge: off`, `AgentForge: on` (one repository) or `AgentForge: workspace`
  (several repositories). Click it for the actions that fit.
- **AgentForge Tasks** view in the Explorer side bar. It lists every task with its status, token use and branch.
  A multi-repo task shows one child row per repository. While a task runs, the list refreshes by itself.
- **Commands.** Press `Ctrl+Shift+P` and type "AgentForge":

| Command | What it does |
| --- | --- |
| Switch On/Off for This Project | Switches the Kernel on for one repository, or off again (tracked files are restored) |
| Make This Folder a Multi-Repo Workspace | Finds the git repositories inside the open folder and lets you pick them |
| Plan a Change Across Repositories | You type a request; AgentForge writes a plan and opens it |
| Run Task File | Runs the open `.toml` task or plan (also on right-click of a `.toml` file) |
| Resume Task | Continues a paused task (also on right-click in the task list) |
| Show Task Details | Prints the steps of a task (also by clicking it in the list) |
| Open Worktree in New Window | Opens the isolated copy a task worked in, to read its changes |
| Check Providers (Doctor) | Checks that Claude Code, Codex, Antigravity and FreeLLMAPI are installed and signed in |
| Connect to Claude Code / Codex (MCP) | Lets the chat panels of Claude Code and Codex use AgentForge tools ([guide](../docs/MCP.md)) |

All output appears in the **AgentForge** output panel (View → Output → AgentForge).

## Install (Windows)

1. **Install AgentForge itself**, once:

   ```
   cd D:\AgentForge
   git fetch origin
   git checkout kernel-vscode-extension
   pip install -e .
   python -m agentforge --version
   ```

2. **Build the extension file:**

   ```
   python vscode-extension\build_vsix.py
   ```

   This creates `vscode-extension\agentforge-kernel-0.1.0.vsix`. No Node.js or npm is needed.

3. **Install it in VS Code.** Use one of these:
   - `code --install-extension vscode-extension\agentforge-kernel-0.1.0.vsix`
   - In VS Code: Extensions view (`Ctrl+Shift+X`) → `...` at the top → **Install from VSIX...** → pick the file.

4. **Reload VS Code** (`Ctrl+Shift+P` → "Developer: Reload Window"). You should see `AgentForge: off` in the
   status bar.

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
   to read the change, then merge the branch yourself.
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
