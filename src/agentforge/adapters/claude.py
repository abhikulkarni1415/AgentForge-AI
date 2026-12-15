"""Claude Code via the official headless mode: claude -p --output-format json."""

from __future__ import annotations

import json

from ..usage import Usage, as_int
from .base import Adapter, RunRequest, RunResult


class ClaudeAdapter(Adapter):
    name = "claude"
    binary = "claude"
    capabilities = {"edit": True, "resume": True, "usage": True, "cost": True}

    def build_command(self, req: RunRequest) -> list[str]:
        cmd = [self.binary, "-p", req.prompt, "--output-format", "json"]
        cmd += ["--permission-mode", "plan" if req.read_only else "acceptEdits"]
        if req.max_turns:
            cmd += ["--max-turns", str(req.max_turns)]
        if req.model:
            cmd += ["--model", req.model]
        if req.resume_session:
            cmd += ["--resume", req.resume_session]
        return cmd

    def parse(self, stdout: str, stderr: str, returncode: int) -> RunResult:
        try:
            data = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else None
        except (json.JSONDecodeError, IndexError):
            data = None
        if not isinstance(data, dict):
            return RunResult(False, error=(stderr or stdout or "no JSON output").strip()[:500], raw=stdout)
        u = data.get("usage") or {}
        usage = Usage(
            input_tokens=as_int(u.get("input_tokens")),
            output_tokens=as_int(u.get("output_tokens")),
            cache_read_tokens=as_int(u.get("cache_read_input_tokens")),
            cache_write_tokens=as_int(u.get("cache_creation_input_tokens")),
            cost_usd=data.get("total_cost_usd") if isinstance(data.get("total_cost_usd"), (int, float)) else None,
        )
        ok = not data.get("is_error") and returncode == 0
        return RunResult(
            ok=ok,
            text=str(data.get("result") or ""),
            usage=usage,
            session_id=data.get("session_id"),
            error=None if ok else str(data.get("result") or data.get("subtype") or stderr)[:500],
            raw=stdout,
        )
