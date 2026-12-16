"""Apply a verified task to the owner's checkout: the owner's one-click merge.

A task changes code only in its own worktree, on branch ``agentforge/<id>``. Once it is verified (tests passed and
review done: status ``awaiting_approval`` or ``completed``), the owner can bring the branch into the branch that is
checked out in the main folder. This is still a human merge: the CLI refuses without ``--yes``, and the extension
asks for a confirmation first. It never pushes, never touches a remote, and refuses when the main folder has
uncommitted changes to tracked files, so nothing of the owner's can be lost. A conflict aborts the merge and leaves
the folder as it was. ``git reset --merge ORIG_HEAD`` undoes an applied merge.

M5 Batch 8 adds, with the same rules (owner only, ``--yes``, clean folder, never a push):

- ``changes``: the files a verified task changed, with line counts, so the owner can choose;
- per-file accept: ``apply <id> --files a b`` brings only those files' changes in, as one commit made by
  ``git apply --index`` (all or nothing: if one file does not apply, nothing changes);
- uncommitted apply (the default since M5, owner's request): the task's changes are written into the owner's
  folder as uncommitted changes (``git apply``, all or nothing), so they show in the editor's Source Control and
  the owner reviews and commits them; nothing is committed in the owner's branch. ``[apply] mode = "commit"`` or
  ``apply --commit`` keeps the old merge commit;
- ``unapply``: undoes the last apply of a task. While that apply is still the newest commit it is removed with
  ``git reset --keep`` (which refuses to touch local changes); after newer commits it is reverted with a new
  commit (``git revert``), so no later work is lost.
"""

from __future__ import annotations

import secrets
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
    partial: bool = False
    uncommitted: bool = False

    def summary(self) -> str:
        if self.uncommitted:
            lines = [
                f"applied {self.task_id}: {len(self.files)} file(s) from {self.branch} are now uncommitted changes "
                f"in your folder (on {self.into}); nothing was committed:",
                *[f"  {f}" for f in self.files[:50]],
            ]
            if len(self.files) > 50:
                lines.append(f"  ... and {len(self.files) - 50} more")
            lines.append(
                "Review them in Source Control and commit them yourself. "
                f"To take them back out: agentforge unapply {self.task_id} --yes"
            )
            return "\n".join(lines)
        how = "applied the chosen files of" if self.partial else "merged"
        lines = [
            f"applied {self.task_id}: {how} {self.branch} into {self.into} ({self.commit[:10]})",
            f"{len(self.files)} file(s) changed:",
            *[f"  {f}" for f in self.files[:50]],
        ]
        if len(self.files) > 50:
            lines.append(f"  ... and {len(self.files) - 50} more")
        undo = f"agentforge unapply {self.task_id} --yes"
        if not self.partial:
            undo += " (or git reset --merge ORIG_HEAD)"
        lines.append(f"Nothing was pushed. To undo: {undo}")
        return "\n".join(lines)


def apply_mode(config) -> str:
    mode = str((config.table("apply") if hasattr(config, "table") else {}).get("mode", "uncommitted"))
    if mode not in ("uncommitted", "commit"):
        raise ApplyError('[apply] mode must be "uncommitted" or "commit"')
    return mode


def apply_task(
    root: Path,
    ledger,
    task_id: str,
    actor: str,
    files: list[str] | None = None,
    mode: str = "commit",
    state_dir: Path | None = None,
) -> Applied:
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
    if mode == "uncommitted":
        return _apply_uncommitted(root, ledger, task_id, actor, branch, into, files, state_dir)
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise ApplyError("the main folder has uncommitted changes: commit or stash them first, then apply")
    before = git(root, "rev-parse", "HEAD")
    if _is_ancestor(root, branch):
        raise ApplyError(f"{branch} is already part of {into}: nothing to apply")
    if files:
        return _apply_files(root, ledger, task_id, actor, branch, into, before, files)
    try:
        git(root, "merge", "--no-ff", "--no-edit", "-m", f"Apply AgentForge task {task_id} ({branch})", branch)
    except GitError as exc:
        git(root, "merge", "--abort", check=False)
        raise ApplyError(
            f"could not merge {branch} cleanly; the folder is unchanged. Merge it by hand. ({exc})"
        ) from exc
    commit = git(root, "rev-parse", "HEAD")
    files = [f for f in git(root, "diff", "--name-only", before, commit).splitlines() if f]
    ledger.event(task_id, "task.applied", branch=branch, into=into, commit=commit, before=before, actor=actor)
    return Applied(task_id, branch, into, commit, files)


