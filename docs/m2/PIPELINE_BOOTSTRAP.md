# M2 request pipeline and bootstrap usage guide (Phases 11–12)

## Switch M2 on for a project
`.agentforge/config.toml`:
```toml
[m2]
enabled = true      # default false: M1 behaviour everywhere
# each stage can be switched off; it then falls back to M1 behaviour
routing = true
retrieval = true
memory = true
cache = true
compaction = true
skills = true
budget = true

[data_sharing]      # 2A.3: both default to false
allow_third_party_code = false
allow_paid_code = false
```
With `enabled = false` (default) `chat`, `run`, `resume`, the MCP server and the VS Code extension are unchanged.

## Pipeline (`agentforge ask`)
1. Signals (intent, complexity, risk, sensitivity) — deterministic, no model call.
2. Routing with the data-sharing rule first (Phase 3).
3. Lightweight path for trivial text (greetings): no index, memory, cache, skills, compaction or escalation;
   no tools for the provider.
4. Code questions: incremental index + retrieval, analysis cache (exact match, re-validated), memory recall filtered
   for the chosen provider's data class, matching skills.
5. Budget and composition with evidence references; lifecycle check (paused sessions are refused).
6. Execution through the M1 adapters (read-only), usage recorded in ledger v4, bounded escalation (same provider,
   deeper mode; another provider only on an approved route).
7. Lifecycle observation from reported usage and native compaction events; cache store; resource report.

Coding tasks keep the M1 Runner (worktree, gates, independent review, human merge). With M2 on, the author prompt gets
a bounded "Context prepared by Nexora" section, and a task that passes its acceptance commands is stored as a
verified `test_result` fact.

```powershell
python -m agentforge ask "why does add() in src\calc.py return the wrong value?" --explain
python -m agentforge ask "hello"
python -m agentforge runtime
```

## Progressive self-bootstrapping (Phase 12)
1. **Stable runtime:** M1 at `c5e2089`, installed non-editable in `D:\ai_kernal\nexora-m1-stable\.venv`.
2. **Candidate:** `feature/nexora-m2-intelligent-core` in `D:\ai_kernal\nexora-m2` with its own `.venv`.
3. A candidate never activates itself: the stable runtime is replaced only after the owner approves an exact commit
   and it is reinstalled (non-editable) from that commit into a new folder.
4. `python -m agentforge runtime` prints version, source folder, commit and whether it is an editable checkout; each
   `ask` records the runtime commit in the ledger (`m2.ask` events).
5. External rescue path: the stable folder, or Claude Code / Codex used directly (Nexora off:
   `python -m agentforge disable` or `$env:AGENTFORGE_DISABLED = "1"`).

```powershell
# pin an approved intermediate runtime (example: replace <sha> with the approved commit)
cd D:\ai_kernal\AgentForge-AI
git worktree add --detach D:\ai_kernal\nexora-m2-pinned <sha>
cd D:\ai_kernal\nexora-m2-pinned
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install .
.venv\Scripts\python -m agentforge runtime
```

Resources spent building M2 in this cloud session are not measurable from here (the session does not expose its token
count); they are reported as unknown in the break-even analysis.
