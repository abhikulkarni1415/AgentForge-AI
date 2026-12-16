import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentforge.config import DEFAULT_TOML, Config  # noqa: E402
from agentforge.ledger import Ledger  # noqa: E402


def sh(cwd, *cmd):
    # Bounded so a stuck git call fails the test instead of hanging the whole run.
    return subprocess.run(
        cmd,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        timeout=60,
    ).stdout


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "proj")


def make_repo(root):
    """A small git repo with a failing add(); `root` may contain spaces or non-ASCII characters."""
    root.mkdir(parents=True)
    sh(root, "git", "init", "-q", "-b", "main")
    sh(root, "git", "config", "user.email", "t@example.com")
    sh(root, "git", "config", "user.name", "t")
    (root / "src").mkdir()
    (root / "src" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "README.md").write_text("# demo\n")
    sh(root, "git", "add", "-A")
    sh(root, "git", "commit", "-q", "-m", "init")
    return root


def make_config(root, extra_toml=""):
    text = DEFAULT_TOML.replace(
        "[providers.claude]", '[providers.author]\ntype = "fake"\nenabled = true\nrole = "coding"\n\n[providers.claude]'
    )
    text = text.replace('coding = ["claude"]', 'coding = ["author"]').replace(
        'review = ["codex", "claude"]', 'review = ["reviewer"]'
    )
    text += '\n[providers.reviewer]\ntype = "fake"\nenabled = true\nrole = "review"\n' + extra_toml
    (root / ".agentforge").mkdir(exist_ok=True)
    (root / ".agentforge" / "config.toml").write_text(text)
    cfg = Config.load(root)
    return cfg, Ledger(cfg.db_path)


def stub_cli(monkeypatch, bindir, name, body):
    """Put a stub `name` CLI first on PATH; `body` is Python source run with the stub's argv.

    Works on POSIX (a sh wrapper) and on Windows (a .cmd wrapper, like the npm shims of the real CLIs).
    Fails the test if `name` would still resolve to anything outside `bindir`, so a test can never
    reach a real provider CLI (B4: a ':'-joined PATH on Windows used to do exactly that).
    """
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / f"{name}_stub.py"
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        (bindir / f"{name}.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        wrapper = bindir / name
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ.get("PATH", ""))
    found = shutil.which(name)
    if not found or os.path.dirname(os.path.abspath(found)) != os.path.abspath(bindir):
        pytest.fail(f"stub {name!r} does not shadow the real CLI (resolved to {found!r})")
    return script
