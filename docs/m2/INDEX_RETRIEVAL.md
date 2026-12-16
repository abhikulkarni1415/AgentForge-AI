# Local retrieval and incremental index (M2 Phases 5–6)

Module: `src/agentforge/index.py`. Command: `python -m agentforge index update|rebuild|status|search <query>`.
Storage: `.agentforge/index.sqlite3` (derived cache, SQLite + FTS5, standard library only).

## Scope (2A.1)
Retrieved snippets feed only what Nexora composes: prompts and handoffs for CLI agents, and the full context for
API-style adapters. Nexora does not control what a CLI agent reads by itself.

## Index
- Metadata per file: worktree, path, blob hash of the working-tree bytes (`git hash-object --no-filters`; with
  `core.autocrlf` it can differ from the committed blob id, which is never compared), size, mtime, language, analysis level, status, HEAD at index time,
  index time. Symbols (name, kind, parent, line range) and references (imports). Text chunks of 40 lines in FTS5.
- Meta: `index_version`, `parser_version`; a version change rebuilds the index.
- Incremental: stat check first; blob hash on change; additions, modifications, deletions (also uncommitted),
  renames (same hash, new path), untracked files; per-worktree rows; `rebuild` for a full re-index.
- Analysis: Python `complete` (ast) or `failed` (syntax error); JS/TS, Go, Rust, Java, C#, C/C++ `partial` (line
  patterns); others `none`. Static analysis does not claim runtime dependencies.
- Policies (`[index]` in config): `exclude` (added to defaults: node_modules, vendor, dist, build, .venv),
  `include_locks` (lock files are metadata-only by default; not excluded), `max_bytes` (default 512 KB).
  Never indexed: sensitive file names (.env, keys, certificates, credential files), any file matching the secret-scan
  patterns, binaries.

## Retrieval
By file, symbol (function/class/method), reference, text, related tests, configuration files, recent changes
(uncommitted + last N commits). `retrieve()` combines them: exact symbols, named files, then text; each result is a
bounded snippet (default 60 lines) with an explicit "N more lines omitted; expand with path:a-b" marker, and
provenance (path, line range, symbol, blob hash, HEAD, worktree).

## Measured (this repository, Linux, 2026-12-16)
Initial index of 83 files: 0.28 s. No-change update: 0.03 s. Database about 1.2 MB.
Retrieval accuracy is measured in the Phase 13 evaluation.

## Optional integrations (2A.2) — not added
| Tool | Assessment | Decision |
|---|---|---|
| ripgrep | MIT/Unlicense, Windows builds, fast text search | Not needed at current repo sizes (FTS5 covers it); can be added behind the same interface with owner approval |
| Tree-sitter | MIT, needs compiled grammars (binary wheels) | Deferred: would replace `partial` patterns for non-Python languages |
| LSP / Serena | per-language servers, heavier runtime | Deferred to M3 |
