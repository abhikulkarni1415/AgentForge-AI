"""M2 Phase 3: deterministic routing, data-sharing enforcement and bounded escalation. No live calls."""

from __future__ import annotations

import pytest

from agentforge.adapters import build_adapters
from agentforge.cli import main
from agentforge.config import DEFAULT_TOML, Config
from agentforge.registry import Registry
from agentforge.routing_policy import escalate, route, signals
from agentforge.sensitivity import allowed, classify


@pytest.fixture
def env(tmp_path, monkeypatch):
    def make(extra=""):
        toml = DEFAULT_TOML.replace("[providers.freellmapi]\nenabled = false", "[providers.freellmapi]\nenabled = true")
        cfg = Config.parse(tmp_path, toml + extra)
        adapters = build_adapters(cfg)
        for ad in adapters.values():
            monkeypatch.setattr(ad, "available", lambda: True)
        return cfg, adapters, Registry(tmp_path / "models.json")

    return make


def test_sensitivity_levels():
    assert classify("what is a closure?").level == "public"
    assert classify("explain this", from_repository=True).level == "code"
    assert classify("diff --git a/x b/x\n@@ -1 +1 @@").level == "code"
    assert classify("key AKIAABCDEFGHIJKLMNOP").level == "secret"
    pol = {"allow_third_party_code": False}
    assert allowed("public", "third_party", pol)[0]
    assert not allowed("code", "third_party", pol)[0]
    assert allowed("code", "third_party", {"allow_third_party_code": True})[0]
    assert not allowed("secret", "third_party", {"allow_third_party_code": True})[0]
    assert allowed("secret", "subscription", pol)[0]
    assert not allowed("code", "paid_api", pol)[0]


def test_signals_and_auto_mode(env):
    cfg, adapters, reg = env()
    assert signals("hi there").complexity == "trivial"
    d = route("hi there", cfg, adapters, reg)
    assert d.mode == "fast" and d.provider == "claude" and d.effort == "low"
    d = route("refactor the auth module across several services for security", cfg, adapters, reg)
    assert d.mode == "deep" and d.effort == "high"


def test_unverified_unattended_provider_is_never_auto_selected(env):
    cfg, adapters, reg = env()
    d = route("summarize", cfg, adapters, reg, role="summaries", from_repository=True)
    assert d.refused and any("agy: unattended use is not verified" in e for e in d.explanation)
    assert route("summarize", cfg, adapters, reg, provider="agy").provider == "agy"  # explicit choice is allowed


def test_data_sharing_blocks_third_party_before_preference(env):
    cfg, adapters, reg = env('\n[routing_policy]\nallow_unattended = ["agy"]\n')
    d = route("summarize", cfg, adapters, reg, role="summaries", from_repository=True)
    assert d.provider == "agy"  # freellmapi skipped: code may not go to a third-party proxy
    assert any("freellmapi" in e and "may not" in e for e in d.explanation)
    d = route("summarize", cfg, adapters, reg, role="summaries")
    assert d.provider == "freellmapi"
    cfg2, adapters2, reg2 = env(
        '\n[data_sharing]\nallow_third_party_code = true\n[routing_policy]\nallow_unattended = ["agy"]\n'
    )
    assert route("summarize", cfg2, adapters2, reg2, role="summaries", from_repository=True).provider == "freellmapi"


def test_explicit_choice_refused_not_substituted(env):
    cfg, adapters, reg = env()
    d = route("fix it", cfg, adapters, reg, provider="freellmapi", from_repository=True)
    assert d.refused and d.provider is None
    d = route("fix it", cfg, adapters, reg, provider="codex")
    assert d.provider == "codex" and not d.refused


def test_paid_never_without_allow_paid(env):
    cfg, adapters, reg = env()
    cfg.providers["claude"].paid = True
    d = route("fix the bug in app.py", cfg, adapters, reg)
    assert d.refused and "no eligible provider" in d.refused
    assert any("paid" in e for e in d.explanation)


def test_registry_model_must_be_enabled(env):
    cfg, adapters, reg = env()
    reg.add_manual(cfg, adapters, "codex", "m-x", None, ["low", "high"])
    d = route("fix", cfg, adapters, reg, provider="codex", model="m-x")
    assert d.refused and "candidate" in d.refused
    reg.set_state("codex", "m-x", "enable")
    d = route("fix", cfg, adapters, reg, provider="codex", model="m-x", mode="balanced")
    assert d.model == "m-x" and d.effort is None  # "medium" is not listed by the model: provider default
    assert any("not listed" in e for e in d.explanation)


def test_task_mode_selects_only_enabled_profile_models(env):
    cfg, adapters, reg = env('\n[routing_models.codex]\nfast = "short"\ndeep = "long"\n')
    for name, levels in (("short", ["low"]), ("long", ["high"])):
        reg.add_manual(cfg, adapters, "codex", name, None, levels)
    reg.set_state("codex", "short", "enable")
    fast = route("hi", cfg, adapters, reg, provider="codex")
    assert (fast.model, fast.effort) == ("short", "low")
    assert any("model profile requested" in e for e in fast.explanation)
    deep = route("refactor across several services", cfg, adapters, reg, provider="codex")
    assert deep.mode == "deep" and deep.model != "long"
    reg.set_state("codex", "long", "enable")
    deep = route("refactor across several services", cfg, adapters, reg, provider="codex")
    assert (deep.model, deep.effort) == ("long", "high")


def test_history_reorders_only_with_enough_runs(env):
    cfg, adapters, reg = env()
    cfg.routing["coding"] = ["claude", "codex"]
    few = {("claude", "code:normal"): {"runs": 2, "success": 0}, ("codex", "code:normal"): {"runs": 9, "success": 9}}
    assert route("fix the bug in app.py", cfg, adapters, reg, history=few).provider == "claude"
    many = {("claude", "code:normal"): {"runs": 6, "success": 3}, ("codex", "code:normal"): {"runs": 9, "success": 9}}
    assert route("fix the bug in app.py", cfg, adapters, reg, history=many).provider == "codex"


def test_escalation_is_bounded_and_cross_provider_needs_approval(env):
    cfg, adapters, reg = env()
    d = route("fix the bug in app.py", cfg, adapters, reg)
    assert d.mode == "balanced"
    d2 = escalate(d, "tests_failed", "fix the bug in app.py", cfg, adapters, reg)
    assert d2.provider == "claude" and d2.mode == "deep" and d2.escalations == 1
    d3 = escalate(d2, "tests_failed", "fix the bug in app.py", cfg, adapters, reg)
    assert d3.refused and "approval" in d3.refused
    cfg2, adapters2, reg2 = env('\n[routing_policy]\ncross_provider = ["codex"]\nmax_escalations = 2\n')
    d = route("fix the bug in app.py", cfg2, adapters2, reg2, mode="deep")
    e = escalate(d, "acceptance_failed", "fix the bug in app.py", cfg2, adapters2, reg2)
    assert e.provider == "codex" and e.escalations == 1
    e2 = escalate(e, "acceptance_failed", "x", cfg2, adapters2, reg2)
    e3 = escalate(e2, "acceptance_failed", "x", cfg2, adapters2, reg2) if not e2.refused else e2
    assert e3.refused
    with pytest.raises(ValueError):
        escalate(d, "because", "x", cfg2, adapters2, reg2)


def test_cli_route(tmp_path, capsys):
    rc = main(["-C", str(tmp_path), "route", "hello", "--provider", "claude", "--mode", "deep"])
    out = capsys.readouterr().out
    assert "claude" in out
    assert rc in (0, 1)  # 1 when the claude CLI is not installed here
