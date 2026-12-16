# Rebranding plan: AgentForge Kernel to Nexora AI

Status: **plan and compatibility design only. Nothing is renamed yet.** Implementation is deferred until the owner
approves it. Until then every name in this repository stays `agentforge`, and `python -m agentforge` remains the
supported entry point.

## Target names

| Role | Name |
|---|---|
| Product | Nexora AI |
| Core (this Kernel) | Nexora Core |
| Developer interface (VS Code extension, console) | Nexora Studio |
| Company | Lead Wisdom Solutions |
| Preferred future CLI | `nexora` |
| Preferred future GitHub repository | `Nexora-AI` |

None of these names has been checked for availability: not the trademark, not a domain, not the PyPI package name,
not the VS Code Marketplace publisher or extension name, and not the GitHub repository name. Check each one before it
is used in public. This plan makes no claim that any of them is available.

## Rules

1. **Add, do not replace.** New names are added next to the old ones. Every `agentforge` command, environment
   variable, config file, MCP name and VS Code setting keeps working for the whole migration period.
2. **Copy, never move or delete.** Migrating user data copies it to the new location. The old copy stays where it is,
   so rollback only has to delete what was added.
3. **The new name is read first, then the old one.** `NEXORA_*` before `AGENTFORGE_*`, `.nexora/` before
   `.agentforge/`, and `nexora.*` settings before `agentforge.*`.
4. **External identifiers need separate approval.** These cannot change without separate owner approval: the remote
   GitHub repository, the local root directory, the published extension identifier, the MCP server and tool names
   that MCP clients have stored, and the git branch prefix. Approval of this plan does not cover them.
5. **Not every occurrence is a brand.** Do not search and replace. Change each surface as the table below says.
6. **Safety properties are unaffected.** Rebranding never touches `allow_paid`, self-approval checks, worktree
   isolation, unknown usage (`None`) or the human merge.

## Inventory and plan by surface

Counts come from `git grep -c -i agentforge` at P6 (`d1a5e65`): 475 matches in 43 files. Most are docs, tests
and the VS Code extension. "Keep" means the identifier does not change during the migration period.

