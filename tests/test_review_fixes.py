"""Regression tests for the independent (Codex) review of M2: one test per finding, numbered as in the review."""

from __future__ import annotations

import dataclasses
import os

import pytest
from conftest import make_config

from agentforge.adapters import FakeStep, build_adapters
from agentforge.adapters.fake import FakeAdapter
from agentforge.benchmark import Scenario, run_benchmark
from agentforge.context import Item
from agentforge.evaluation import EvalTask, live_eval
from agentforge.index import Index, retrieve
from agentforge.lifecycle import load_checkpoint
from agentforge.memory import Memory, MemoryStoreError
from agentforge.pipeline import UNTRUSTED_NOTE, Pipeline
from agentforge.registry import Registry
from agentforge.routing_policy import route
from agentforge.sensitivity import redact
from agentforge.usage import Usage

M2 = "\n[m2]\nenabled = true\n"
CODE_Q = "why does add() in src/calc.py return the wrong value?"


def setup(repo, extra=M2):
    cfg, led = make_config(repo, extra)
    cfg.routing.update(plan=["author"], summaries=["author"], coding=["author"])
    adapters = build_adapters(cfg)
    return cfg, led, adapters, Pipeline(cfg, adapters, led, repo)


def add_provider(cfg, adapters, name, data_class, script=None):
    base = cfg.providers["author"]
    cfg.providers[name] = dataclasses.replace(base, extra={**base.extra, "data_class": data_class})
    adapters[name] = FakeAdapter(script=script, name=name)
    return adapters[name]


def test_01_cross_provider_escalation_is_reauthorized(repo):
    cfg, led, adapters, pipe = setup(repo, M2 + '\n[routing_policy]\ncross_provider = ["third"]\n')
    adapters["author"].script = [FakeStep(ok=False, text="no")]
    third = add_provider(cfg, adapters, "third", "third_party")
    rep = pipe.ask(CODE_Q, mode="deep")
    assert not rep.ok and third.calls == []  # repository context never reaches a third-party provider
    assert any("no approved provider is eligible" in line for line in rep.route)


def test_02_items_are_authorized_for_the_actual_destination(repo):
    cfg, led, adapters, pipe = setup(repo)
    items = [Item("snippet", "src/calc.py:1-2\ndef add(a, b):\n    return a - b", ref="src/calc.py:1-2")]
    kept, withheld = pipe._authorized(items, "third_party")
    assert kept == [] and "may not be sent" in withheld[0]
    assert pipe._authorized(items, "subscription")[0] == items
    add_provider(cfg, adapters, "third", "third_party")
    assert pipe.task_context(type("S", (), {"objective": "fix add in calc.py", "provider": None})(), "third") == ""


def test_03_paid_api_data_class_needs_allow_paid(repo):
    cfg, led, adapters, pipe = setup(repo)
    add_provider(cfg, adapters, "metered", "paid_api")
    d = route("hello there", cfg, adapters, provider="metered")
    assert d.refused and "paid" in d.refused
    assert not route("hello there", cfg, adapters, provider="metered", allow_paid=True).refused


def test_04_routing_uses_live_data_class_not_registry_cache(repo):
    cfg, led, adapters, pipe = setup(repo)
    reg = Registry.load(cfg.state_dir)
    reg.sync(cfg, adapters)
    cfg.providers["author"].extra["data_class"] = "third_party"  # changed after the registry was written
    d = route("explain this", cfg, adapters, reg, provider="author", from_repository=True)
    assert d.refused and "third_party" in d.refused


def test_05_routing_off_still_marks_repository_context(repo):
    cfg, led, adapters, pipe = setup(repo, M2 + "routing = false\n")
    cfg.providers["author"].extra["data_class"] = "third_party"
    rep = pipe.ask(CODE_Q)
    assert not rep.ok and "may not be sent" in rep.error and adapters["author"].calls == []


def test_06_benchmark_checks_enabled_and_data_sharing(repo):
    cfg, led, adapters, pipe = setup(repo)
    add_provider(cfg, adapters, "third", "third_party")
    cfg.providers["reviewer"].enabled = False
    sc = [Scenario("code", "```python\ndef f(): pass\n```\nexplain this", ["f"])]
    out = run_benchmark(led, cfg, adapters, sc, ["reviewer", "third"], runs=1, max_calls=5, named=True, on_line=None)
    assert out["calls"] == 0 and adapters["third"].calls == []
    assert any("switched off" in s for s in out["skipped"]) and any("may not be sent" in s for s in out["skipped"])


