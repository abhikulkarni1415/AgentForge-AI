"""Git worktree per task. Worktrees isolate edits; they are not a security sandbox."""

from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path

from .reviewdiff import REVIEW_BUDGET, SMALL_DIFF, budget_diff


class GitError(RuntimeError):
    pass


# A git call that waits on a lock, a hook or a prompt must not hang a task forever.
GIT_TIMEOUT_S = 120


def git(cwd: Path, *args: str, check: bool = True, timeout: float = GIT_TIMEOUT_S) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {' '.join(args)}: timed out after {timeout}s") from exc
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout.strip()


class Workspace:
    def __init__(self, repo_root: Path, task_id: str, state_dir: Path, branch: str | None = None):
        self.repo = Path(repo_root)
        self.task_id = task_id
        self.path = state_dir / "worktrees" / task_id
        self.branch = branch or f"agentforge/{task_id}"

    def create(self, base: str | None = None) -> str:
        base_commit = git(self.repo, "rev-parse", base or "HEAD")
        if self.path.exists():
            return base_commit
        self.path.parent.mkdir(parents=True, exist_ok=True)
        git(self.repo, "worktree", "add", "-b", self.branch, str(self.path), base_commit)
        return base_commit

    def exists(self) -> bool:
        return (self.path / ".git").exists()

    def head(self) -> str:
        return git(self.path, "rev-parse", "HEAD")

    def checkpoint(self, message: str) -> str | None:
        git(self.path, "add", "-A")
        if not git(self.path, "status", "--porcelain"):
            return None
        git(
            self.path,
            "-c",
            "user.name=AgentForge Kernel",
            "-c",
            "user.email=kernel@agentforge.local",
            "commit",
            "-q",
            "--no-verify",
            "-m",
            message,
        )
        return self.head()

    def reset_to(self, commit: str) -> None:
        git(self.path, "reset", "-q", "--hard", commit)
        git(self.path, "clean", "-qfd")

    def changed_files(self, base_commit: str) -> list[str]:
        # -z: names come NUL-separated and unquoted, so spaces and non-ASCII names survive as-is.
        out = git(self.path, "diff", "--name-only", "-z", base_commit, "HEAD")
        return [name for name in out.split("\0") if name]

    def diff(self, base_commit: str, max_chars: int = 60000) -> str:
        return git(self.path, "-c", "core.quotepath=false", "diff", base_commit, "HEAD")[:max_chars]

    def review_diff(self, base_commit: str, budget: int = REVIEW_BUDGET, small: int = SMALL_DIFF) -> str:
        """The diff as the reviewer sees it: whole when small, otherwise budgeted (see ``reviewdiff``)."""
        full = git(
            self.path,
            "-c",
            "core.quotepath=false",
            "diff",
            "--no-color",
            "--no-ext-diff",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            base_commit,
            "HEAD",
        )
        stat = "" if len(full) <= small else git(self.path, "diff", "--stat=200", base_commit, "HEAD")
        return budget_diff(full, stat, small=small, budget=budget, where=f"the worktree {self.path}")

    def remove(self) -> None:
        if self.path.exists():
            git(self.repo, "worktree", "remove", "--force", str(self.path), check=False)


def out_of_scope(files: list[str], scope: list[str]) -> list[str]:
    def allowed(f: str) -> bool:
        return any(fnmatch.fnmatch(f, pat) or f.startswith(pat.rstrip("/") + "/") for pat in scope)

    return [f for f in files if not allowed(f)]
