"""`agentforge apply`: the owner's one-click merge of a verified task branch (no push, nothing lost)."""

import pytest
from conftest import make_config, sh
from m4_fixtures import add_task

from agentforge.apply import ApplyError, apply_task


def _task(repo, led, tid="fix-add", status="awaiting_approval"):
    add_task(led, tid, status=status)
    branch = f"agentforge/{tid}"
    sh(repo, "git", "checkout", "-q", "-b", branch)
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    sh(repo, "git", "commit", "-qam", "fix add")
    sh(repo, "git", "checkout", "-q", "main")
    led.update_task(tid, branch=branch)
    return branch


def test_apply_merges_verified_branch_and_records_event(repo):
    cfg, led = make_config(repo)
    _task(repo, led)
    done = apply_task(repo, led, "fix-add", "owner")
    assert "return a + b" in (repo / "src" / "calc.py").read_text()
    assert done.into == "main" and done.files == ["src/calc.py"]
    assert "git reset --merge ORIG_HEAD" in done.summary()
    events = led.db.execute("SELECT type FROM events WHERE task_id='fix-add'").fetchall()
    assert ("task.applied",) in [tuple(e) for e in events]
    with pytest.raises(ApplyError, match="already part"):
        apply_task(repo, led, "fix-add", "owner")


@pytest.mark.parametrize("actor", ["nexora", "agent", "candidate", ""])
def test_apply_is_owner_only(repo, actor):
    cfg, led = make_config(repo)
    _task(repo, led)
    with pytest.raises(ApplyError, match="only the owner"):
        apply_task(repo, led, "fix-add", actor)


@pytest.mark.parametrize("status", ["failed", "paused", "running", "needs_review", "queued"])
def test_apply_refuses_unverified_task(repo, status):
    cfg, led = make_config(repo)
    _task(repo, led, status=status)
    with pytest.raises(ApplyError, match="only a verified task"):
        apply_task(repo, led, "fix-add", "owner")
    assert "return a - b" in (repo / "src" / "calc.py").read_text()


def test_apply_refuses_dirty_folder_and_keeps_owner_changes(repo):
    cfg, led = make_config(repo)
    _task(repo, led)
    (repo / "README.md").write_text("# my unsaved work\n")
    with pytest.raises(ApplyError, match="uncommitted changes"):
        apply_task(repo, led, "fix-add", "owner")
    assert (repo / "README.md").read_text() == "# my unsaved work\n"


def test_apply_conflict_aborts_and_leaves_folder_unchanged(repo):
    cfg, led = make_config(repo)
    _task(repo, led)
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return b - a\n")
    sh(repo, "git", "commit", "-qam", "owner change")
    head = sh(repo, "git", "rev-parse", "HEAD").strip()
    with pytest.raises(ApplyError, match="could not merge"):
        apply_task(repo, led, "fix-add", "owner")
    assert sh(repo, "git", "rev-parse", "HEAD").strip() == head
    assert sh(repo, "git", "status", "--porcelain", "--untracked-files=no") == ""


def test_apply_unknown_task_and_missing_branch(repo):
    cfg, led = make_config(repo)
    with pytest.raises(ApplyError, match="no task"):
        apply_task(repo, led, "nope", "owner")
    add_task(led, "nobranch")
    with pytest.raises(ApplyError, match="no branch"):
        apply_task(repo, led, "nobranch", "owner")
    led.update_task("nobranch", branch="agentforge/gone")
    with pytest.raises(ApplyError, match="no longer exists"):
        apply_task(repo, led, "nobranch", "owner")


def test_cli_apply_needs_yes(repo, capsys, monkeypatch):
    from agentforge import cli

    cfg, led = make_config(repo)
    _task(repo, led)
    monkeypatch.chdir(repo)
    assert cli.main(["apply", "fix-add"]) == 2
    assert "return a - b" in (repo / "src" / "calc.py").read_text()
    assert cli.main(["apply", "fix-add", "--yes"]) == 0
    assert "applied fix-add" in capsys.readouterr().out


def test_apply_is_not_an_mcp_tool():
    """Agents reach the Kernel through MCP; applying (merging) must stay with the owner."""
    from agentforge import mcp_server

    names = [t["name"] for t in mcp_server.TOOLS]
    assert not [n for n in names if "apply" in n or "merge" in n]
