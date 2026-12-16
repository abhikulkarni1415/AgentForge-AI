"""M2 Phase 4: ledger v4 facts, benchmark profiles and harness, budgets, Claude context facts. No live calls."""

from __future__ import annotations

import json

import pytest

from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.adapters.claude import ClaudeAdapter
from agentforge.benchmark import Scenario, load_scenarios, profiles, routing_history, run_benchmark
from agentforge.budget import BudgetTracker
from agentforge.config import DEFAULT_TOML, Config, ProviderConfig
from agentforge.ledger import Ledger
from agentforge.usage import Usage


def cfg_with_fake(tmp_path, extra=""):
    toml = DEFAULT_TOML + '\n[providers.fake]\nenabled = true\nrole = "coding"\n' + extra
    return Config.parse(tmp_path, toml)


def test_ledger_v4_facts_and_unknowns(tmp_path):
    led = Ledger(tmp_path / "l.db")
    from agentforge.spec import TaskSpec

    led.create_task(TaskSpec(id="t1", objective="x", kind="research"))
    led.record_usage("t1", None, "claude", Usage(10, 5), facts={"effort": "low", "context_window": 1000000})
    r = led.db.execute("SELECT * FROM usage").fetchone()
    assert r["effort"] == "low" and r["context_window"] == 1000000 and r["compactions"] is None
    with pytest.raises(ValueError):
        led.set_usage_facts(r["id"], bogus=1)


def test_claude_context_facts_and_compaction_events():
    ad = ClaudeAdapter(ProviderConfig(name="claude"))
    lines = [
        json.dumps(
            {
                "type": "system",
                "subtype": "compact_boundary",
                "compact_metadata": {"trigger": "auto", "pre_tokens": 150000},
            }
        ),
        json.dumps(
            {
                "type": "system",
                "subtype": "compact_boundary",
                "compact_metadata": {"trigger": "auto", "pre_tokens": 160000},
            }
        ),
        json.dumps(
            {
                "type": "result",
                "result": "ok",
                "num_turns": 4,
                "usage": {"input_tokens": 1, "output_tokens": 2},
                "modelUsage": {"claude-x": {"costUSD": 0.1, "outputTokens": 2, "contextWindow": 200000}},
            }
        ),
    ]
    res = ad.parse("\n".join(lines), "", 0)
    assert res.context_window == 200000 and res.num_turns == 4
    assert res.compactions == 2 and res.compact_pre_tokens == 160000
    plain = ad.parse(lines[-1], "", 0)
    assert plain.compactions is None  # absence is unknown, not zero


def test_benchmark_harness_cap_validation_and_profiles(tmp_path):
    cfg = cfg_with_fake(tmp_path)
    led = Ledger(tmp_path / "l.db")
    fake = FakeAdapter(ProviderConfig(name="fake"), [FakeStep(text="the answer is 391")])
    fake.available = lambda: True
    scen = [Scenario("arith", "17*23?", ["391"], "chat:text"), Scenario("hello", "hi", ["ready"], "chat:text")]
    out = run_benchmark(
        led, cfg, {"fake": fake}, scen, ["nope", "fake"], runs=3, max_calls=4, named=True, on_line=lambda s: None
    )
    assert out["calls"] == 4
    assert any("call cap" in s for s in out["skipped"]) and any("nope" in s for s in out["skipped"])
    passed = [r["passed"] for r in out["results"]]
    assert passed == [True, True, True, False]
    assert all(c.read_only and c.tools == "" for c in fake.calls)
    prof = profiles(led, cfg)
    assert len(prof) == 1 and prof[0]["runs"] == 4 and prof[0]["adapter_kind"] == "api"
    assert prof[0]["success_rate"] == 0.75 and prof[0]["median_input_tokens"] == 100
    assert prof[0]["reported_cost_usd"] is None  # fake reports no cost
    hist = routing_history(led, cfg)
    assert hist[("fake", "chat:text")] == {"runs": 4, "success": 3}


def test_benchmark_never_runs_paid_or_unverified(tmp_path):
    cfg = cfg_with_fake(tmp_path)
    cfg.providers["fake"].paid = True
    led = Ledger(tmp_path / "l.db")
    fake = FakeAdapter(ProviderConfig(name="fake"))
    out = run_benchmark(led, cfg, {"fake": fake}, [Scenario("a", "b")], ["fake"], 1, 5, on_line=lambda s: None)
    assert out["calls"] == 0 and "paid" in out["skipped"][0]


def test_load_scenarios(tmp_path):
    p = tmp_path / "s.toml"
    p.write_text('[[scenario]]\nid = "a"\nprompt = "p"\nexpect = ["x"]\n')
    assert load_scenarios(p)[0].expect == ["x"]
    p.write_text("")
    with pytest.raises(ValueError):
        load_scenarios(p)


def test_budget_hard_advisory_and_unknown(tmp_path):
    cfg = Config.parse(tmp_path, DEFAULT_TOML + '\n[budget]\ntokens = 100\nretries = 1\nadvisory = ["retries"]\n')
    b = BudgetTracker.from_config(cfg)
    assert b.check_before_call()[0]
    b.charge(Usage(60, 50), tool_calls=1)
    ok, notes = b.check_before_call()
    assert not ok and "tokens" in notes[0]
    b2 = BudgetTracker.from_config(cfg)
    b2.charge(Usage(None, None), retry=True)
    ok, notes = b2.check_before_call()
    assert ok  # retries is advisory; unknown tokens do not block by default
    assert any("lower bound" in n for n in notes) and any("advisory" in n for n in notes)
    b3 = BudgetTracker.from_config(cfg, {"block_on_unknown": True})
    b3.charge(Usage(None, 1))
    assert not b3.check_before_call()[0]
    st = b3.status()
    assert st["quota"]["known"] is False and st["tokens"]["known"] is False and st["tokens"]["kind"] == "hard"
