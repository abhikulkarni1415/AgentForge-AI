"""Sample repositories for the M3 tests (local git only; nothing leaves the machine)."""

from __future__ import annotations

from pathlib import Path

from conftest import make_config, sh

from agentforge.m3_eval import ADMIN, BACKEND, MOBILE, OPS  # noqa: E402,F401 - shared with the evaluation


def write_repo(root: Path, files: dict, message: str = "init") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    if not (root / ".git").exists():
        sh(root, "git", "init", "-q", "-b", "main")
        sh(root, "git", "config", "user.email", "t@example.com")
        sh(root, "git", "config", "user.name", "t")
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / ".gitignore").write_text(".agentforge/\n")
    sh(root, "git", "add", "-A")
    sh(root, "git", "commit", "-q", "-m", message)
    return root


def backend(tmp_path: Path, extra_toml: str = ""):
    root = write_repo(tmp_path / "backend", BACKEND, "init: fix #7 order totals")
    cfg, ledger = make_config(root, extra_toml)
    return root, cfg, ledger


def workspace(tmp_path: Path):
    """A parent folder with four repositories listed under [repos.*]."""
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    write_repo(ws / "backend", BACKEND)
    write_repo(ws / "mobile", MOBILE)
    write_repo(ws / "admin", ADMIN)
    write_repo(ws / "ops", OPS)
    extra = "".join(f'\n[repos.{n}]\npath = "{n}"\n' for n in ("backend", "mobile", "admin", "ops"))
    extra += '\n[project]\nname = "shop"\n'
    cfg, ledger = make_config(ws, extra)
    return ws, cfg, ledger
