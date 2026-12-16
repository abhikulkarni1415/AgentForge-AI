# Windows installation and usage (M3 candidate)

The stable M1 runtime (`D:\ai_kernal\nexora-m1-stable`) and the M2 worktree stay untouched. The M3 candidate gets
its own worktree and virtual environment.

```powershell
cd D:\ai_kernal\AgentForge-AI
git fetch origin feature/nexora-m3-knowledge-core
git worktree add --detach D:\ai_kernal\nexora-m3 FETCH_HEAD
cd D:\ai_kernal\nexora-m3
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -e . pytest ruff
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m agentforge runtime          # milestones M1, M2, M3 and the commit
.venv\Scripts\python -m agentforge m3-eval
```

Use it on a project. None of these commands calls a model:
```powershell
$py = "D:\ai_kernal\nexora-m3\.venv\Scripts\python.exe"
& $py -m agentforge -C D:\path\to\project graph update
& $py -m agentforge -C D:\path\to\project graph query "Which tests cover order_total?"
& $py -m agentforge -C D:\path\to\project impact fetch_orders
& $py -m agentforge -C D:\path\to\project plan "fix the bug in discount"
& $py -m agentforge -C D:\path\to\project knowledge report
```

To use graph evidence in `ask`, add this to the project's `.agentforge\config.toml`:
```toml
[m2]
enabled = true
[m3]
enabled = true      # graph, impact, skills, workflows, agents can each be set to false
```

**Rollback.** Set `[m3] enabled = false`, or keep using the M2 or M1 worktree. The graph lives in
`.agentforge\graph.sqlite3`; deleting it is safe, because `graph rebuild` recreates it. Run
`knowledge backup` first if the project has owner decisions in the graph.
