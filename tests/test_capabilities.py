"""P5: provider capability contracts, model discovery and model substitution. No live calls."""

from __future__ import annotations

import json

import pytest

from agentforge.adapters import contract
from agentforge.adapters.agy import AntigravityAdapter
from agentforge.adapters.claude import ClaudeAdapter, _main_model
from agentforge.adapters.codex import CodexAdapter
from agentforge.adapters.openai_compat import OpenAICompatAdapter
from agentforge.cli import main
from agentforge.config import ProviderConfig
from agentforge.ledger import Ledger

ADAPTERS = [
    (ClaudeAdapter, "claude"),
    (CodexAdapter, "codex"),
    (AntigravityAdapter, "agy"),
    (OpenAICompatAdapter, "freellmapi"),
]


@pytest.fixture(autouse=True)
def no_live_calls(monkeypatch):
    """Every probe fails loudly unless a test replaces it: nothing here may start a CLI or open a socket."""

    def refuse(*a, **k):
        raise AssertionError("live call attempted in a unit test")

    monkeypatch.setattr(contract, "run_command", refuse)
    monkeypatch.setattr(contract, "http_get_json", refuse)
    monkeypatch.setattr(contract, "probe_version", lambda binary: f"{binary} 1.0" if binary else None)


def make(cls, name, **extra):
    return cls(ProviderConfig(name=name, extra=extra))


# --- parsers ---


def test_parse_codex_models():
    text = json.dumps(
        {
            "models": [
                {"slug": "gpt-5.5", "display_name": "GPT 5.5", "supported_reasoning_levels": [{"effort": "low"}]},
                {"display_name": "no slug"},
                {"slug": "gpt-mini"},
            ]
        }
    )
    models = contract.parse_codex_models(text)
    assert [m.id for m in models] == ["gpt-5.5", "gpt-mini"]
    assert models[0].display_name == "GPT 5.5"
    assert tuple(models[0].reasoning) == ("low",)
    assert contract.parse_codex_models("not json") == []
    assert contract.parse_codex_models("[]") == []


def test_parse_agy_models():
    text = "gemini-3-pro\tGemini 3 Pro\nheader line\nbad id\tX\nflash\t\n"
    models = contract.parse_agy_models(text)
    assert [(m.id, m.display_name) for m in models] == [("gemini-3-pro", "Gemini 3 Pro"), ("flash", None)]
    assert contract.parse_agy_models("") == []


def test_parse_openai_models():
    assert [m.id for m in contract.parse_openai_models({"data": [{"id": "a"}, {"x": 1}, {"id": "b"}]})] == ["a", "b"]
    assert contract.parse_openai_models("nonsense") == []
    assert contract.parse_openai_models({"data": "nope"}) == []


# --- contracts ---


@pytest.mark.parametrize("cls,name", ADAPTERS)
def test_contract_declares_every_field(cls, name):
    c = make(cls, name).contract(probe=True).to_dict()
    assert set(c["capabilities"]) == set(contract.FIELDS)
    for cap in c["capabilities"].values():
        assert cap["status"] in contract.STATUSES
    assert c["name"] == name
    assert c["capabilities"]["persistent"]["status"] == contract.UNSUPPORTED
    json.dumps(c)  # serializable


@pytest.mark.parametrize("cls,name", ADAPTERS)
def test_legacy_capabilities_agree_with_contract(cls, name):
    a = make(cls, name)
    caps = a.declared()
    assert (caps["resume"].status == contract.UNSUPPORTED) is (not a.capabilities["resume"])
    if not a.capabilities["edit"]:
        assert caps["tools"].status == contract.UNSUPPORTED


def test_probe_off_means_no_version():
    assert make(CodexAdapter, "codex").contract().version is None
    assert make(CodexAdapter, "codex").contract(probe=True).version == "codex 1.0"
    assert make(OpenAICompatAdapter, "freellmapi").contract(probe=True).version is None


def test_agy_contract_flags_read_only_and_unattended():
    caps = make(AntigravityAdapter, "agy").declared()
    assert caps["tools"].status == contract.UNSUPPORTED
    assert "read_only is NOT enforced" in caps["tools"].note
    assert caps["unattended"].status == contract.UNVERIFIED


def test_claude_discovery_not_supported_warning():
    c = make(ClaudeAdapter, "claude", model="sonnet").contract(discover=True)
    assert c.capabilities["model_discovery"].status == contract.UNSUPPORTED
    assert "model discovery is not supported for this provider" in c.warnings
    assert [(m.id, m.source) for m in c.models] == [("sonnet", "configured")]


def test_codex_discovery_and_merge_warning(monkeypatch):
    calls = []

    def fake_run(cmd, timeout=10):
        calls.append(cmd)
        return json.dumps({"models": [{"slug": "gpt-5.5"}]})

    monkeypatch.setattr(contract, "run_command", fake_run)
    c = make(CodexAdapter, "codex", model="gpt-old").contract(discover=True)
    assert calls == [["codex", "debug", "models"]]
    assert [m.id for m in c.models] == ["gpt-5.5", "gpt-old"]
    assert c.models[1].source == "configured"
    assert c.warnings == ["configured model 'gpt-old' is not in the discovered model list"]
    assert c.capabilities["model_discovery"].status == contract.EXPERIMENTAL


