# AgentForge Kernel for VS Code

Buttons for the AgentForge Kernel. The extension only calls the `agentforge` command line
(`python -m agentforge`). It never edits your code itself and never merges.

- **Status bar** `AgentForge: off | on | workspace`. Click it to switch the Kernel on or off for this folder.
  When it is off, Claude Code and Codex work exactly as before.
- **AgentForge Tasks** view in the Explorer: every task with status, token use and branch. Multi-repo tasks show
  one child per repository. Right-click to resume or open a task's worktree.
- **Commands** (Ctrl+Shift+P, type "AgentForge"):
  - Make This Folder a Multi-Repo Workspace: pick the git repositories inside the open folder.
  - Plan a Change Across Repositories: type what should change; AgentForge writes a plan, opens it, and runs it
    only when you click "Run this plan".
  - Run Task File, Resume Task, Show Task Details, Check Providers (Doctor).
  - Connect to Claude Code / Codex (MCP): lets their chat panels call AgentForge tools.

## Install

1. Install AgentForge itself (`pip install -e .` in the AgentForge folder).
2. Build and install the extension:

   ```
   python vscode-extension/build_vsix.py
   code --install-extension vscode-extension/agentforge-kernel-0.1.0.vsix
   ```

   Or in VS Code: Extensions view → `...` → Install from VSIX.
3. If VS Code cannot find Python with AgentForge, set **AgentForge: Python Path** in Settings
   (for example `C:\Users\you\AppData\Local\Programs\Python\Python312\python.exe`).

## Development

`node --test test/*.test.js` runs the tests with a mock VS Code API. No npm packages are needed.
