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


MISSING_TOOL = re.compile(
    r"is not recognized as an internal or external command|command not found|: not found$",
    re.IGNORECASE | re.MULTILINE,
)


def missing_tool(result: GateResult) -> str | None:
    """The line saying a test command's tool is not installed, or None. Such a failure is about this machine,
    not the code: retrying the author cannot fix it."""
    if result.passed or result.command.startswith("builtin:"):
        return None
    if result.exit_code in (127, 9009):
        return (result.output.strip().splitlines() or [f"exit {result.exit_code}"])[-1][:300]
    out = result.output or ""
    # `python -m <tool>` with the tool not installed. A missing module imported by the code under test is a code
    # problem the author can fix, so only the module the command itself runs counts.
    run = re.search(r"-m\s+([\w.]+)", result.command)
    m = re.search(rf"No module named {re.escape(run.group(1))}\b.*$", out, re.MULTILINE) if run else None
    m = m or MISSING_TOOL.search(out)
    if not m:
        return None
    line_start = out.rfind("\n", 0, m.start()) + 1
    line_end = out.find("\n", m.end())
    return out[line_start : line_end if line_end != -1 else None].strip()[:300]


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
