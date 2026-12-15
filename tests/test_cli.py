import os

from conftest import sh

from agentforge.cli import main


def snapshot(root):
    return {
        p: p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts and ".agentforge" not in p.parts
    }


def test_enable_disable_restores_tracked_files_exactly(repo):
    (repo / "AGENTS.md").write_text("# Rules\nkeep me")  # no trailing newline on purpose
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", "rules")
    before = snapshot(repo)
    assert main(["-C", str(repo), "enable", "--instructions"]) == 0
    assert "agentforge:begin" in (repo / "AGENTS.md").read_text()
    assert (repo / "CLAUDE.md").exists()
    assert sh(repo, "git", "status", "--porcelain", "--", ".agentforge") == ""  # state dir ignored
    assert main(["-C", str(repo), "disable"]) == 0
    assert snapshot(repo) == before
    assert sh(repo, "git", "status", "--porcelain") == ""


def test_run_refused_when_disabled(repo, tmp_path, capsys):
    task = tmp_path / "t.toml"
    task.write_text('[task]\nid = "x"\nobjective = "y"\nacceptance = ["true"]\n')
    try:
        main(["-C", str(repo), "run", str(task)])
    except SystemExit as exc:
        assert "not enabled" in str(exc)
    main(["-C", str(repo), "enable"])
    os.environ["AGENTFORGE_DISABLED"] = "1"
    try:
        main(["-C", str(repo), "run", str(task)])
    except SystemExit as exc:
        assert "switched off" in str(exc)
    finally:
        del os.environ["AGENTFORGE_DISABLED"]


def test_two_projects_have_separate_ledgers(repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    sh(other, "git", "init", "-q")
    main(["-C", str(repo), "enable"])
    main(["-C", str(other), "enable"])
    assert (repo / ".agentforge" / "ledger.sqlite3").exists()
    assert (other / ".agentforge" / "ledger.sqlite3").exists()


def test_python_dash_m_entry_point(repo):
    import subprocess
    import sys
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src"
    out = subprocess.run(
        [sys.executable, "-m", "agentforge", "--version"],
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "PYTHONPATH": str(src)},
    )
    assert out.returncode == 0 and out.stdout.strip() == __import__("agentforge").__version__
