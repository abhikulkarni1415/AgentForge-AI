import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentforge.config import DEFAULT_TOML, Config  # noqa: E402
from agentforge.ledger import Ledger  # noqa: E402


def sh(cwd, *cmd):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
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
