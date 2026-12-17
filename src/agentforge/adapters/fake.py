"""Deterministic fake provider for tests and dry runs. It follows a script of actions."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..usage import Usage
from .base import Adapter, RunRequest, RunResult
from .contract import SUPPORTED, Capability


@dataclass
class FakeStep:
    writes: dict[str, str] = field(default_factory=dict)
    text: str = "done"
    ok: bool = True
    error_kind: str | None = None
    usage: Usage = field(default_factory=lambda: Usage(100, 20, 0, 0, 0, None))


class FakeAdapter(Adapter):
    enforces_read_only = True
    name = "fake"
    binary = None
    capabilities = {"edit": True, "resume": True, "usage": True, "cost": False}

    def __init__(self, config=None, script: list[FakeStep] | None = None, name: str | None = None):
        super().__init__(config)
        self.script = list(script or [FakeStep()])
        self.calls: list[RunRequest] = []
        if name:
            self.name = name

    def feature_support(self):
        note = "local test double; makes no external call"
        return {
            k: Capability(SUPPORTED, note)
            for k in ("input.image", "output.json_schema", "session.fork", "budget.max_usd", "tools.web_search")
        }

    def permission_support(self):
        note = "local test double; makes no external call"
        return {k: Capability(SUPPORTED, note) for k in ("tools.deny_web", "tools.deny_mcp", "exec.command.sandboxed")}

    def declared(self):
        caps = super().declared()
        caps["unattended"] = Capability(SUPPORTED, "local test double; makes no external call")
        return caps

    def run(self, req: RunRequest) -> RunResult:
        self.calls.append(req)
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if not req.read_only:
            for rel, content in step.writes.items():
                path = Path(req.workdir) / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
        if not step.ok:
            return RunResult(False, error=step.text, error_kind=step.error_kind or "failed", usage=step.usage)
        return RunResult(True, text=step.text, usage=step.usage, session_id=f"fake-{len(self.calls)}")
