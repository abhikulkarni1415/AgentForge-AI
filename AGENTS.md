# AgentForge Kernel: rules for coding agents

- English only for code, docs, prompts, identifiers and UI text.
- Python 3.11+, standard library only at runtime. Add a runtime dependency only with owner approval.
- Every change needs tests. Run `pytest -q && ruff check src tests && ruff format --check src tests` before finishing.
- Never weaken a safety property: no paid fallback without `allow_paid`, no self-approval, no edits outside the
  task worktree, unknown usage stays `None`, merge stays human.
- Adapters call only official CLIs or documented HTTP APIs. Never read, copy or log credentials.
- Do not call a stub a working integration; say what was verified and how.
