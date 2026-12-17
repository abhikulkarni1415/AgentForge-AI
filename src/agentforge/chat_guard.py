"""Bounded chat sessions: stop a resumed provider conversation from growing until native compaction thrashes.

The VS Code chat used to `--resume` one provider session for every message until the user typed /clear. Each turn
reloads the whole transcript, and every file the provider read stays in it, so a long chat reaches the provider's
auto-compaction threshold, compacts, and refills within a few turns (Claude Code then stops with its own
"autocompact is thrashing" error). Nexora cannot change the provider's internal compaction, so this guard works
only with what Nexora owns: whether the next message continues the old session or starts a fresh one.

Policy (deterministic, standard library only):
- continue the session while its last reported context size is under `fresh_at` of the window, no native
  compaction was seen, and it has had fewer than `max_turns` resumed turns;
- otherwise start a fresh provider session and give it a short deterministic handoff (recent questions and the last
  answer). Nothing is summarized by a model, so native and Nexora compaction never summarize the same text twice;
- if a fresh session refills to the limit within `refill_turns` turns `max_rapid_resets` times in a row, refuse to
  continue: the request itself is too large, and repeating the reset would loop.

State lives in `<state_dir>/chat/<session>.json`, written atomically (temp file + replace).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_WINDOW = 200_000  # used only when the provider did not report its context window


@dataclass
class GuardPolicy:
    fresh_at: float = 0.6  # share of the context window at which the next message starts fresh
    max_turns: int = 20  # resumed turns per provider session
    refill_turns: int = 2  # a reset that needs another reset within this many turns counts as rapid
    max_rapid_resets: int = 2  # rapid resets in a row before the guard stops
    handoff_chars: int = 2000


class ChatGuardStop(RuntimeError):
    """Raised when continuing would repeat a reset that already failed to relieve context pressure."""


@dataclass
class ChatState:
    session: str
    turns: int = 0  # turns in the current provider session
    context_tokens: int | None = None
    window: int | None = None
    native_compactions: int = 0  # in the current provider session
    resets: list = field(default_factory=list)  # {"ts", "after_turns", "reason"}
    rapid_resets: int = 0
    recent_prompts: list = field(default_factory=list)
    last_answer: str = ""
    continuation: str | None = None
    sensitivity: str = "code"


def _slug(session: str) -> str:
    clean = re.sub(r"[^a-z0-9-]", "-", (session or "default").lower()).strip("-") or "default"
    return clean if len(clean) <= 40 else clean[:27] + "-" + hashlib.sha256(session.encode()).hexdigest()[:12]


class ChatGuard:
    def __init__(self, state_dir: Path, session: str, policy: GuardPolicy | None = None):
        self.policy = policy or GuardPolicy()
        self.path = Path(state_dir) / "chat" / f"{_slug(session)}.json"
        self.state = self._load(session)

    def _load(self, session: str) -> ChatState:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            known = {k: data[k] for k in ChatState.__dataclass_fields__ if k in data}
            return ChatState(**known)
        except (OSError, ValueError, TypeError):
            return ChatState(session=_slug(session))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(asdict(self.state), fh)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    # --- before the call ---

    def reason_to_start_fresh(self) -> str | None:
        s, p = self.state, self.policy
        if s.native_compactions:
            return "the provider compacted this conversation"
        if s.context_tokens is not None:
            window = s.window or DEFAULT_WINDOW
            if s.context_tokens >= p.fresh_at * window:
                return f"context at {s.context_tokens} of {window} tokens"
        if s.turns >= p.max_turns:
            return f"{s.turns} turns in one provider session"
        return None

    def plan(self, resume: str | None, prompt: str) -> tuple[str | None, str, str | None]:
        """(resume id to use, prompt to send, reason for a fresh start or None)."""
        if not resume:
            # A new provider session: earlier turns no longer count, the loop detector keeps its history.
            self.state.turns, self.state.context_tokens, self.state.native_compactions = 0, None, 0
            return None, prompt, None
        why = self.reason_to_start_fresh()
        if why is None:
            return resume, prompt, None
        s, p = self.state, self.policy
        rapid = bool(s.resets) and s.turns <= p.refill_turns
        if rapid and s.rapid_resets + 1 >= p.max_rapid_resets:
            raise ChatGuardStop(
                f"the conversation refilled its context within {s.turns} turn(s) after a fresh start "
                f"({why}), {s.rapid_resets + 1} times in a row. Start a new chat (/clear) and ask about a "
                "smaller part (one file or one function) at a time."
            )
        s.rapid_resets = s.rapid_resets + 1 if rapid else 0
        s.resets = (s.resets + [{"ts": int(time.time()), "after_turns": s.turns, "reason": why}])[-20:]
        s.turns, s.context_tokens, s.native_compactions = 0, None, 0
        self.save()
        return None, self._handoff() + prompt, why

    def _handoff(self) -> str:
        s = self.state
        if not s.recent_prompts and not s.last_answer:
            return ""
        lines = ["(Continuing an earlier conversation in a fresh session. Earlier questions, oldest first:"]
        lines += [f"- {q}" for q in s.recent_prompts[-5:]]
        if s.last_answer:
            lines.append("Your last answer, shortened:\n" + s.last_answer)
        text = "\n".join(lines)[: self.policy.handoff_chars]
        return text + "\nRe-read files only when the new question needs them.)\n\n"

    def latest_turn(self) -> str:
        """Transfer just one turn when a compatible native session cannot be continued."""
        s = self.state
        if not s.recent_prompts:
            return ""
        return f"Previous question: {s.recent_prompts[-1]}\nPrevious answer: {s.last_answer[:750]}"

    # --- after the call ---

    def record(self, prompt: str, res, *, continuation: str | None = None, sensitivity: str = "code") -> dict:
        s = self.state
        if res.ok:
            s.turns += 1
            s.context_tokens = getattr(res, "context_tokens", None)
            s.window = getattr(res, "context_window", None) or s.window
            s.native_compactions += getattr(res, "compactions", None) or 0
            s.recent_prompts = (s.recent_prompts + [" ".join(prompt.split())[:300]])[-5:]
            s.last_answer = (res.text or "")[:1500]
            s.continuation, s.sensitivity = continuation, sensitivity
            if s.turns > self.policy.refill_turns:
                s.rapid_resets = 0  # the fresh session held; earlier resets no longer count as a loop
            self.save()
        return {
            "turns": s.turns,
            "context_tokens": s.context_tokens,
            "window": s.window,
            "native_compactions": s.native_compactions,
            "resets": len(s.resets),
        }
