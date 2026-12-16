"""Stop a task (M5 Batch 2).

`agentforge cancel <task>` does two things:

1. It writes a marker file `<state>/cancel/<task>`. A run checks the marker before every author attempt and before
   the review, so a run in another terminal stops at the next step boundary and the task becomes `cancelled`.
2. If the task runs in the background (started by the MCP server, which records `<state>/logs/<task>.pid`), it ends
   that process and its children at once: the process group on POSIX (only when the recorded process leads its own
   group, so a shell is never hit), `taskkill /T /F` on Windows.

Nothing is deleted: the worktree and branch stay, and `agentforge resume <task>` clears the marker and continues.
"""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path

from .mcp_server import pid_alive


def marker(state_dir, task_id: str) -> Path:
    return Path(state_dir) / "cancel" / task_id


def requested(state_dir, task_id: str) -> bool:
    return marker(state_dir, task_id).exists()


def clear(state_dir, task_id: str) -> None:
    try:
        marker(state_dir, task_id).unlink()
    except FileNotFoundError:
        pass


def _pid(state_dir, task_id: str) -> int | None:
    path = Path(state_dir) / "logs" / f"{task_id}.pid"
    try:
        pid = int(path.read_text().strip() or 0)
    except (OSError, ValueError):
        return None
    return pid if pid > 0 and pid_alive(pid) else None


def kill_tree(pid: int) -> bool:
    """End a background run and the provider processes it started. True when a signal was sent."""
    if os.name == "nt":
        rc = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True).returncode
        return rc == 0
    try:
        if os.getpgid(pid) == pid:  # started with start_new_session: it leads its own group
            os.killpg(pid, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    return True


def request(config, ledger, task_id: str, done_states) -> str:
    """Cancel a task. Returns a one-line report; raises KeyError for an unknown task, ValueError if finished."""
    row = ledger.task(task_id)
    if row is None:
        raise KeyError(task_id)
    if row["status"] in done_states:
        raise ValueError(f"task {task_id} is already {row['status']}; nothing to cancel")
    if row["status"] == "cancelled":
        return f"task {task_id} is already cancelled"
    path = marker(config.state_dir, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("cancel requested\n")
    pid = _pid(config.state_dir, task_id)
    killed = kill_tree(pid) if pid else False
    if killed or row["status"] != "running":
        _mark_cancelled(ledger, task_id)
        how = f"stopped background run (pid {pid})" if killed else "it was not running"
        return f"cancelled {task_id}: {how}. The branch and worktree are kept; `agentforge resume {task_id}` continues."
    return (
        f"cancel requested for {task_id}: the run stops before its next step (a provider call already in progress "
        "finishes first). Stop that terminal with Ctrl+C to end it at once."
    )


def _mark_cancelled(ledger, task_id: str) -> None:
    for s in ledger.steps(task_id):
        if s["status"] == "running":
            ledger.finish_step(s["id"], "cancelled")
    ledger.update_task(task_id, status="cancelled")
