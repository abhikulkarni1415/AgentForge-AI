"""M5 Batch 1: capability IDs and registry, one routing policy for run/chat, per-message model and effort,
automatic experience capture."""

import json
from types import SimpleNamespace

import pytest
from conftest import make_config

from agentforge import capabilities as CAPS
from agentforge import router
from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.adapters.claude import ClaudeAdapter
from agentforge.cli import main
from agentforge.console import ConsoleError, chat
from agentforge.m4 import capture_experience
from agentforge.routing_policy import route
from agentforge.runner import Runner
from agentforge.spec import TaskSpec

FIX = {"src/calc.py": "def add(a, b):\n    return a + b\n"}
TEST = "python -c \"import sys; sys.path.insert(0, 'src'); import calc; assert calc.add(2, 3) == 5\""
APPROVE = FakeStep(text='Looks right.\n{"verdict": "approve"}')


def spec(**kw):
    base = dict(id="fix-add", objective="Make add() return the sum", scope=["src/**"], acceptance=[TEST])
    base.update(kw)
    return TaskSpec(**base)


# ------------------------------------------------------------------ capability registry


def test_capabilities_come_from_the_adapter_contract():
    caps = CAPS.provider_capabilities(ClaudeAdapter())
    assert caps["chat.stream"]["status"] == "supported"
    assert caps["reasoning.effort"]["values"] == ["low", "medium", "high", "xhigh", "max"]
    assert caps["model.discovery"]["status"] == "unsupported"
    assert caps["edit.workspace"]["status"] == "supported"
    assert set(caps) == set(CAPS.KNOWN)


def test_missing_respects_status_and_project_opt_in(repo):
    cfg, _ = make_config(repo)
    fake = FakeAdapter()
    assert CAPS.missing(fake, ["run.unattended"]) == []
    assert CAPS.missing(fake, ["session.resume", "no.such.capability"]) == ["session.resume", "no.such.capability"]
    cfg2, _ = make_config(repo, '\n[capabilities]\nallow_unverified = ["session.resume"]\n')
    assert CAPS.missing(fake, ["session.resume"], cfg2) == []
    assert CAPS.missing(fake, ["session.resume"], cfg) == ["session.resume"]


def test_route_never_picks_a_provider_without_a_required_capability(repo):
    cfg, _ = make_config(repo)
    ads = {"author": FakeAdapter(name="author"), "reviewer": FakeAdapter(name="reviewer")}
    d = route("fix the bug in calc.py", cfg, ads, role="coding", mode="manual", requires=("session.resume",))
    assert d.refused and "lacks session.resume" in d.refused
    ok = route("fix the bug in calc.py", cfg, ads, role="coding", mode="manual", requires=("run.unattended",))
    assert ok.provider == "author" and not ok.refused


