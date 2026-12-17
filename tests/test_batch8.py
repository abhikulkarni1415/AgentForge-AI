"""M5 Batch 8: per-file accept, undo of an apply, task changes and checkpoints (owner only, never a push)."""

import json

import pytest
from conftest import make_config, sh
from m4_fixtures import add_task

from agentforge.apply import ApplyError, apply_task, changes, unapply_task
from agentforge.cli import main


def _task(repo, led, tid="two-files", status="awaiting_approval"):
    add_task(led, tid, status=status)
    branch = f"agentforge/{tid}"
    sh(repo, "git", "checkout", "-q", "-b", branch)
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "src" / "new.py").write_text("X = 1\n")
    (repo / "README.md").unlink()
    sh(repo, "git", "add", "-A", "src", "README.md")
    sh(repo, "git", "commit", "-qm", "task work")
    sh(repo, "git", "checkout", "-q", "main")
    led.update_task(tid, branch=branch)
    return branch


def _head(repo):
    return sh(repo, "git", "rev-parse", "HEAD")


def test_changes_lists_files_with_counts(repo):
    _, led = make_config(repo)
    _task(repo, led)
    rows = {r["path"]: r for r in changes(repo, led, "two-files")}
    assert set(rows) == {"src/calc.py", "src/new.py", "README.md"}
    assert rows["src/new.py"]["added"] == 1 and rows["README.md"]["deleted"] == 1


def test_per_file_accept_brings_only_the_chosen_files(repo):
    _, led = make_config(repo)
    _task(repo, led)
    done = apply_task(repo, led, "two-files", "owner", files=["src/new.py", "README.md"])
    assert done.partial and done.files == ["src/new.py", "README.md"]
    assert (repo / "src" / "new.py").read_text() == "X = 1\n"
    assert not (repo / "README.md").exists()
    assert "return a - b" in (repo / "src" / "calc.py").read_text()  # not chosen: unchanged
    assert sh(repo, "git", "status", "--porcelain", "--untracked-files=no") == ""  # one clean commit
    assert "2 of 3 file(s)" in sh(repo, "git", "log", "-1", "--format=%s")


def test_per_file_accept_refuses_files_the_task_did_not_change(repo):
    _, led = make_config(repo)
    _task(repo, led)
    before = _head(repo)
    with pytest.raises(ApplyError, match="not changed by task"):
        apply_task(repo, led, "two-files", "owner", files=["setup.py"])
    assert _head(repo) == before


def test_per_file_accept_is_all_or_nothing_on_conflict(repo):
    _, led = make_config(repo)
    _task(repo, led)
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return b + a  # owner edit\n")
    sh(repo, "git", "commit", "-qam", "owner edit")
    before = _head(repo)
    with pytest.raises(ApplyError, match="nothing was changed"):
        apply_task(repo, led, "two-files", "owner", files=["src/new.py", "src/calc.py"])
    assert _head(repo) == before
    assert not (repo / "src" / "new.py").exists()
    assert sh(repo, "git", "status", "--porcelain", "--untracked-files=no") == ""


def test_unapply_removes_the_newest_apply(repo):
    _, led = make_config(repo)
    _task(repo, led)
    before = _head(repo)
    apply_task(repo, led, "two-files", "owner")
    undone = unapply_task(repo, led, "two-files", "owner")
    assert undone.how == "reset" and _head(repo) == before
    assert "return a - b" in (repo / "src" / "calc.py").read_text()
    with pytest.raises(ApplyError, match="no apply to undo"):
        unapply_task(repo, led, "two-files", "owner")


def test_unapply_after_later_commits_reverts_and_keeps_them(repo):
    _, led = make_config(repo)
    _task(repo, led)
    apply_task(repo, led, "two-files", "owner", files=["src/new.py"])
    (repo / "notes.txt").write_text("later work\n")
    sh(repo, "git", "add", "notes.txt")
    sh(repo, "git", "commit", "-qm", "later")
    undone = unapply_task(repo, led, "two-files", "owner")
    assert undone.how == "revert"
    assert not (repo / "src" / "new.py").exists()
    assert (repo / "notes.txt").exists()


def test_unapply_of_a_merge_after_later_commits(repo):
    _, led = make_config(repo)
    _task(repo, led)
    apply_task(repo, led, "two-files", "owner")
    (repo / "notes.txt").write_text("later work\n")
    sh(repo, "git", "add", "notes.txt")
    sh(repo, "git", "commit", "-qm", "later")
    assert unapply_task(repo, led, "two-files", "owner").how == "revert"
    assert "return a - b" in (repo / "src" / "calc.py").read_text() and (repo / "notes.txt").exists()


def test_unapply_is_owner_only_and_needs_a_clean_folder(repo):
    _, led = make_config(repo)
    _task(repo, led)
    apply_task(repo, led, "two-files", "owner")
    with pytest.raises(ApplyError, match="only the owner"):
        unapply_task(repo, led, "two-files", "agent")
    (repo / "src" / "calc.py").write_text("dirty\n")
    with pytest.raises(ApplyError, match="uncommitted"):
        unapply_task(repo, led, "two-files", "owner")


def test_cli_apply_files_unapply_changes_checkpoints(repo, capsys):
    _, led = make_config(repo)
    _task(repo, led)
    assert main(["-C", str(repo), "changes", "two-files", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 3
    assert main(["-C", str(repo), "apply", "two-files", "--files", "src/new.py"]) == 2  # no --yes
    assert main(["-C", str(repo), "apply", "two-files", "--yes", "--commit", "--files", "src/new.py"]) == 0
    assert "applied the chosen files" in capsys.readouterr().out
    assert main(["-C", str(repo), "unapply", "two-files"]) == 2
    assert main(["-C", str(repo), "unapply", "two-files", "--yes"]) == 0
    assert "unapplied two-files" in capsys.readouterr().out
    sid = led.start_step("two-files", "author", 1, "author")
    led.finish_step(sid, "done", commit_sha="abc1234567890")
    assert main(["-C", str(repo), "checkpoints", "two-files", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["commit"] == "abc1234567890"


def test_unapply_is_not_offered_over_mcp():
    from agentforge.mcp_server import TOOLS

    assert not any("apply" in t["name"] for t in TOOLS)