| Surface | Today | Plan |
|---|---|---|
| Python distribution | `agentforge-kernel` in `pyproject.toml` | Keep for now. A `nexora` distribution name only after the PyPI name is verified and approved. |
| Python package and imports | `src/agentforge/`, `import agentforge` | Keep `agentforge` as the real package. Add a thin `nexora` package that re-exports it (`from agentforge import *`, plus `python -m nexora`). Moving the code into `nexora` with an `agentforge` shim is a later, separate step. |
| CLI entry point | `agentforge = "agentforge.cli:main"` | Add `nexora = "agentforge.cli:main"` next to it. Both stay. The program name shown in `--help` follows the name it was called with. |
| Module invocation | `python -m agentforge` | Must work for the whole migration period. Add `python -m nexora`. |
| State directory | `.agentforge/` (`config.toml`, `enable-state.json`, `ledger.sqlite3`, `logs/`, `outputs/`, `plans/`, `worktrees/`) | Resolve as: `.nexora/` if it exists, else `.agentforge/`. New projects keep `.agentforge/` until the owner approves the switch. Moving to `.nexora/` happens only through the explicit migration command below, never silently. `.gitignore` and the planner's skip list get both names. |
| SQLite ledger (usage history, sessions, tasks) | `.agentforge/ledger.sqlite3` | The file name and schema stay. Migration copies it with the `sqlite3` backup API, which gives a consistent copy, and keeps the original. |
| Session metadata | Ledger `tasks` rows, including absolute `worktree` paths and `agentforge/<id>` branches | Rows are copied unchanged. A worktree path is rebuilt from the state directory (`state_dir/worktrees/<id>`) and git records worktrees by absolute path. So migration refuses while any task worktree exists, and the user must finish or clean up those tasks first. |
| Environment variables | `AGENTFORGE_DISABLED`, `AGENTFORGE_<REPO>_DIR` (exported to tasks), `AGENTFORGE_PYTHON` (tests only) | Read `NEXORA_DISABLED` first, then `AGENTFORGE_DISABLED`. If either is set, the Kernel is disabled, because the safer value wins. Export each per-repo variable under both prefixes. Tests accept either `*_PYTHON`. |
| Managed block in agent instruction files | `<!-- agentforge:begin ... -->` / `<!-- agentforge:end -->`, heading "AgentForge Kernel" | `disable` must recognize the old and the new markers, so a block written by an older version is still removed. `enable` writes the new markers only after the owner approves the switch. |
| MCP server | Server name `agentforge`; tools `agentforge_run`, `agentforge_status`, `agentforge_log`, `agentforge_plan`, `agentforge_repos`, `agentforge_resume`, `agentforge_handoff_search` | Keep the name and the tools, because clients and saved approvals refer to them. A renamed `nexora` server entry, or renamed tools, would be an external-integration change that needs separate approval. Only the instructions text and descriptions change wording. |
| MCP client configuration | `mcp config --write` writes `"agentforge"` to `.mcp.json` and prints `[mcp_servers.agentforge]` for Codex | Keep. Never rewrite or remove a user's existing entry. |
| VS Code extension identity | `name: agentforge-kernel`, `publisher: agentforge`, `displayName: AgentForge Kernel` | Keep `name` and `publisher`, which form the extension id. Changing them is a new extension, and the owner must approve it separately. `displayName` and the command category may become "Nexora Studio" once the owner approves. |
| VS Code commands, views, settings | `agentforge.*` commands, `agentforge-chat` / `agentforge.chat` / `agentforgeTasks` views, `agentforge.pythonPath`, `agentforge.refreshSeconds` | Keep every id, because keybindings and user settings refer to them. If `nexora.*` settings are added, read them first and fall back to `agentforge.*`. |
| VS Code stored state | globalState `agentforge.keyEnvs`, SecretStorage `agentforge.key.<NAME>`, workspaceState `agentforge.chat` | Keep these keys. If new keys are introduced, copy on first start and never delete the old ones. Secret values are copied inside SecretStorage only. They are never logged, printed or written to disk. |
| Git identity in worktrees | Branch `agentforge/<id>`; commit author `AgentForge Kernel <kernel@agentforge.local>`; checkpoint message `agentforge <id>: attempt <n>` | Keep the branch prefix, because open branches and review habits depend on it. A configurable prefix is a later option. The author name may change wording. Changing the address domain needs approval, because `nexora` domains are not verified. |
| User-facing text | CLI messages, hints (`agentforge providers ...`), planner header, console text | Change the wording only. Hints show the command name the user actually ran. |
| Documentation | `README.md`, `docs/*.md`, `vscode-extension/README.md`, `AGENTS.md` | Change the wording, and keep a short "formerly AgentForge Kernel" note and the old command names during the migration period. No new duplicate documents. |
| Tests | 14 test files name `agentforge` (imports, CLI, MCP names, env vars) | Keep them, because they prove the old names still work. Add parallel tests for the new names (see below). |
| Build and packaging | `vscode-extension/build_vsix.py` writes `agentforge-kernel-<version>.vsix`; `pyproject.toml` | The `.vsix` file name follows `package.json` `name`, so it does not change. |
| CI configuration | None in this repository | Nothing to migrate. |
| Repository and root directory | GitHub repository and the `AgentForge-AI` folder | Not renamed. Renaming either needs separate approval. |

## Migration stages

Each stage is a separate change with its own tests and approval. A stage can ship without the stages after it.

