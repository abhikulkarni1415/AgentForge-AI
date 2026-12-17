"""Codex CLI via the official non-interactive mode: codex exec --json (JSON Lines events)."""

from __future__ import annotations

import json
from dataclasses import fields

from ..usage import Usage, from_openai_style
from . import contract as _contract
from .base import LONG_PROMPT, Adapter, RunRequest, RunResult
from .contract import EXPERIMENTAL, SUPPORTED, UNSUPPORTED, UNVERIFIED, Capability, ModelInfo


def schema_file(text: str):
    """The JSON Schema as a file for --output-schema (content-addressed in the temp folder, so reruns reuse it)."""
    import hashlib
    import tempfile
    from pathlib import Path

    path = Path(tempfile.gettempdir()) / f"agentforge-schema-{hashlib.sha256(text.encode()).hexdigest()[:16]}.json"
    if not path.exists():
        path.write_text(text, encoding="utf-8")
    return path


class CodexAdapter(Adapter):
    enforces_read_only = True
    name = "codex"
    binary = "codex"
    capabilities = {"edit": True, "resume": True, "usage": True, "cost": False}

    def declared(self) -> dict[str, Capability]:
        caps = super().declared()
        caps.update(
            auth=Capability(SUPPORTED, "the CLI's own login; the kernel never reads it"),
            model_discovery=Capability(EXPERIMENTAL, "codex debug models; a debug command, its output may change"),
            model_selection=Capability(SUPPORTED, "--model"),
            reasoning=Capability(SUPPORTED, "-c model_reasoning_effort=<level>; levels come from discovery"),
            resume=Capability(SUPPORTED, "exec resume <session id>"),
            streaming=Capability(SUPPORTED, "--json, JSON Lines events"),
            tools=Capability(SUPPORTED, "--sandbox read-only or workspace-write"),
            usage=Capability(SUPPORTED, "tokens only; the CLI reports no cost"),
            quota=Capability(UNSUPPORTED, "no remaining-quota report; limits show up only as errors"),
            context_limit=Capability(UNVERIFIED, "not reported by exec --json"),
            unattended=Capability(SUPPORTED, "non-interactive mode, codex exec"),
        )
        return caps

    def discover_models(self) -> list[ModelInfo]:
        return _contract.parse_codex_models(_contract.run_command([self.binary, "debug", "models"]))

    def feature_support(self):
        return {
            "input.image": Capability(SUPPORTED, "--image <path>"),
            "output.json_schema": Capability(SUPPORTED, "--output-schema <file>"),
            "tools.web_search": Capability(SUPPORTED, '-c web_search="live" (what --search sets; default is cached)'),
            "session.fork": Capability(UNVERIFIED, "`codex exec fork` exists; its options are not verified here"),
            "budget.max_usd": Capability(UNSUPPORTED, "no spend cap flag"),
        }

    def permission_support(self):
        return {
            "tools.deny_web": Capability(
                SUPPORTED, '-c web_search="disabled" (documented config; the default is cached search)'
            ),
            "tools.deny_mcp": Capability(UNSUPPORTED, "no documented per-run switch for configured MCP servers"),
            "exec.command.sandboxed": Capability(
                SUPPORTED, "--sandbox workspace-write (Seatbelt, bwrap+seccomp, Windows sandbox)"
            ),
        }

    def build_command(self, req: RunRequest) -> list[str]:
        # `exec` options go before the `resume` subcommand: the Codex CLI rejects `--sandbox` after `resume <id>`
        # ("unexpected argument '--sandbox' found", seen on the owner's machine).
        cmd = [self.binary, "exec"]
        if req.images:
            # Documented `--image path[,path...]`. It comes first and is followed by a flag, so the option can
            # never take the prompt as one more image path.
            cmd += ["--image", ",".join(str(i) for i in req.images)]
        cmd += ["--json", "--skip-git-repo-check"]
        cmd += ["--sandbox", "read-only" if req.read_only else "workspace-write"]
        if req.model:
            cmd += ["--model", req.model]
        if req.effort:
            cmd += ["-c", f"model_reasoning_effort={req.effort}"]
        if req.deny_web:
            cmd += ["-c", 'web_search="disabled"']
        elif req.web_search:
            # The config `--search` sets; as a -c override it works for `exec` like the other config values.
            cmd += ["-c", 'web_search="live"']
        if req.json_schema:
            cmd += ["--output-schema", str(schema_file(req.json_schema))]
        if req.resume_session:
            cmd += ["resume", req.resume_session]
        # A long prompt goes on stdin: `codex exec -` reads the prompt from stdin (documented). `resume` keeps the
        # argument: its stdin handling is not documented, and a failed resume falls back to a fresh session anyway.
        cmd.append("-" if self.stdin_text(req) is not None else req.prompt)
        return cmd

    def stdin_text(self, req: RunRequest) -> str | None:
        return req.prompt if len(req.prompt) > LONG_PROMPT and not req.resume_session else None

    def stream_events(self, line: str) -> list[dict]:
        line = line.strip()
        if not line.startswith("{"):
            return []
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return []
        item = ev.get("item") or {}
        kind = item.get("type")
        if ev.get("type") == "item.started":
            if kind == "command_execution":
                return [{"type": "tool", "name": "shell", "detail": str(item.get("command") or "")[:120]}]
            if kind in ("web_search", "mcp_tool_call"):
                return [{"type": "tool", "name": kind, "detail": str(item.get("query") or item.get("tool") or "")}]
            if kind == "reasoning":
                return [{"type": "status", "text": "thinking"}]
        if ev.get("type") == "item.completed" and kind in ("agent_message", "assistant_message") and item.get("text"):
            return [{"type": "turn"}, {"type": "text", "text": item["text"]}]
        return []

    def parse(self, stdout: str, stderr: str, returncode: int) -> RunResult:
        texts, session, error = [], None, None
        raw_turns: list[dict] = []
        for line in stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get("type")
            if t == "thread.started":
                session = ev.get("thread_id") or session
            elif t == "turn.completed":
                u = ev.get("usage")
                u = u if isinstance(u, dict) else {}
                raw_turns.append(u)
            elif t in ("turn.failed", "error"):
                err = ev.get("error") or ev.get("message") or ev
                error = (err.get("message") if isinstance(err, dict) else str(err))[:500]
            elif t == "item.completed":
                item = ev.get("item") or {}
                if item.get("type") in ("agent_message", "assistant_message") and item.get("text"):
                    texts.append(item["text"])
        turns = [from_openai_style(turn) for turn in raw_turns]
        usage = Usage()
        for field in fields(usage):
            values = [getattr(turn, field.name) for turn in turns]
            if values and all(value is not None for value in values):
                setattr(usage, field.name, sum(values))
        ok = error is None and returncode == 0 and bool(raw_turns)
        if not ok and error is None:
            error = (stderr or "no turn.completed event").strip()[:500]
        return RunResult(
            ok=ok,
            text="\n".join(texts),
            usage=usage,
            session_id=session,
            num_turns=len(raw_turns) if raw_turns else None,
            error=error,
            raw=stdout,
            usage_raw={"turns": raw_turns} if raw_turns else None,
        )