def test_agy_discovery(monkeypatch):
    monkeypatch.setattr(contract, "run_command", lambda cmd, timeout=10: "gemini-3-pro\tGemini 3 Pro\n")
    c = make(AntigravityAdapter, "agy").contract(discover=True)
    assert [m.id for m in c.models] == ["gemini-3-pro"]
    assert c.warnings == []


def test_discovery_failure_becomes_warning(monkeypatch):
    def boom(cmd, timeout=10):
        raise RuntimeError("codex debug models exited 2: nope")

    monkeypatch.setattr(contract, "run_command", boom)
    c = make(CodexAdapter, "codex").contract(discover=True)
    assert c.warnings == ["model discovery failed: codex debug models exited 2: nope"]
    assert c.models == []


def test_merge_models_aliases_and_empty_discovery():
    models, warnings = contract.merge_models([], ["gpt-x"])
    assert warnings == [] and models[0].source == "configured"
    models, warnings = contract.merge_models([contract.ModelInfo("a")], ["auto", "a"])
    assert [m.id for m in models] == ["a", "auto"] and warnings == []


# --- FreeLLMAPI: credentials stay out of every output ---


def test_freellmapi_bearer_only_when_key_set(monkeypatch):
    seen = []

    def fake_get(url, headers=None, timeout=10):
        seen.append((url, dict(headers or {})))
        return {"data": [{"id": "m1"}]}

    monkeypatch.setattr(contract, "http_get_json", fake_get)
    monkeypatch.delenv("FREELLMAPI_KEY", raising=False)
    a = make(OpenAICompatAdapter, "freellmapi", base_url="http://h/v1/")
    assert [m.id for m in a.discover_models()] == ["m1"]
    assert seen[-1] == ("http://h/v1/models", {})
    monkeypatch.setenv("FREELLMAPI_KEY", "k-123")
    a.discover_models()
    assert seen[-1][1] == {"Authorization": "Bearer k-123"}


def test_freellmapi_secret_never_in_contract(monkeypatch):
    secret = "sk-very-secret-value-42"
    monkeypatch.setenv("MY_KEY", secret)
    monkeypatch.setattr(contract, "http_get_json", lambda url, headers=None, timeout=10: {"data": []})
    a = make(OpenAICompatAdapter, "freellmapi", api_key_env="MY_KEY", model="auto")
    assert a.health() == {"available": True, "detail": "MY_KEY is set"}
    dumped = json.dumps(a.contract(probe=True, discover=True).to_dict())
    assert secret not in dumped
    monkeypatch.delenv("MY_KEY")
    assert a.health() == {"available": False, "detail": "MY_KEY is not set"}


def test_freellmapi_routed_model_precedence_unchanged():
    a = make(OpenAICompatAdapter, "freellmapi")
    body = json.dumps({"model": "auto", "choices": [{"message": {"content": "hi"}}]})
    assert a.parse_body(body, routed="groq/some-model").model == "groq/some-model"


# --- model substitution ---


@pytest.mark.parametrize(
    "requested,returned,expected",
    [
        ("auto", "groq/llama", False),
        ("default", "x", False),
        (None, "x", False),
        ("sonnet", None, False),
        ("sonnet", "", False),
        ("sonnet", "claude-sonnet-5-5", False),
        ("claude-opus-5-5[1m]", "claude-opus-5-5", False),
        ("llama-3.3-70b", "groq/llama-3.3-70b", False),
        ("sonnet", "claude-haiku-5-5", True),
        ("gpt-5.5", "openrouter/qwen-3", True),
    ],
)
def test_model_substituted(requested, returned, expected):
    assert contract.model_substituted(requested, returned) is expected


def test_note_substitution_writes_ledger_event(tmp_path):
    ledger = Ledger(tmp_path / "l.db")
    try:
        assert contract.note_substitution(ledger, "t1", "freellmapi", "gpt-5.5", "groq/llama") is True
        assert contract.note_substitution(ledger, "t1", "freellmapi", "auto", "groq/llama") is False
        rows = ledger.db.execute("SELECT type, data FROM events WHERE task_id=?", ("t1",)).fetchall()
    finally:
        ledger.close()
    assert len(rows) == 1
    assert rows[0][0] == "model_substituted"
    assert json.loads(rows[0][1]) == {"provider": "freellmapi", "requested": "gpt-5.5", "returned": "groq/llama"}


def test_note_substitution_without_ledger():
    assert contract.note_substitution(None, "t1", "p", "a", "b") is False


def test_claude_main_model_prefers_the_working_model():
    usage = {
        "claude-haiku-5-5": {"costUSD": 0.001, "outputTokens": 20},
        "claude-sonnet-5-5": {"costUSD": 0.05, "outputTokens": 900},
    }
    assert _main_model(usage) == "claude-sonnet-5-5"
    assert _main_model({}) is None
    assert _main_model(None) is None
    assert _main_model("x") is None


# --- CLI ---


def test_cli_capabilities_json(repo, capsys):
    assert main(["-C", str(repo), "providers", "capabilities", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert isinstance(data, list) and data
    for c in data:
        assert set(c["capabilities"]) == set(contract.FIELDS)


def test_cli_capabilities_text_one_provider(repo, capsys):
    assert main(["-C", str(repo), "providers", "capabilities", "claude"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("claude (claude) claude 1.0")
    assert "model_discovery" in out


def test_cli_capabilities_unknown_provider(repo):
    with pytest.raises(SystemExit) as exc:
        main(["-C", str(repo), "providers", "capabilities", "nope"])
    assert "unknown provider 'nope'" in str(exc.value)
