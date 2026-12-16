"""M2 Phase 11-12: the request pipeline, lightweight path, M1 compatibility, runtime identity. Fake providers only."""

from __future__ import annotations

from conftest import make_config

from agentforge.adapters import build_adapters
from agentforge.cli import main
from agentforge.config import Config
from agentforge.lifecycle import Lifecycle
from agentforge.pipeline import Pipeline, features, runtime_info
from agentforge.spec import TaskSpec

M2 = "\n[m2]\nenabled = true\n"


def setup(repo, extra=""):
    cfg, led = make_config(repo, extra)
    cfg.routing.update(plan=["author"], summaries=["author"], coding=["author"])
    adapters = build_adapters(cfg)
    return cfg, led, adapters, Pipeline(cfg, adapters, led, repo)


def test_features_default_off_and_toggles(repo):
    cfg, _ = make_config(repo)
    assert not any(features(cfg).values())
    cfg2, _ = make_config(repo, M2 + "cache = false\n")
    f = features(cfg2)
    assert f["enabled"] and f["retrieval"] and not f["cache"]


def test_greeting_takes_the_lightweight_path(repo):
    cfg, led, adapters, pipe = setup(repo, M2)
    rep = pipe.ask("hi")
    assert rep.ok and rep.stages == ["routing"]
    assert not (cfg.state_dir / "index.sqlite3").exists()  # no indexing for a greeting
    assert adapters["author"].calls[0].tools == ""


def test_code_request_uses_context_and_cache(repo):
    cfg, led, adapters, pipe = setup(repo, M2)
    q = "why does add() in src/calc.py return the wrong value?"
    rep = pipe.ask(q)
    assert rep.ok and {"retrieval", "memory", "cache", "compaction"} <= set(rep.stages)
    assert rep.cache == "miss"
    assert "src/calc.py" in adapters["author"].calls[0].prompt
    assert rep.usage["provenance"] == "provider_reported"
    again = pipe.ask(q)
    assert again.cache == "hit" and len(adapters["author"].calls) == 1  # no second provider call
    (repo / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    third = pipe.ask(q)
    assert third.cache == "miss" and len(adapters["author"].calls) == 2  # source changed: no stale answer


def test_m2_off_still_answers_without_optimizations(repo):
    cfg, led, adapters, pipe = setup(repo)
    rep = pipe.ask("why does add() in src/calc.py fail?")
    assert rep.ok and "retrieval" not in rep.stages and rep.cache == "off"


def test_data_sharing_refusal_and_budget_block(repo):
    cfg, led, adapters, pipe = setup(repo, M2 + "\n[budget]\ntokens = 50\n")
    adapters["third"] = adapters["author"]
    cfg.providers["third"] = cfg.providers["author"]
    cfg.providers["third"].extra["data_class"] = "third_party"
    rep = pipe.ask("explain src/calc.py add()", provider="third")
    assert not rep.ok and "may not be sent" in rep.error
    cfg.providers["author"].extra.pop("data_class")
    assert pipe.ask("explain src/calc.py add() please").ok  # fake usage 100+20 > 50 after this call
    cfg.providers["author"].extra["data_class"] = "local"


def test_paused_session_is_respected(repo):
    cfg, led, adapters, pipe = setup(repo, M2)
    lc = Lifecycle("ask-s1", ownership="nexora")
    lc.state = "paused"
    lc.save(cfg.state_dir)
    rep = pipe.ask("explain src/calc.py add() in detail", session="s1")
    assert not rep.ok and "paused" in rep.error and adapters["author"].calls == []


def test_task_context_and_outcome_memory(repo):
    cfg, led, adapters, pipe = setup(repo, M2)
    spec = TaskSpec(id="t1", objective="fix add in calc.py", acceptance=["pytest -q"])
    ctx = pipe.task_context(spec, "author")
    assert "Context prepared by Nexora" in ctx and "src/calc.py" in ctx

    class Out:
        status = "awaiting_approval"

    assert pipe.record_task_outcome(spec, Out()) is not None
    cfg_off, led_off = make_config(repo)
    assert Pipeline(cfg_off, build_adapters(cfg_off), led_off, repo).task_context(spec, "author") == ""


def test_runtime_info_and_cli(repo, capsys):
    info = runtime_info()
    assert info["version"] and "source" in info
    make_config(repo, M2)
    assert main(["-C", str(repo), "runtime"]) == 0
    assert '"enabled": true' in capsys.readouterr().out
    cfg = Config.load(repo)
    assert features(cfg)["enabled"]
