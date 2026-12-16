# Critical fix handoff: compaction thrashing and slow file generation

Checkpoint, 2026-12-16. Branch `claude/project-thread-56q20e`, based on `feature/nexora-m4-adaptive-core` `e7970b3`.
Owner approved implementation, commit and push ("all approvals"). No merge. No live provider call was made.

## Done
- Root cause, compaction: chat resumed one provider session forever; the M2 lifecycle controller is not in the chat
  path and cannot see native compaction where it is wired. See [docs/critical-fix/COMPACTION_ROOT_CAUSE.md](docs/critical-fix/COMPACTION_ROOT_CAUSE.md).
- Fix: `chat_guard.py` (bounded sessions, fresh start with a deterministic handoff, stop after repeated rapid refill,
  atomic state) used by `console.chat`; Claude adapter reports `context_tokens` from stream output.
- Root cause, slow files: every new file ran a full Task (author with tools, project test suite, reviewer). See
  [docs/critical-fix/FILE_GENERATION_PERFORMANCE.md](docs/critical-fix/FILE_GENERATION_PERFORMANCE.md).
- Fix: `artifact.py` + `agentforge artifact write|generate|formats`; VS Code Auto mode routes one new
  txt/md/json/csv/html file to it (extension 0.5.1).
- Tests: 472 Python (31 new in `tests/test_critical_fix.py`), 28 Node; `ruff check` and `ruff format --check` clean.

## Pending (needs the owner)
1. Windows run: `pip install -e .` from this branch, full tests, install `agentforge-kernel-0.5.1.vsix`.
2. Live check (small, approved budget): one long chat to see the guard's fresh start, one `artifact generate`.
3. Owner review and merge decision (not merged).

## Do not lose
- Formats PDF/DOCX/XLSX/PPTX/ZIP are not supported and were not added (needs dependencies; approval required).
- Guard thresholds (60% of window, 20 turns, 2 rapid resets) are provisional.
- `compact_boundary` from the CLI is still `unverified` live; `--max-turns` is not in CLI 2.1.349 `--help`.
