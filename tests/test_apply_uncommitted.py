"""Owner's request (M5): applying a task must not commit. The changes land in the folder as uncommitted changes, so
they show in the editor's Source Control and the owner commits them. The old merge commit stays as an option."""

import json

import pytest
from conftest import make_config, sh
from m4_fixtures import add_task

from agentforge.apply import ApplyError, apply_mode, apply_task, unapply_task
from agentforge.cli import main
from agentforge.config import DEFAULT_TOML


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
    return sh(repo, "git", "rev-parse", "HEAD").strip()


def _status(repo):
    # .agentforge/ is excluded in a real project (`agentforge enable`); the test repo does not exclude it.
    lines = sh(repo, "git", "status", "--porcelain").splitlines()
    return sorted(line.strip() for line in lines if line.strip() and ".agentforge/" not in line)


def _uncommitted(repo, led, **kw):
    return apply_task(repo, led, "two-files", "owner", mode="uncommitted", state_dir=repo / ".agentforge", **kw)


def test_default_mode_is_uncommitted_and_bad_values_are_refused(repo):
    cfg, _ = make_config(repo)
    assert apply_mode(cfg) == "uncommitted"
    assert 'mode = "uncommitted"' in DEFAULT_TOML
    cfg.raw["apply"] = {"mode": "commit"}
    assert apply_mode(cfg) == "commit"
    cfg.raw["apply"] = {"mode": "push"}
    with pytest.raises(ApplyError, match="uncommitted"):
        apply_mode(cfg)


def test_uncommitted_apply_changes_files_but_commits_nothing(repo):
    _, led = make_config(repo)
    _task(repo, led)
    before = _head(repo)
    done = _uncommitted(repo, led)
    assert _head(repo) == before  # no commit in the owner's branch
    assert done.uncommitted and sorted(done.files) == ["README.md", "src/calc.py", "src/new.py"]
    assert "return a + b" in (repo / "src" / "calc.py").read_text()
    assert (repo / "src" / "new.py").read_text() == "X = 1\n"
    assert not (repo / "README.md").exists()
    # Source Control sees them: modified and deleted (not staged), the new file untracked.
    st = _status(repo)
    assert "M src/calc.py" in st and "D README.md" in st and "?? src/new.py" in st
    assert sh(repo, "git", "diff", "--cached", "--name-only").strip() == ""  # nothing staged
    summary = done.summary()
    assert "nothing was committed" in summary and "Source Control" in summary
    ev = json.loads(
        led.db.execute("SELECT data FROM events WHERE type='task.applied' ORDER BY id DESC LIMIT 1").fetchone()[0]
    )
    assert ev["mode"] == "uncommitted" and ev["apply_id"] and (repo / ".agentforge" / "applied").is_dir()


def test_uncommitted_apply_of_chosen_files(repo):
    _, led = make_config(repo)
    _task(repo, led)
    done = _uncommitted(repo, led, files=["src/new.py"])
    assert done.files == ["src/new.py"] and done.partial
    assert "return a - b" in (repo / "src" / "calc.py").read_text()  # not chosen
    assert (repo / "README.md").exists()
    with pytest.raises(ApplyError, match="not changed by task"):
        _uncommitted(repo, led, files=["setup.py"])


def test_uncommitted_apply_keeps_unrelated_edits_and_is_all_or_nothing(repo):
    _, led = make_config(repo)
    _task(repo, led)
    (repo / "setup.py").write_text("# the owner's own unsaved work\n")  # unrelated: allowed
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return b - a  # owner\n")  # conflicts
    with pytest.raises(ApplyError, match="do not apply cleanly"):
        _uncommitted(repo, led)
    assert not (repo / "src" / "new.py").exists()  # nothing half-applied
    assert (repo / "README.md").exists()
    assert "owner" in (repo / "src" / "calc.py").read_text()


def test_unapply_takes_uncommitted_changes_back_out(repo):
    _, led = make_config(repo)
    _task(repo, led)
    before = _head(repo)
    _uncommitted(repo, led)
    undone = unapply_task(repo, led, "two-files", "owner")
    assert undone.how == "reverse-patch" and "took the uncommitted changes back out" in undone.summary()
    assert _head(repo) == before and _status(repo) == []
    # It can be applied again and undone again (each apply has its own id).
    _uncommitted(repo, led)
    unapply_task(repo, led, "two-files", "owner")
    assert _status(repo) == []
    with pytest.raises(ApplyError, match="no apply to undo"):
        unapply_task(repo, led, "two-files", "owner")


def test_unapply_refuses_when_the_files_changed_since(repo):
    _, led = make_config(repo)
    _task(repo, led)
    _uncommitted(repo, led)
    (repo / "src" / "new.py").write_text("X = 2  # edited by the owner\n")
    with pytest.raises(ApplyError, match="changed since the apply"):
        unapply_task(repo, led, "two-files", "owner")
    assert "edited by the owner" in (repo / "src" / "new.py").read_text()


def test_uncommitted_apply_still_needs_a_verified_task_and_the_owner(repo):
    _, led = make_config(repo)
    _task(repo, led, status="running")
    with pytest.raises(ApplyError, match="only a verified task"):
        _uncommitted(repo, led)
    with pytest.raises(ApplyError, match="only the owner"):
        apply_task(repo, led, "two-files", "agent", mode="uncommitted")


def test_cli_apply_is_uncommitted_by_default_and_commit_on_request(repo, capsys):
    _, led = make_config(repo)
    _task(repo, led)
    before = _head(repo)
    assert main(["-C", str(repo), "apply", "two-files"]) == 2  # still needs --yes
    capsys.readouterr()
    assert main(["-C", str(repo), "apply", "two-files", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "nothing was committed" in out and _head(repo) == before
    assert main(["-C", str(repo), "unapply", "two-files", "--yes"]) == 0
    assert _status(repo) == []
    assert main(["-C", str(repo), "apply", "two-files", "--yes", "--commit"]) == 0
    assert _head(repo) != before  # the old merge commit, only when asked
