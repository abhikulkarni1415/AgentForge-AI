"""P8 regressions: git timeouts, UTF-8 subprocess output on Windows, and paths with spaces."""

import re
import subprocess
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import make_config, make_repo, sh, stub_cli

from agentforge import cli, workspace
from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.adapters.base import Adapter, RunRequest, RunResult
from agentforge.runner import Runner
from agentforge.spec import TaskSpec
from agentforge.workspace import GitError, Workspace, git

ROOT = Path(__file__).resolve().parents[1]

FIX = {"src/calc.py": "def add(a, b):\n    return a + b\n"}
TEST = "python -c \"import sys; sys.path.insert(0, 'src'); import calc; assert calc.add(2, 3) == 5\""
APPROVE = FakeStep(text='Looks right.\n{"verdict": "approve"}')


def test_git_timeout_raises_git_error(monkeypatch, tmp_path):
    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(workspace.subprocess, "run", hang)
    with pytest.raises(GitError, match="timed out after 5s"):
        git(tmp_path, "worktree", "add", "x", timeout=5)


def test_git_never_waits_on_stdin_and_decodes_utf8(monkeypatch, tmp_path):
    seen = {}

    def spy(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    monkeypatch.setattr(workspace.subprocess, "run", spy)
    assert git(tmp_path, "status") == "ok"
    assert seen["stdin"] is subprocess.DEVNULL
    assert seen["timeout"] == workspace.GIT_TIMEOUT_S
    assert seen["encoding"] == "utf-8" and seen["errors"] == "replace"


def test_git_output_round_trips_non_ascii(tmp_path):
    repo = make_repo(tmp_path / "café ✓ repo")
    (repo / "notes ✓.md").write_text("naïve\n", encoding="utf-8")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "-c", "i18n.commitEncoding=utf-8", "commit", "-qm", "café ✓ — done")
    assert git(repo, "log", "-1", "--format=%s") == "café ✓ — done"


def test_task_runs_in_a_repo_path_with_spaces(tmp_path):
    repo = make_repo(tmp_path / "my project dir")
    cfg, led = make_config(repo)
    adapters = {"author": FakeAdapter(script=[FakeStep(writes=FIX)]), "reviewer": FakeAdapter(script=[APPROVE])}
    spec = TaskSpec(id="fix-add", objective="Make add() return the sum", scope=["src/**"], acceptance=[TEST])
    out = Runner(cfg, led, adapters).run(spec)
    assert out.status == "awaiting_approval"
    assert "a + b" in sh(repo, "git", "show", "agentforge/fix-add:src/calc.py")


def test_worktree_diff_handles_file_names_with_spaces(tmp_path):
    repo = make_repo(tmp_path / "space repo")
    ws = Workspace(repo, "t1", tmp_path / "state dir")
    base = ws.create()
    (ws.path / "src" / "my módulo ✓.py").write_text("x = 'é'\n", encoding="utf-8")
    ws.checkpoint("add module")
    assert "src/my módulo ✓.py" in ws.changed_files(base)
    assert "x = 'é'" in ws.diff(base, max_chars=10_000)
    ws.remove()


def test_cli_adapter_with_spaces_in_binary_dir_and_workdir(monkeypatch, tmp_path):
    stub_cli(
        monkeypatch,
        tmp_path / "bin dir",
        "spacetool",
        "import os, sys\nsys.stdout.buffer.write(('cwd=' + os.getcwd()).encode('utf-8'))\n",
    )
    work = tmp_path / "work dir ✓"
    work.mkdir()

    class Tool(Adapter):
        binary = "spacetool"

        def build_command(self, req):
            return [self.binary]

        def parse(self, stdout, stderr, returncode):
            return RunResult(ok=returncode == 0, text=stdout.strip(), error=stderr or None)

    res = Tool().run(RunRequest("hi", work, timeout_s=60))
    assert res.ok, res.error
    assert res.text == f"cwd={work}"


def test_doctor_reports_unknown_agy_status_on_timeout(monkeypatch, tmp_path, capsys):
    make_config(tmp_path)
    monkeypatch.setattr(cli, "build_adapters", lambda cfg: {"agy": SimpleNamespace(available=lambda: True)})

    def hang(cmd, **kw):
        assert kw["timeout"] == 20
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(cli.subprocess, "run", hang)
    monkeypatch.setattr(cli, "_ws_root", lambda args: tmp_path)
    assert cli.cmd_doctor(Namespace(live=False)) == 0
    assert "sign-in status unknown" in capsys.readouterr().out


DOCS = [ROOT / "README.md", ROOT / "docs" / "PROVIDERS.md"]


def _blocks(text: str, lang: str) -> list[str]:
    return re.findall(rf"```{lang}\n(.*?)```", text, flags=re.S)


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_docs_have_powershell_examples_that_run_in_windows_powershell_5(doc):
    blocks = _blocks(doc.read_text(encoding="utf-8"), "powershell")
    assert blocks, f"{doc.name} has no PowerShell example"
    for block in blocks:
        # Windows PowerShell 5.1 has no pipeline chain operators and no POSIX env prefix.
        assert "&&" not in block and "||" not in block
        assert not re.search(r"^\s*[A-Z_]+=\S+\s", block, flags=re.M)
        assert "export " not in block
