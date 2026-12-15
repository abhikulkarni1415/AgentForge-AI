"""Deterministic quality gates that run outside the agent process."""

from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass

SECRET_PATTERNS = [
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openai-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{32,}")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("freellmapi-key", re.compile(r"\bfreellmapi-[A-Za-z0-9_\-]{16,}")),
    ("slack-token", re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}")),
]


@dataclass
class GateResult:
    name: str
    command: str
    exit_code: int
    output: str
    seconds: float

    @property
    def passed(self) -> bool:
        return self.exit_code == 0


def run_command(name: str, command: str, cwd, timeout_s: int = 900, env: dict | None = None) -> GateResult:
    start = time.monotonic()
    full_env = {**os.environ, **env} if env else None
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=full_env,
        )
        code, out = proc.returncode, (proc.stdout + proc.stderr)
    except subprocess.TimeoutExpired:
        code, out = 124, f"gate timed out after {timeout_s}s"
    return GateResult(name, command, code, out, time.monotonic() - start)


def secret_scan(diff_text: str) -> GateResult:
    hits = []
    for line in diff_text.splitlines():
        if not line.startswith("+") or line.startswith("+++"):
            continue
        for label, pat in SECRET_PATTERNS:
            if pat.search(line):
                hits.append(label)
    out = "no secrets found" if not hits else "possible secrets added: " + ", ".join(sorted(set(hits)))
    return GateResult("secret-scan", "builtin:secret-scan", 1 if hits else 0, out, 0.0)


def scope_gate(violations: list[str]) -> GateResult:
    out = "all changes inside scope" if not violations else "changed outside scope: " + ", ".join(violations[:20])
    return GateResult("scope", "builtin:scope", 1 if violations else 0, out, 0.0)
