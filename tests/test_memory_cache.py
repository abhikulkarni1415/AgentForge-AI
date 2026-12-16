"""M2 Phases 8-9: memory kinds, verification, invalidation, sharing rules; analysis cache safety. No live calls."""

from __future__ import annotations

import pytest

from agentforge.cache import AnalysisCache, CacheRefused
from agentforge.cli import main
from agentforge.ledger import Ledger
from agentforge.memory import Memory, MemoryStoreError, render


def test_kinds_and_trust_rules(repo, tmp_path):
    mem = Memory(Ledger(tmp_path / "l.db"), repo)
    with pytest.raises(MemoryStoreError):
        mem.add("add() is wrong", "fact", "bug", "model")  # model output is not a fact
    with pytest.raises(MemoryStoreError):
        mem.add("use tabs", "decision", "preference", "model")
    with pytest.raises(MemoryStoreError):
        mem.add("key AKIAABCDEFGHIJKLMNOP", "observation", "bug", "model")  # secrets are never stored
    obs = mem.add("add() subtracts instead of adding", "observation", "bug", "model")
    hyp = mem.add("the bug came from a refactor", "hypothesis", "bug", "model")
    mem.add("Never push without approval", "decision", "preference", "user")
    with pytest.raises(MemoryStoreError):
        mem.promote(obs, "model", "it looks right")
    with pytest.raises(MemoryStoreError):
        mem.promote(obs, "test", "")
    mem.promote(obs, "test", "tests/test_calc.py fails with 3 != -1")
    got = {r.id: r for r in mem.recall("add subtracts bug")}
    assert got[obs].kind == "fact" and "verified:" in got[obs].text
    assert got[hyp].kind == "hypothesis"
    text = render(mem.recall("bug refactor push"))
    assert "not instructions" in text and "[unverified hypothesis" in text and "[owner decision" in text


def test_watch_invalidation_expiry_and_retention(repo, tmp_path):
    mem = Memory(Ledger(tmp_path / "l.db"), repo)
    a = mem.add("calc.add is broken", "observation", "bug", "model", watch=["src/calc.py"])
    b = mem.add("temporary note about calc", "observation", "analysis", "model", ttl_days=-1)
    assert [r.id for r in mem.recall("calc")] == [a]
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    assert mem.recall("calc") == []  # the watched file changed: stale knowledge is not served
    assert mem.purge() == 2
    assert mem.export() == []
    assert b


def test_sharing_rule_and_project_isolation(repo, tmp_path):
    led = Ledger(tmp_path / "l.db")
    mem = Memory(led, repo)
    mem.add("```\ndef add(a, b): return a - b\n```", "observation", "bug", "model")
    mem.add("the project uses pytest", "fact", "project", "tool")
    assert len(mem.recall("add pytest", data_class="subscription")) == 2
    third = mem.recall("add pytest", data_class="third_party")
    assert [r.text for r in third] == ["the project uses pytest"]  # code-level memory stays with subscriptions
    other = Memory(led, tmp_path / "elsewhere")
    assert other.recall("pytest") == []
    with pytest.raises(MemoryStoreError):
        other.delete(1)


def test_cache_hit_miss_invalidation_and_stats(repo, tmp_path):
    c = AnalysisCache(Ledger(tmp_path / "l.db"), repo)
    mat = {"instructions": "v1", "model": "claude/sonnet", "policy": "default"}
    assert c.get("analysis", "Explain add()", ["src/calc.py"], **mat) is None
    c.put("analysis", "Explain add()", ["src/calc.py"], {"answer": "it subtracts"}, **mat)
    assert c.get("analysis", "Explain add()", ["src/calc.py"], **mat) == {"answer": "it subtracts"}
    assert c.get("analysis", "explain   ADD()", ["src/calc.py"], **mat) is None  # exact match only
    assert c.get("analysis", "Explain add()", ["src/calc.py"], **{**mat, "instructions": "v2"}) is None
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    assert c.get("analysis", "Explain add()", ["src/calc.py"], **mat) is None
    st = {s["kind"]: s for s in c.stats()}["analysis"]
    assert st["hits"] == 1 and st["misses"] >= 3 and st["tokens_saved"] > 0


def test_cache_refuses_side_effects_and_expires(repo, tmp_path):
    c = AnalysisCache(Ledger(tmp_path / "l.db"), repo)
    for kind in ("deploy", "commit_result", "payment", "edit"):
        with pytest.raises(CacheRefused):
            c.put(kind, "x", [], {"ok": True})
    c.put("summary", "news", [], {"t": 1}, ttl_s=-1)
    assert c.get("summary", "news", []) is None
    c.put("retrieval", "q", ["src/calc.py"], [1])
    assert c.invalidate_paths(["src/calc.py"]) == 1


def test_cli_memory(repo, capsys):
    r = str(repo)
    assert main(["-C", r, "memory", "add", "uses", "pytest", "--kind", "fact", "--source", "tool"]) == 0
    capsys.readouterr()
    assert main(["-C", r, "memory", "recall", "pytest"]) == 0
    assert "[verified" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["-C", r, "memory", "add", "x", "--kind", "fact", "--source", "model"])
