"""Antigravity CLI via the official headless mode: agy -p --output-format json."""

from __future__ import annotations

import json

from ..usage import Usage, as_int
from . import contract as _contract
from .base import Adapter, RunRequest, RunResult
from .contract import SUPPORTED, UNSUPPORTED, UNVERIFIED, Capability, ModelInfo


class AntigravityAdapter(Adapter):
    name = "agy"
    binary = "agy"
    capabilities = {"edit": True, "resume": True, "usage": True, "cost": False}

    def declared(self) -> dict[str, Capability]:
        caps = super().declared()
        caps.update(
            auth=Capability(SUPPORTED, "the CLI's own login; the kernel never reads it"),
            model_discovery=Capability(SUPPORTED, "agy models"),
            model_selection=Capability(SUPPORTED, "--model"),
            reasoning=Capability(UNSUPPORTED, "no effort flag; the reasoning level is part of the model id"),
            resume=Capability(SUPPORTED, "--conversation <id>"),
            streaming=Capability(UNSUPPORTED, "--output-format json returns one reply at the end"),
            tools=Capability(
                UNSUPPORTED,
                "the kernel cannot restrict tools: read_only is NOT enforced; agy's own permissions.allow applies",
            ),
            usage=Capability(UNVERIFIED, "usage field names are undocumented; unknown usage stays None"),
            quota=Capability(UNVERIFIED),
            context_limit=Capability(UNVERIFIED),
            unattended=Capability(
                UNVERIFIED,
                "the Antigravity terms are unclear about automated use; needs owner approval (see docs/PROVIDERS.md)",
            ),
        )
        return caps

    def discover_models(self) -> list[ModelInfo]:
        return _contract.parse_agy_models(_contract.run_command([self.binary, "models"]))

    def build_command(self, req: RunRequest) -> list[str]:
        cmd = [self.binary, "-p", req.prompt, "--output-format", "json"]
        if req.model:
            cmd += ["--model", req.model]
        if req.resume_session:
            cmd += ["--conversation", req.resume_session]
        # Tool permissions come from scoped permissions.allow rules in agy settings;
        # this adapter never passes --dangerously-skip-permissions.
        return cmd

    def parse(self, stdout: str, stderr: str, returncode: int) -> RunResult:
        try:
            data = json.loads(stdout.strip()) if stdout.strip() else None
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict):
            return RunResult(False, error=(stderr or stdout or "no JSON output").strip()[:500], raw=stdout)
        u = data.get("usage") or {}
        usage = Usage(
            input_tokens=as_int(u.get("input_tokens")),
            output_tokens=as_int(u.get("output_tokens")),
            cache_read_tokens=as_int(u.get("cache_read_tokens")),
            reasoning_tokens=as_int(u.get("thinking_tokens")),
        )
        status = str(data.get("status") or "").lower()
        ok = returncode == 0 and status not in ("error", "failed", "cancelled")
        return RunResult(
            ok=ok,
            text=str(data.get("response") or ""),
            usage=usage,  # field names are not documented; anything missing stays unknown
            usage_raw=u or None,
            session_id=data.get("conversation_id"),
            error=None if ok else f"status {status or returncode}: {str(data.get('response') or stderr)[:400]}",
            raw=stdout,
        )
