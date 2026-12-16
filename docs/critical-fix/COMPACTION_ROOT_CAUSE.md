# Compaction thrashing: root cause and fix

Date: 2026-12-16. Base: `feature/nexora-m4-adaptive-core` at `e7970b3`. No live provider call was made.

## Summary
Nexora's chat kept **one provider session alive for every message** (`--resume`) until the user typed `/clear`.
Each resumed `claude -p` reloads the whole transcript, and every file the provider read with its Read/Grep/Glob tools
stays in it. Context only grows, so a long chat reaches Claude Code's auto-compaction threshold, compacts, and the
next questions re-read files and refill it within a few turns. Claude Code then stops with its own
"autocompact is thrashing" guard. Nexora's M2 compaction controller never saw this, because it is not wired into chat.

## Evidence
| # | Finding | Evidence |
|---|---|---|
| 1 | Chat resumes the same provider session for every message | `vscode-extension/controller.js` `ask()`: `if (s.providerSessions[chosen]) args.push("--resume", ...)`; only `/clear` starts a new session |
| 2 | A resumed run reloads the transcript, so context grows each turn | Owner's baseline (2026-12-15, `kernel/baseline-results-2026-12-15.md`): fresh greeting 17,970 cache-read tokens, follow-up on resume 31,397, one-file question 48,696 |
| 3 | Chat lets the provider read files, up to 8 turns per message | `console.py` `CHAT_DEFAULTS`: claude `chat_tools = "Read,Grep,Glob"`, `chat_max_turns = 8` |
| 4 | The M2 lifecycle controller is not in the chat path | `lifecycle.Lifecycle` is used only by `pipeline.py` (`ask`) and `cli_m2.py` (`context` commands); `console.chat` never calls it |
| 5 | Where it is wired, it cannot see native compaction | `pipeline` runs the provider in plain JSON mode; `compact_boundary` events exist only in stream-json, so `res.compactions` is always `None` there |
| 6 | Chat parsed compaction events but nothing acted on them | `adapters/claude.py` `_compactions()` -> `RunResult.compactions` -> ledger facts only |
| 7 | The summed usage is not a context size | Claude's final `usage` adds up every model call of the agent loop; with up to 8 turns it overstates the context several times |
| 8 | The thrash stop is Claude Code's own | Public reports of the message "Autocompact is thrashing: the context refilled to the limit within 3 turns of the previous compact" (see Sources); refill sources named there: large file reads, large tool output, re-injected project instructions |

### Checked and not a cause
- Runner retries: bounded (`max_attempts` 2); a resumed retry uses `_followup_prompt`, which does not re-inject the task context.
- Injected context: `task_context` is capped at 3,000 tokens; the pipeline's `compose` is capped by the model limit and the lifecycle `batch_factor`.
- Memory, graph and skills: only in `pipeline`/`task_context`, both capped; chat injects none of them.
- MCP tool definitions: chat runs with `--strict-mcp-config` (no MCP servers).
- Project instructions in this repo: `CLAUDE.md` is one line (`@AGENTS.md`, 9 lines).
- Cross-provider handoff: a resumed chat never changes provider.

### Claude Code development session (Remote Control on the owner's PC)
The earlier `compaction_thrash` stop came from a Remote Control session, i.e. Claude Code's own context, which Nexora
cannot control. The repository adds little fixed context (finding above). The likely refill sources there are
per-turn: very large pasted specs (the M2 spec is 29.4 KB), whole-file reads of 500-800 line modules, and long
command output. This session hit one such case itself: a parametrized test id containing a 2 MB string printed 1.9 MB
of output (fixed before it mattered). **Not verified**: the owner's transcripts were not read, so the exact refill
source of that earlier session is unknown.

### What the installed Claude CLI exposes
Checked on the CLI in the cloud container, `2.1.349 (Claude Code)`, with `claude --help` only:
- `--autocompact <auto|tokens>` sets the auto-compact window (at least 100k). There is no flag that turns the thrash guard off or reports context use.
- `--output-format stream-json` events carry per-call `usage` on `assistant` events; Nexora now reads the last one as the context size.
- `compact_boundary` events: documented for the Agent SDK stream; **not yet seen live** in Nexora, so their status stays `unverified`.
- `--max-turns`, which Nexora passes, is not listed in this version's `--help` (it worked in the owner's live runs).
- The owner's Windows CLI version was not checked.

## Fix (implemented)
`src/agentforge/chat_guard.py`, used by `console.chat` for every chat message:
- Continue the provider session only while its last reported context is under 60% of the window, no native
  compaction was seen, and it has had fewer than 20 turns.
- Otherwise start a **fresh** provider session with a short deterministic handoff (last 5 questions, last answer
  shortened, at most 2,000 characters). No model summary is made, so Nexora and the provider never summarize the same
  text twice.
- If a fresh session refills to the limit again within 2 turns, twice in a row, chat **stops** with a clear message
  (start a new chat and ask about a smaller part) instead of looping.
- State is one JSON file per chat session in `.agentforge/chat/`, written atomically; a corrupt file is ignored.
- The Claude adapter now reports `context_tokens` (last main-thread call in stream output); unknown stays `None`.
- The panel shows "started a fresh session (reason)" as a status line.

Recovery: chat is read-only, so no work can be lost; usage stays in the ledger; Tasks keep their ledger-based resume,
approvals and gate evidence unchanged.

## Limits
- Thresholds (60%, 20 turns, 2 rapid resets) are provisional, not tuned on live data.
- Context size is known only in stream mode (the panel uses it). Plain `agentforge chat` and Codex/other providers
  report no per-call size, so only the turn limit applies to them.
- The guard cannot prevent compaction inside one very large single message; it stops the cross-message refill loop.
- Live check on Windows not done.

## Sources
- https://github.com/anthropics/claude-code/issues/60485
- https://claudeissues.com/issue/82131-bug-autocompact-is-thrashing-the-context-refilled-to-the-limit-within-3-turns-of
- https://claudeissues.com/issue/85489-autocompact-thrashing-warning-blames-a-file-or-tool-output-when-the-refill-came
- https://startdebugging.net/2026/07/fix-claude-code-autocompact-thrashing-on-large-file-or-tool-output/