def test_07_index_skips_symlinks(repo, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("def leaked_helper():\n    return 'outside the worktree'\n")
    try:
        os.symlink(outside, repo / "src" / "link.py")
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available")
    cfg, led, adapters, pipe = setup(repo)
    idx = Index.for_config(cfg)
    idx.update(repo)
    row = idx.db.execute("SELECT status FROM files WHERE path='src/link.py'").fetchone()
    assert row is None or row["status"] == "skipped:symlink"
    assert all("outside the worktree" not in h.text for h in retrieve(idx, repo, "leaked_helper"))
    idx.close()


def test_08_snippet_refuses_changed_or_secret_files(repo):
    cfg, led, adapters, pipe = setup(repo)
    idx = Index.for_config(cfg)
    idx.update(repo)
    hits = retrieve(idx, repo, "add calc.py")
    assert hits and hits[0].text
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return 'AKIA" + "ABCDEFGHIJKLMNOP'\n")
    assert idx.snippet(hits[0]).text == ""  # changed since indexing (and now holds a secret)
    idx.close()


def test_09_ask_refuses_adapters_without_read_only_and_frames_context(repo):
    cfg, led, adapters, pipe = setup(repo)
    rep = pipe.ask(CODE_Q)
    assert rep.ok and UNTRUSTED_NOTE in adapters["author"].calls[0].prompt
    adapters["author"].enforces_read_only = False
    rep = pipe.ask(CODE_Q + " again")
    assert not rep.ok and "read-only" in rep.error and len(adapters["author"].calls) == 1


def test_10_memory_promote_rescans_and_labels_only_raise(repo):
    cfg, led = make_config(repo)
    mem = Memory(led, repo)
    mid = mem.add("add() returns a - b in src/calc.py", "observation", "analysis", "model", sensitivity="public")
    row = led.db.execute("SELECT sensitivity FROM memory WHERE id=?", (mid,)).fetchone()
    assert row["sensitivity"] in ("public", "code")
    m2 = mem.add("```python\nx = 1\n```", "observation", "analysis", "model", sensitivity="public")
    assert led.db.execute("SELECT sensitivity FROM memory WHERE id=?", (m2,)).fetchone()["sensitivity"] == "code"
    with pytest.raises(MemoryStoreError):
        mem.promote(mid, "test", "token ghp_" + "a" * 40)
    mem.promote(mid, "test", "pytest tests/test_calc.py passed")


def test_11_ask_keeps_raw_output_out_of_the_ledger_and_redacts_errors(repo):
    cfg, led, adapters, pipe = setup(repo)
    key = "sk-ant-" + "x" * 30
    adapters["author"].script = [FakeStep(ok=False, text=f"failed with {key}")]
    rep = pipe.ask("hi")
    assert key not in (rep.error or "")
    assert key not in str([dict(r) for r in led.db.execute("SELECT detail FROM steps").fetchall()])
    assert all(r["raw"] is None for r in led.db.execute("SELECT raw FROM usage").fetchall())
    assert redact(f"x {key} y") == "x [redacted anthropic-key] y"


def test_12_eval_counts_real_calls_and_respects_the_cap(repo):
    cfg, led, adapters, pipe = setup(repo)
    adapters["author"].script = [FakeStep(ok=False, text="no")]
    tasks = [EvalTask(id=f"t{i}", prompt=CODE_Q + f" case {i}", expect_text=["x"]) for i in range(3)]
    out = live_eval(lambda o: pipe, tasks, "G", max_calls=1, on_line=lambda *_: None)
    assert out["calls"] == 1 and len(adapters["author"].calls) == 1


def test_13_cache_keys_on_composed_prompt_and_answering_provider(repo):
    cfg, led, adapters, pipe = setup(repo)
    assert pipe.ask(CODE_Q).cache == "miss"
    assert pipe.ask(CODE_Q.upper()).cache == "miss"  # exact text only
    hit = pipe.ask(CODE_Q)
    assert hit.cache == "hit" and hit.provider == "author" and len(adapters["author"].calls) == 2


def test_14_partial_usage_is_not_labelled_reported(repo):
    cfg, led, adapters, pipe = setup(repo)
    adapters["author"].script = [FakeStep(usage=Usage(100, 20, None, None, 0, None))]
    rep = pipe.ask(CODE_Q, session="p14")
    assert rep.lifecycle["metric_provenance"] == "estimated"
    assert rep.lifecycle["window_provenance"] in ("default", "configured", "registry")


def test_15_pressure_saves_a_checkpoint_and_caps_later_prompts(repo):
    cfg, led, adapters, pipe = setup(repo, M2 + "\n[context]\ndefault_limit_api = 120\n")
    rep = pipe.ask(CODE_Q, session="p15")
    assert rep.lifecycle["action"] == "checkpoint_and_compact"
    assert rep.lifecycle["performed"].startswith("checkpoint v1")
    cp, meta = load_checkpoint(led, "ask-p15")
    assert cp["objective"] == CODE_Q and meta["version"] == 1
    assert rep.lifecycle["context_cap"] and rep.lifecycle["state"] == "normal"


def test_m2_runner_end_to_end_with_authorized_context(repo):
    """`run` with M2 on: the author gets context authorized for itself, gates pass, and the merge stays human."""
    from test_runner import APPROVE, FIX, spec

    from agentforge.runner import Runner

    cfg, led, adapters, pipe = setup(repo)
    author = FakeAdapter(script=[FakeStep(writes=FIX)])
    out = Runner(cfg, led, {"author": author, "reviewer": FakeAdapter(script=[APPROVE])}, pipe.task_context).run(spec())
    assert out.status == "awaiting_approval"
    assert "Context prepared by Nexora" in author.calls[0].prompt and "src/calc.py" in author.calls[0].prompt
    assert pipe.record_task_outcome(spec(), out) is not None
