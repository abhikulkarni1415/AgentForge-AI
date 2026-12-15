"""Provider adapter interface. Adapters wrap official CLIs or APIs; they never hold credentials."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ..usage import Usage

QUOTA = re.compile(r"rate.?limit|usage limit|quota|too many requests|\b429\b|limit reached", re.I)
AUTH = re.compile(
    r"not (logged|signed) in|authentication required|unauthori[sz]ed|\b401\b|please (log|sign) in"
    r"|invalid (api )?key|incorrect api key",
    re.I,
)


@dataclass
class RunRequest:
    prompt: str
    workdir: Path
    read_only: bool = False
    max_turns: int | None = None
    timeout_s: int = 1800
    resume_session: str | None = None
    model: str | None = None


@dataclass
class RunResult:
    ok: bool
    text: str = ""
    usage: Usage = field(default_factory=Usage)
    session_id: str | None = None
    model: str | None = None
    error: str | None = None
    error_kind: str | None = None  # quota | auth | timeout | failed
    raw: str = ""


def classify(text: str) -> str:
    if QUOTA.search(text or ""):
        return "quota"
    if AUTH.search(text or ""):
        return "auth"
    return "failed"


class Adapter:
    name = "base"
    binary: str | None = None
    paid = False
    can_edit = True
    capabilities: dict = {}

    def __init__(self, config=None):
        self.config = config

    def available(self) -> bool:
        return self.binary is None or shutil.which(self.binary) is not None

    def build_command(self, req: RunRequest) -> list[str]:
        raise NotImplementedError

    def parse(self, stdout: str, stderr: str, returncode: int) -> RunResult:
        raise NotImplementedError

    def env(self) -> dict:
        return dict(os.environ)

    def run(self, req: RunRequest) -> RunResult:
        cmd = self.build_command(req)
        # On Windows the CLIs are .cmd shims that CreateProcess cannot find by bare name.
        cmd[0] = shutil.which(cmd[0]) or cmd[0]
        try:
            proc = subprocess.run(
                cmd,
                cwd=req.workdir,
                env=self.env(),
                capture_output=True,
                text=True,
                timeout=req.timeout_s,
                stdin=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            return RunResult(False, error=f"{cmd[0]} not found on PATH", error_kind="failed")
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout if isinstance(exc.stdout, str) else ""
            return RunResult(False, error=f"timed out after {req.timeout_s}s", error_kind="timeout", raw=out)
        result = self.parse(proc.stdout, proc.stderr, proc.returncode)
        if not result.ok and result.error_kind is None:
            result.error_kind = classify(f"{result.error}\n{proc.stderr}\n{proc.stdout[-2000:]}")
        return result