def test_providers_registry_cli(repo, capsys):
    make_config(repo)
    assert main(["-C", str(repo), "providers", "registry", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    names = {r["name"] for r in rows}
    assert {"author", "reviewer", "claude", "codex"} <= names
    claude = next(r for r in rows if r["name"] == "claude")
    assert claude["capabilities"]["session.resume"]["status"] == "supported"
    assert main(["-C", str(repo), "providers", "registry", "claude"]) == 0
    assert "reasoning.effort" in capsys.readouterr().out


# ------------------------------------------------------------------ one routing policy


def test_run_uses_the_routing_policy_and_records_the_decision(repo):
    cfg, led = make_config(repo)
    ads = {"author": FakeAdapter(script=[FakeStep(writes=FIX)]), "reviewer": FakeAdapter(script=[APPROVE])}
    out = Runner(cfg, led, ads).run(spec())
    assert out.status == "awaiting_approval"
    row = led.db.execute("SELECT data FROM events WHERE task_id=? AND type='route.decision'", ("fix-add",)).fetchone()
    expl = json.loads(row[0])["explanation"]
    assert any("chose author" in line for line in expl)


def test_paid_provider_is_never_picked_without_allow_paid(repo):
    cfg, _ = make_config(repo)
    cfg.providers["author"].paid = True
    ads = {"author": FakeAdapter(), "reviewer": FakeAdapter()}
    with pytest.raises(router.NoProvider, match="paid"):
        router.pick("coding", spec(), ads, cfg, need_edit=True)
    # allow_paid lifts only the paid gate: the data-sharing rule still keeps source code away from a paid API
    with pytest.raises(router.NoProvider, match="may not be sent to a paid_api"):
        router.pick("coding", spec(allow_paid=True), ads, cfg, need_edit=True)


def test_explicit_provider_falls_back_like_before_when_it_is_not_usable(repo):
    cfg, _ = make_config(repo)
    ads = {"author": FakeAdapter(), "reviewer": FakeAdapter()}
    cfg.providers["reviewer"].enabled = False
    explain: list = []
    assert router.pick("coding", spec(provider="reviewer"), ads, cfg, need_edit=True, explain=explain) == "author"


def test_reviewer_prefers_another_provider(repo):
    cfg, _ = make_config(repo)
    cfg.routing["review"] = ["author", "reviewer"]
    ads = {"author": FakeAdapter(), "reviewer": FakeAdapter()}
    assert router.pick_reviewer(spec(), ads, cfg, author="author") == ("reviewer", True)


def test_legacy_router_switch(repo):
    cfg, _ = make_config(repo, '\n[routing_policy]\nrun_router = "legacy"\n')
    assert not router.unified(cfg)
    explain: list = []
    ads = {"author": FakeAdapter(), "reviewer": FakeAdapter()}
    assert router.pick("coding", spec(), ads, cfg, need_edit=True, explain=explain) == "author"
    assert explain == ["legacy router chose author"]


def test_unverified_unattended_provider_is_not_auto_picked(repo):
    cfg, _ = make_config(repo)
    ads = {"author": FakeAdapter(), "reviewer": FakeAdapter()}
    ads["author"].declared = lambda: {}  # nothing declared: unattended use unverified
    cfg.routing["coding"] = ["author"]
    with pytest.raises(router.NoProvider, match="unattended"):
        router.pick("coding", spec(), ads, cfg, need_edit=True)


# ------------------------------------------------------------------ per-message model and effort


def test_chat_model_and_effort_overrides(repo):
    cfg, led = make_config(repo)
    cfg.routing["plan"] = ["author"]
    claude = ClaudeAdapter()
    fake = FakeAdapter(script=[FakeStep(text="a"), FakeStep(text="b")])
    fake.declared = lambda: {**FakeAdapter.declared(fake), "reasoning": claude.declared()["reasoning"]}
    res = chat(cfg, led, {"author": fake}, "hi", provider="author", model="sonnet", effort="xhigh")
    assert res["ok"] and fake.calls[0].model == "sonnet" and fake.calls[0].effort == "xhigh"
    with pytest.raises(ConsoleError, match="no effort level 'turbo'"):
        chat(cfg, led, {"author": fake}, "hi", provider="author", effort="turbo")
    with pytest.raises(ConsoleError, match="invalid model id"):
        chat(cfg, led, {"author": fake}, "hi", provider="author", model="x; rm -rf /")


def test_chat_effort_refused_for_a_provider_without_levels(repo):
    cfg, led = make_config(repo)
    with pytest.raises(ConsoleError, match="no effort level"):
        chat(cfg, led, {"author": FakeAdapter()}, "hi", provider="author", effort="high")


# ------------------------------------------------------------------ automatic experience capture


def _store_rows(led):
    try:
        return led.db.execute("SELECT task_id FROM m4_experiences").fetchall()
    except Exception:  # noqa: BLE001 - table appears only when M4 storage was opened
        return []


def test_experience_is_captured_after_a_run_only_when_learning_is_on(repo):
    cfg, led = make_config(repo)
    ads = {"author": FakeAdapter(script=[FakeStep(writes=FIX)]), "reviewer": FakeAdapter(script=[APPROVE])}
    Runner(cfg, led, ads).run(spec())
    assert capture_experience(cfg, led, "fix-add") is None and not _store_rows(led)
    cfg_on, led_on = make_config(repo, "\n[m4]\nenabled = true\n")
    exp_id = capture_experience(cfg_on, led_on, "fix-add")
    assert exp_id and exp_id.startswith("exp-")
    assert capture_experience(cfg_on, led_on, "fix-add") == exp_id  # same task, one row
    cfg_off, led_off = make_config(repo, "\n[m4]\nenabled = true\nauto_capture = false\n")
    assert capture_experience(cfg_off, led_off, "fix-add") is None
    assert capture_experience(cfg_on, led_on, "no-such-task") is None


def test_capture_never_raises():
    broken = SimpleNamespace(table=lambda name: (_ for _ in ()).throw(RuntimeError("boom")))
    assert capture_experience(broken, None, "x") is None