| Stage | Content | Status |
|---|---|---|
| 0 | This plan, and tests that pin today's compatibility names | Done in M1 (P7) |
| 1 | Add the aliases: the `nexora` console script, `python -m nexora`, the `NEXORA_*` variables read first, both handoff markers recognized, both per-repo variables exported | Needs owner approval |
| 2 | The state migration command (`nexora migrate-state`, proposed) and the state directory resolution order | Needs owner approval |
| 3 | Wording: docs, CLI and console text, extension `displayName` and command category | Needs owner approval |
| 4 | Deprecation notices for the `agentforge` names, after a migration period the owner chooses (at least one minor release) | Needs owner approval |
| 5 | Removing any old name | Needs separate approval. Not planned. |

## Migration guide (proposed; available from stage 2 onwards)

These commands do not exist yet. They describe the intended behavior.

1. Finish, merge or clean up every task. The migration refuses while `.agentforge/worktrees/` has any entry, and the
   message names the tasks.
2. Make sure no run is in progress. The migration refuses if the ledger shows a `running` task.
3. Run `nexora migrate-state --dry-run`. It lists what would be copied and writes nothing.
4. Run `nexora migrate-state`. It does the following:
   - copies `config.toml`, `enable-state.json`, `outputs/`, `plans/` and `logs/` to `.nexora/`;
   - copies `ledger.sqlite3` with the `sqlite3` backup API;
   - checks that the row counts of every ledger table match;
   - writes `.nexora/MIGRATED_FROM` with the source path and the time.
   It does not modify or delete anything in `.agentforge/`.
5. Check the result: `nexora usage` and `nexora status` must show the same history as `agentforge usage` showed before.

## Rollback guide

- **Before stage 2 (aliases only):** uninstall the new version, or ignore the `nexora` command. Nothing is stored
  under a new name, so there is nothing to undo.
- **After a state migration:**
  1. Stop all runs.
  2. Delete `.nexora/`. The Kernel falls back to the untouched `.agentforge/`.
  3. Runs made after the migration are recorded only in `.nexora/ledger.sqlite3`. To keep their usage history,
     export it with `agentforge usage --json` (the command exists today; while `.nexora/` exists it reads the new
     ledger) before you delete the folder.
- **Managed block:** `agentforge disable` and `nexora disable` both remove a block written with either marker.
- **VS Code:** the old keys were never deleted, so going back to an older extension version finds its settings,
  provider list and chat history unchanged.

## Tests

In place now: `tests/test_rebranding_compat.py` pins the names that must not change silently. These are
`python -m agentforge`, the `agentforge` console script, the `.agentforge` state directory, the `AGENTFORGE_DISABLED`
switch, the handoff markers, the MCP server and tool names, the `.mcp.json` key, the extension id, its command and
setting ids, and the stored-state keys. If one of them fails, a rename has happened without a migration path.

Planned with each stage:

- Stage 1 aliases:
  - `nexora --version` and `python -m nexora --version` give the same output as the `agentforge` forms.
  - `NEXORA_DISABLED` is read before `AGENTFORGE_DISABLED`, and either one disables the Kernel.
  - Both per-repo `*_DIR` variables are exported.
  - `disable` removes a block that has the old markers and a block that has the new ones.
- Stage 2 migration:
  - On a fixture with a populated ledger, migration copies every table with equal row counts.
  - The source files are unchanged (same hash) after migration.
  - Migration refuses when a worktree exists and when a task is `running`.
  - `--dry-run` writes nothing.
  - Resolution prefers `.nexora/` and falls back to `.agentforge/`.
- Rollback:
  - After deleting `.nexora/`, `status` and `usage` show the pre-migration history.
  - An older extension build still reads `agentforge.*` settings and keys.
- VS Code: new setting keys fall back to the old keys, and the stored state is copied without the old keys being deleted.

## Decisions that need the owner

- Whether to implement the rebranding, and which stages.
- How long the migration period lasts before any deprecation notice.
- The PyPI distribution name, the Marketplace publisher and extension id, and the commit e-mail domain. Each is
  available for use only after it has been verified.
- Whether to rename the GitHub repository, the root directory, the MCP server and tool names, or the branch prefix.
  Each one needs separate approval.
