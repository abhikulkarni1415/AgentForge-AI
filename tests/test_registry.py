"""M2 Phase 2: model registry. No live calls: discovery is replaced in every test."""

from __future__ import annotations

import json

import pytest

from agentforge.adapters import build_adapters, contract
from agentforge.adapters.contract import ModelInfo
from agentforge.cli import main
from agentforge.config import DEFAULT_TOML, Config
from agentforge.registry import Registry, RegistryError, data_class_for


@pytest.fixture(autouse=True)
def no_live_calls(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("live call attempted in a unit test")

    monkeypatch.setattr(contract, "run_command", refuse)
    monkeypatch.setattr(contract, "http_get_json", refuse)


def setup(tmp_path, extra=""):
    cfg = Config.parse(tmp_path, DEFAULT_TOML + extra)
    return cfg, build_adapters(cfg), Registry(tmp_path / ".agentforge" / "models.json")


def fake_discovery(monkeypatch, adapters, name, models):
    monkeypatch.setattr(adapters[name], "discover_models", lambda: list(models))


def test_data_classes(tmp_path):
    cfg, adapters, _ = setup(tmp_path)
    assert data_class_for("claude", cfg.providers["claude"]) == "subscription"
    assert data_class_for("freellmapi", cfg.providers["freellmapi"]) == "third_party"
    cfg.providers["freellmapi"].extra["data_class"] = "local"
    assert data_class_for("freellmapi", cfg.providers["freellmapi"]) == "local"
    cfg.providers["freellmapi"].extra["data_class"] = "bogus"
    with pytest.raises(RegistryError):
        data_class_for("freellmapi", cfg.providers["freellmapi"])
    cfg.providers["codex"].paid = True
    assert data_class_for("codex", cfg.providers["codex"]) == "paid_api"


def test_configured_models_are_active_and_aliases_skipped(tmp_path):
    cfg, adapters, reg = setup(tmp_path)
    cfg.providers["claude"].extra["model"] = "sonnet"
    reg.sync(cfg, adapters)
    rec = reg.get("claude", "sonnet")
    assert rec.usable() and rec.source == "configured"
    assert rec.reasoning_levels  # from the M1 contract (--effort levels)
    assert reg.get("freellmapi", "auto") is None  # "auto" is an alias, not a model


def test_discovered_models_stay_disabled_and_unknowns_stay_none(tmp_path, monkeypatch):
    cfg, adapters, reg = setup(tmp_path)
    fake_discovery(monkeypatch, adapters, "codex", [ModelInfo("m-1", "M One", "discovered", ("low", "high"))])
    warnings = reg.sync(cfg, adapters, discover=True, now=100.0)
    rec = reg.get("codex", "m-1")
    assert rec.lifecycle == "candidate" and not rec.enabled and not rec.usable()
    assert rec.reasoning_levels == ["low", "high"] and rec.verified_at == 100.0
    assert rec.context_limit is None and rec.family is None and rec.auth_mode is None
    assert any("agy" in w and "skipped" in w for w in warnings)  # unattended use not verified
    assert any("claude" in w and "not supported" in w for w in warnings)


def test_agy_discovery_only_when_named(tmp_path, monkeypatch):
    cfg, adapters, reg = setup(tmp_path)
    fake_discovery(monkeypatch, adapters, "agy", [ModelInfo("g-x", "G X")])
    reg.sync(cfg, adapters, discover=True)
    assert reg.get("agy", "g-x") is None
    reg.sync(cfg, adapters, discover=True, only=["agy"])
    assert reg.get("agy", "g-x").lifecycle == "candidate"


def test_missing_and_return(tmp_path, monkeypatch):
    cfg, adapters, reg = setup(tmp_path)
    fake_discovery(monkeypatch, adapters, "codex", [ModelInfo("a"), ModelInfo("b")])
    reg.sync(cfg, adapters, discover=True)
    reg.set_state("codex", "a", "enable")
    fake_discovery(monkeypatch, adapters, "codex", [ModelInfo("b")])
    warnings = reg.sync(cfg, adapters, discover=True)
    assert reg.get("codex", "a").lifecycle == "missing" and not reg.get("codex", "a").usable()
    assert any("codex/a" in w for w in warnings)
    with pytest.raises(RegistryError):
        reg.set_state("codex", "a", "enable")
    fake_discovery(monkeypatch, adapters, "codex", [ModelInfo("a"), ModelInfo("b")])
    reg.sync(cfg, adapters, discover=True)
    assert reg.get("codex", "a").usable()


def test_failed_discovery_does_not_mark_missing(tmp_path, monkeypatch):
    cfg, adapters, reg = setup(tmp_path)
    fake_discovery(monkeypatch, adapters, "codex", [ModelInfo("a")])
    reg.sync(cfg, adapters, discover=True)

    def boom():
        raise RuntimeError("offline")

    monkeypatch.setattr(adapters["codex"], "discover_models", boom)
    warnings = reg.sync(cfg, adapters, discover=True)
    assert reg.get("codex", "a").lifecycle == "candidate"
    assert any("failed" in w for w in warnings)


def test_manual_entry_and_deprecate(tmp_path):
    cfg, adapters, reg = setup(tmp_path)
    rec = reg.add_manual(cfg, adapters, "agy", "neon-high", "Gemini 4 Neon High", ["high"])
    assert rec.source == "manual" and not rec.enabled and rec.data_class == "subscription"
    with pytest.raises(RegistryError):
        reg.add_manual(cfg, adapters, "agy", "bad id", None, None)
    with pytest.raises(RegistryError):
        reg.add_manual(cfg, adapters, "nope", "x", None, None)
    reg.set_state("agy", "neon-high", "enable")
    assert reg.get("agy", "neon-high").usable()
    reg.set_state("agy", "neon-high", "deprecate")
    assert not reg.get("agy", "neon-high").usable()


def test_save_load_roundtrip_and_version(tmp_path):
    cfg, adapters, reg = setup(tmp_path)
    reg.add_manual(cfg, adapters, "codex", "x", None, None)
    reg.save()
    again = Registry.load(tmp_path / ".agentforge")
    assert again.get("codex", "x").source == "manual"
    (tmp_path / ".agentforge" / "models.json").write_text(json.dumps({"version": 99}))
    with pytest.raises(RegistryError):
        Registry.load(tmp_path / ".agentforge")


def test_cli_models(tmp_path, capsys):
    root = str(tmp_path)
    assert main(["-C", root, "models", "add", "codex", "m-2", "--reasoning", "low,high"]) == 0
    assert main(["-C", root, "models", "enable", "codex", "m-2"]) == 0
    capsys.readouterr()
    assert main(["-C", root, "models", "list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    rec = next(r for r in data if r["model_id"] == "m-2")
    assert rec["enabled"] and rec["reasoning_levels"] == ["low", "high"]
    with pytest.raises(SystemExit):
        main(["-C", root, "models", "enable", "codex"])
