"""Task hooks (M5 Batch 7): the owner's own commands around a task.

    [hooks]
    pre_task = ["python scripts/check_env.py"]   # in the task worktree, before the first author attempt;
                                                 # a failure pauses the task (no provider call is made)
    post_task = ["python scripts/notify.py"]     # in the task worktree, after the run ends (any status)
    post_apply = ["python -m pytest -q"]         # in the project folder, after `agentforge apply` succeeded
    timeout_s = 300

Commands run like acceptance commands (same runner, timeout and output cap). They get AGENTFORGE_TASK_ID,
AGENTFORGE_TASK_STATUS (post hooks) and AGENTFORGE_HOOK. A post hook's failure is reported and recorded, never
undoes anything. Hooks are not offered to agents and are never written by Nexora.
"""

from __future__ import annotations

from pathlib import Path

from . import gates as G

EVENTS = ("pre_task", "post_task", "post_apply")


class HookError(ValueError):
    pass


def configured(config) -> dict:
    table = config.table("hooks") if hasattr(config, "table") else {}
    out = {}
    for key, value in table.items():
        if key == "timeout_s":
            continue
        if key not in EVENTS:
            raise HookError(f"[hooks] {key} is not a known hook (known: {', '.join(EVENTS)})")
        if not (isinstance(value, list) and all(isinstance(c, str) and c.strip() for c in value)):
            raise HookError(f"[hooks] {key} must be a list of commands")
        out[key] = value
    return out


def run(config, ledger, event: str, task_id: str, cwd: Path, status: str | None = None) -> tuple[bool, str]:
    """Run one event's commands in order; stop at the first failure. (all passed, report)."""
    cmds = configured(config).get(event, [])
    if not cmds:
        return True, ""
    timeout = float((config.table("hooks") or {}).get("timeout_s", 300))
    env = {"AGENTFORGE_TASK_ID": task_id, "AGENTFORGE_HOOK": event}
    if status:
        env["AGENTFORGE_TASK_STATUS"] = status
    report = []
    for i, cmd in enumerate(cmds, 1):
        r = G.run_command(f"hook-{event}-{i}", cmd, Path(cwd), env=env, timeout_s=timeout)
        ledger.event(task_id, "hook.run", hook=event, command=cmd, exit_code=r.exit_code, seconds=r.seconds)
        report.append(f"{event} {cmd}: exit {r.exit_code}")
        if not r.passed:
            return False, "\n".join(report) + "\n" + (r.output or "")[-1500:]
    return True, "\n".join(report)
