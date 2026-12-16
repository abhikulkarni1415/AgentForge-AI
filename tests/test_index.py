"""M2 Phases 5-6: incremental index and retrieval. Local git repos only; no provider calls."""

from __future__ import annotations

import os
import subprocess

from conftest import sh

from agentforge.cli import main
from agentforge.index import Index, blob_hash, pattern_symbols, python_symbols, retrieve


def touch_later(path):
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def test_blob_hash_matches_git(repo):
    data = (repo / "src" / "calc.py").read_bytes()
    # --no-filters: hash the bytes as they are on disk. Without it, core.autocrlf=true (common on Windows) makes git
    # hash the LF-normalized content, while the index deliberately hashes the working-tree bytes.
    cmd = ["git", "hash-object", "--no-filters", "src/calc.py"]
    out = subprocess.run(cmd, cwd=repo, capture_output=True, text=True).stdout
    assert blob_hash(data) == out.strip()


def test_python_and_pattern_symbols():
    syms, refs, analysis = python_symbols(
        "import os\nfrom a.b import c\nclass K:\n    def m(self):\n        pass\n\ndef f():\n    return 1\n"
    )
    assert analysis == "complete" and ("os" in refs and "a.b" in refs)
    assert [(s[0], s[1], s[2]) for s in syms] == [("K", "class", None), ("m", "method", "K"), ("f", "function", None)]
    assert python_symbols("def (:")[2] == "failed"
    syms, refs, analysis = pattern_symbols(
        "typescript", ["import x from './y'", "export class A {", "}", "export const go = async (a) => {", "}"]
    )
    assert analysis == "partial" and [s[0] for s in syms] == ["A", "go"] and refs == ["./y"]
    assert pattern_symbols("markdown", ["# x"])[2] == "none"


def test_incremental_update_add_modify_delete_rename(repo, tmp_path):
    idx = Index(tmp_path / "i.db")
    s1 = idx.update(repo)
    assert s1["added"] == 2 and s1["files"] == 2
    s2 = idx.update(repo)
    assert s2["unchanged"] == 2 and s2["added"] == s2["modified"] == 0
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n")
    touch_later(repo / "src" / "calc.py")
    (repo / "src" / "new.py").write_text("class Thing:\n    pass\n")  # untracked, uncommitted
    s3 = idx.update(repo)
    assert s3["modified"] == 1 and s3["added"] == 1
    assert idx.find_symbol(repo, "sub")[0].path == "src/calc.py"
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "mv", "src/new.py", "src/thing.py")
    s4 = idx.update(repo)
    assert s4["renamed"] == 1 and s4["deleted"] == 0, s4
    (repo / "README.md").unlink()
    s5 = idx.update(repo)
    assert s5["deleted"] == 1
    assert not idx.find_files(repo, "README.md")


def test_sensitive_secret_binary_lock_and_excluded_files(repo, tmp_path):
    (repo / ".env").write_text("TOKEN=abc\n")
    (repo / "src" / "keys.py").write_text('K = "AKIAABCDEFGHIJKLMNOP"\n')
    (repo / "blob.bin").write_bytes(b"\0\1\2" * 10)
    (repo / "poetry.lock").write_text("[[package]]\nname = 'x'\n")
    idx = Index(tmp_path / "i.db")
    idx.update(repo)
    summary = idx.summary(repo)
    assert summary.get("skipped:sensitive/none") == 1
    assert summary.get("skipped:secret/none") == 1
    assert summary.get("skipped:binary/none") == 1
    assert summary.get("ok/metadata_only") == 1
    assert not idx.search_text(repo, "AKIAABCDEFGHIJKLMNOP")
    assert not idx.search_text(repo, "TOKEN")


def test_worktree_isolation_and_stale(repo, tmp_path):
    other = tmp_path / "wt"
    sh(repo, "git", "worktree", "add", "-q", str(other))
    (other / "src" / "only_here.py").write_text("def unique_fn():\n    return 1\n")
    idx = Index(tmp_path / "i.db")
    idx.update(repo)
    idx.update(other)
    assert idx.find_symbol(other, "unique_fn") and not idx.find_symbol(repo, "unique_fn")
    (repo / "src" / "calc.py").write_text("changed = 1\n")
    touch_later(repo / "src" / "calc.py")
    assert idx.stale(repo) == ["src/calc.py"]


def test_retrieve_bounded_with_provenance(repo, tmp_path):
    body = "def big():\n" + "".join(f"    x{i} = {i}\n" for i in range(200))
    (repo / "src" / "big.py").write_text(body)
    (repo / "tests").mkdir()
    (repo / "tests" / "test_calc.py").write_text(
        "from src.calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    )
    idx = Index(tmp_path / "i.db")
    idx.update(repo)
    hits = retrieve(idx, repo, "why does big fail", max_lines=20)
    big = next(h for h in hits if h.symbol == "big")
    assert big.line_end - big.line_start < 20 and "omitted" in big.text and big.blob
    assert idx.find_tests(repo, "add")[0].path == "tests/test_calc.py"
    assert any(h.path == "tests/test_calc.py" for h in idx.find_refs(repo, "calc"))
    assert idx.find_config(repo) == []


def test_index_version_change_rebuilds(repo, tmp_path):
    idx = Index(tmp_path / "i.db")
    idx.update(repo)
    idx.db.execute("UPDATE meta SET value='0' WHERE key='index_version'")
    idx.close()
    again = Index(tmp_path / "i.db")
    assert again.summary(repo) == {}


def test_cli_index(repo, capsys):
    assert main(["-C", str(repo), "index", "update"]) == 0
    assert main(["-C", str(repo), "index", "search", "add"]) == 0
    assert "src/calc.py" in capsys.readouterr().out
