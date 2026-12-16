# Stable runtime installation and rollback (M4 candidate, Windows)

The stable runtimes stay untouched: M1 at `D:\ai_kernal\nexora-m1-stable`, M2 and M3 in their own worktrees. The M4
candidate gets its own worktree and virtual environment, so the stable runtime never imports M4 code.

## Install the candidate
```powershell
cd D:\ai_kernal\AgentForge-AI
git fetch origin feature/nexora-m4-adaptive-core
git worktree add --detach D:\ai_kernal\nexora-m4 FETCH_HEAD
cd D:\ai_kernal\nexora-m4
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -e . pytest ruff
.venv\Scripts\python -m pytest -q                 # expect 421 passed (a symlink test may skip on Windows)
.venv\Scripts\python -m agentforge runtime        # milestones M1-M4 and the exact commit
.venv\Scripts\python -m agentforge m4-eval        # expect 13/13
```
If the branch isn't on GitHub yet, use the bundle from the project files instead (it needs the M3 commit `57ed97f`, so run `git fetch origin feature/nexora-m3-knowledge-core` first):
```powershell
git fetch D:\path\to\nexora-m4.bundle feature/nexora-m4-adaptive-core
git worktree add --detach D:\ai_kernal\nexora-m4 FETCH_HEAD
```

## Use it on a project
Nothing changes until you opt in. In the project's `.agentforge\config.toml`:
```toml
[m4]
enabled = true      # learning on; recommendations stay in shadow mode until you activate a policy
```
```powershell
$py = "D:\ai_kernal\nexora-m4\.venv\Scripts\python.exe"
& $py -m agentforge learn sync
& $py -m agentforge recommend routing --task-class code:normal
& $py -m agentforge adapt "fix the bug in discount"
```

## Roll back
| What | How |
|---|---|
| One policy | `agentforge policy rollback <type> --yes` (restores the previous version or the stable default) |
| All adaptive behaviour | `agentforge learn disable --yes`, or `[m4] enabled = false` |
| One module | `agentforge learn module routing off --yes` |
| A capability change | `agentforge capabilities rollback --yes` |
| The whole candidate | Use the M3 runtime again (`D:\ai_kernal\nexora-m3\.venv\Scripts\python.exe`). M4 data stays in `m4_*` tables of the ledger and in `.agentforge\m4\`; M1-M3 ignore them |
| Remove the candidate | `git worktree remove D:\ai_kernal\nexora-m4` |

## External rescue workflow
If Nexora itself misbehaves, use the provider CLIs directly (`claude`, `codex`) in the repository; Nexora's ledger
and the M4 tables are only read by Nexora. Never use `claude --bare` (it ignores the Max subscription login).