def _verified_branch(root: Path, ledger, task_id: str) -> str:
    row = ledger.task(task_id)
    if row is None:
        raise ApplyError(f"no task {task_id} in this project")
    if not row["branch"]:
        raise ApplyError(f"task {task_id} has no branch (a multi-repo task is applied per repository)")
    try:
        git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{row['branch']}")
    except GitError as exc:
        raise ApplyError(f"branch {row['branch']} no longer exists") from exc
    return row["branch"]


def changes(root: Path, ledger, task_id: str) -> list[dict]:
    """[{path, added, deleted}] for what the task's branch changes relative to the checked-out branch.

    Counts are None for binary files (git reports "-")."""
    branch = _verified_branch(root, ledger, task_id)
    base = git(root, "merge-base", "HEAD", branch)
    out = []
    for line in git(root, "diff", "--numstat", "--no-renames", "-z", base, branch).split("\0"):
        if not line:
            continue
        added, deleted, path = line.split("\t", 2)
        out.append(
            {
                "path": path,
                "added": None if added == "-" else int(added),
                "deleted": None if deleted == "-" else int(deleted),
            }
        )
    return out


def _apply_files(root, ledger, task_id, actor, branch, into, before, files) -> Applied:
    wanted = list(dict.fromkeys(f.replace("\\", "/").strip() for f in files if f.strip()))
    changed = {c["path"] for c in changes(root, ledger, task_id)}
    unknown = [f for f in wanted if f not in changed]
    if unknown:
        raise ApplyError(f"not changed by task {task_id}: {', '.join(unknown)}")
    base = git(root, "merge-base", "HEAD", branch)
    patch = subprocess.run(
        ["git", "diff", "--binary", "--no-renames", base, branch, "--", *wanted],
        cwd=root,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    if patch.returncode != 0 or not patch.stdout:
        raise ApplyError(f"could not read the changes of {branch}: {patch.stderr.decode(errors='replace').strip()}")
    done = subprocess.run(
        ["git", "apply", "--index", "--binary", "-"], cwd=root, input=patch.stdout, capture_output=True
    )
    if done.returncode != 0:
        raise ApplyError(
            "the chosen files do not apply cleanly to your branch; nothing was changed. "
            f"({done.stderr.decode(errors='replace').strip()[:400]})"
        )
    git(root, "commit", "-q", "-m", f"Apply AgentForge task {task_id}: {len(wanted)} of {len(changed)} file(s)")
    commit = git(root, "rev-parse", "HEAD")
    ledger.event(
        task_id, "task.applied", branch=branch, into=into, commit=commit, before=before, actor=actor, files=wanted
    )
    return Applied(task_id, branch, into, commit, wanted, partial=True)


def _patch(root: Path, branch: str, files: list[str] | None) -> bytes:
    base = git(root, "merge-base", "HEAD", branch)
    proc = subprocess.run(
        ["git", "diff", "--binary", "--no-renames", base, branch, "--", *(files or [])],
        cwd=root,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise ApplyError(f"could not read the changes of {branch}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def _git_apply(root: Path, patch: bytes, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "apply", "--binary", *extra, "-"], cwd=root, input=patch, capture_output=True)


def _apply_uncommitted(root, ledger, task_id, actor, branch, into, files, state_dir) -> Applied:
    """Write the task's changes into the folder without committing: modified files show as changed, new files as
    untracked, in Source Control. All or nothing: `git apply --check` first, so a conflict changes nothing."""
    import hashlib

    if files:
        wanted = list(dict.fromkeys(f.replace("\\", "/").strip() for f in files if f.strip()))
        changed = {c["path"] for c in changes(root, ledger, task_id)}
        unknown = [f for f in wanted if f not in changed]
        if unknown:
            raise ApplyError(f"not changed by task {task_id}: {', '.join(unknown)}")
    else:
        wanted = None
    patch = _patch(root, branch, wanted)
    if not patch:
        raise ApplyError(f"{branch} changes nothing relative to your branch")
    check = _git_apply(root, patch, "--check")
    if check.returncode != 0:
        raise ApplyError(
            "the changes do not apply cleanly to your folder (you may have edited the same files); nothing was "
            f"changed. ({check.stderr.decode(errors='replace').strip()[:400]})"
        )
    done = _git_apply(root, patch)
    if done.returncode != 0:
        raise ApplyError(f"git apply failed: {done.stderr.decode(errors='replace').strip()[:400]}")
    names = [
        line.split("\t")[-1]
        for line in subprocess.run(["git", "apply", "--numstat", "-"], cwd=root, input=patch, capture_output=True)
        .stdout.decode("utf-8", errors="replace")
        .splitlines()
        if line.strip()
    ]
    digest = hashlib.sha256(patch).hexdigest()
    apply_id = secrets.token_hex(6)
    saved = None
    if state_dir is not None:
        d = Path(state_dir) / "applied"
        d.mkdir(parents=True, exist_ok=True)
        saved = d / f"{task_id}-{apply_id}.patch"
        saved.write_bytes(patch)
    ledger.event(
        task_id,
        "task.applied",
        branch=branch,
        into=into,
        mode="uncommitted",
        apply_id=apply_id,
        patch=str(saved) if saved else None,
        sha256=digest,
        files=names,
        actor=actor,
    )
    return Applied(task_id, branch, into, "", names, partial=bool(files), uncommitted=True)


@dataclass
class Unapplied:
    task_id: str
    commit: str
    how: str
    new_head: str

    def summary(self) -> str:
        what = {
            "reset": "removed the apply commit",
            "revert": "reverted it with a new commit",
            "reverse-patch": "took the uncommitted changes back out",
        }[self.how]
        return (
            f"unapplied {self.task_id}: {what} ({self.commit[:10]}); HEAD is now {self.new_head[:10]}. "
            "Nothing was pushed."
        )


def unapply_task(root: Path, ledger, task_id: str, actor: str) -> Unapplied:
    """Undo the newest apply of a task that is not undone yet."""
    import json

    if actor != "owner":
        raise ApplyError("only the owner can undo an apply (re-run with --yes)")
    if ledger.task(task_id) is None:
        raise ApplyError(f"no task {task_id} in this project")
    rows = ledger.db.execute(
        "SELECT type, data FROM events WHERE task_id=? AND type IN ('task.applied','task.unapplied') ORDER BY id",
        (task_id,),
    ).fetchall()

    def key(d: dict):
        return d.get("commit") or d.get("apply_id")

    undone = {key(json.loads(d)) for t, d in rows if t == "task.unapplied"}
    applied = [json.loads(d) for t, d in rows if t == "task.applied" and key(json.loads(d)) not in undone]
    if not applied:
        raise ApplyError(f"task {task_id} has no apply to undo")
    ev = applied[-1]
    if ev.get("mode") == "uncommitted":
        return _unapply_uncommitted(root, ledger, task_id, actor, ev)
    commit = ev["commit"]
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise ApplyError("the main folder has uncommitted changes: commit or stash them first, then undo")
    if not _is_ancestor(root, commit):
        raise ApplyError(f"the apply commit {commit[:10]} is not in the checked-out branch; nothing to undo here")
    head = git(root, "rev-parse", "HEAD")
    if head == commit and ev.get("before"):
        git(root, "reset", "-q", "--keep", ev["before"])
        how = "reset"
    else:
        parents = git(root, "rev-list", "--parents", "-n", "1", commit).split()[1:]
        args = ["revert", "--no-edit", *(["-m", "1"] if len(parents) > 1 else []), commit]
        try:
            git(root, *args)
        except GitError as exc:
            git(root, "revert", "--abort", check=False)
            raise ApplyError(f"the apply cannot be reverted cleanly; the folder is unchanged. ({exc})") from exc
        how = "revert"
    new_head = git(root, "rev-parse", "HEAD")
    ledger.event(task_id, "task.unapplied", commit=commit, how=how, head=new_head, actor=actor)
    return Unapplied(task_id, commit, how, new_head)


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


def _unapply_uncommitted(root: Path, ledger, task_id: str, actor: str, ev: dict) -> Unapplied:
    """Take uncommitted applied changes back out (reverse patch). Refused when the files changed since."""
    path = ev.get("patch")
    if not path or not Path(path).exists():
        raise ApplyError("the saved patch of that apply is gone; undo it in Source Control (Discard Changes)")
    patch = Path(path).read_bytes()
    check = _git_apply(root, patch, "-R", "--check")
    if check.returncode != 0:
        raise ApplyError(
            "those files changed since the apply (edited or committed); nothing was changed. Undo it in Source "
            "Control instead."
        )
    done = _git_apply(root, patch, "-R")
    if done.returncode != 0:
        raise ApplyError(f"git apply -R failed: {done.stderr.decode(errors='replace').strip()[:400]}")
    head = git(root, "rev-parse", "HEAD")
    ledger.event(task_id, "task.unapplied", apply_id=ev.get("apply_id"), how="reverse-patch", head=head, actor=actor)
    return Unapplied(task_id, ev.get("apply_id", ""), "reverse-patch", head)
