"""Apply a verified task to the owner's checkout: the owner's one-click merge.

A task changes code only in its own worktree, on branch ``agentforge/<id>``. Once it is verified (tests passed and
review done: status ``awaiting_approval`` or ``completed``), the owner can bring the branch into the branch that is
checked out in the main folder. This is still a human merge: the CLI refuses without ``--yes``, and the extension
asks for a confirmation first. It never pushes, never touches a remote, and refuses when the main folder has
uncommitted changes to tracked files, so nothing of the owner's can be lost. A conflict aborts the merge and leaves
the folder as it was. ``git reset --merge ORIG_HEAD`` undoes an applied merge.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .workspace import GitError, git

APPLICABLE = ("awaiting_approval", "completed")


class ApplyError(ValueError):
    pass


@dataclass
class Applied:
    task_id: str
    branch: str
    into: str
    commit: str
    files: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = [
            f"applied {self.task_id}: merged {self.branch} into {self.into} ({self.commit[:10]})",
            f"{len(self.files)} file(s) changed:",
            *[f"  {f}" for f in self.files[:50]],
        ]
        if len(self.files) > 50:
            lines.append(f"  ... and {len(self.files) - 50} more")
        lines.append("Nothing was pushed. To undo: git reset --merge ORIG_HEAD")
        return "\n".join(lines)


def apply_task(root: Path, ledger, task_id: str, actor: str) -> Applied:
    if actor != "owner":
        raise ApplyError("only the owner can apply a task (re-run with --yes)")
    row = ledger.task(task_id)
    if row is None:
        raise ApplyError(f"no task {task_id} in this project")
    if row["status"] not in APPLICABLE:
        raise ApplyError(
            f"task {task_id} is {row['status']}: only a verified task (tests passed and reviewed) can be applied"
        )
    branch = row["branch"]
    if not branch:
        raise ApplyError(f"task {task_id} has no branch (a multi-repo task is applied per repository)")
    try:
        git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
    except GitError as exc:
        raise ApplyError(f"branch {branch} no longer exists") from exc
    into = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if into == "HEAD":
        raise ApplyError("the main folder is on a detached HEAD: check out a branch first")
    if into == branch:
        raise ApplyError(f"the main folder already has {branch} checked out")
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise ApplyError("the main folder has uncommitted changes: commit or stash them first, then apply")
    before = git(root, "rev-parse", "HEAD")
    if _is_ancestor(root, branch):
        raise ApplyError(f"{branch} is already part of {into}: nothing to apply")
    try:
        git(root, "merge", "--no-ff", "--no-edit", "-m", f"Apply AgentForge task {task_id} ({branch})", branch)
    except GitError as exc:
        git(root, "merge", "--abort", check=False)
        raise ApplyError(
            f"could not merge {branch} cleanly; the folder is unchanged. Merge it by hand. ({exc})"
        ) from exc
    commit = git(root, "rev-parse", "HEAD")
    files = [f for f in git(root, "diff", "--name-only", before, commit).splitlines() if f]
    ledger.event(task_id, "task.applied", branch=branch, into=into, commit=commit, actor=actor)
    return Applied(task_id, branch, into, commit, files)


def _is_ancestor(root: Path, branch: str) -> bool:
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", branch, "HEAD"],
            cwd=root,
            capture_output=True,
            stdin=subprocess.DEVNULL,
        ).returncode
        == 0
    )
