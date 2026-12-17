import json

import pytest
from conftest import make_config

from agentforge.adapters import FakeAdapter, FakeStep, build_adapters
from agentforge.cli import main
from agentforge.config import Config
from agentforge.console import (
    ConsoleError,
    add_provider,
    chat,
    classify_chat,
    provider_rows,
    set_enabled,
    usage_summary,
)
from agentforge.usage import Usage


def test_chat_is_read_only_and_recorded(repo):
    cfg, led = make_config(repo)
    cfg.routing["plan"] = ["author"]
    author = FakeAdapter(script=[FakeStep(text="Hello", writes={"x.txt": "no"})])
    res = chat(cfg, led, {"author": author}, "hi", session="s1")
    assert res["ok"] and res["text"] == "Hello" and res["provider"] == "author"
    assert author.calls[0].read_only and not (repo / "x.txt").exists()
    res2 = chat(cfg, led, {"author": author}, "again", provider="author", session="s1", resume=res["session_id"])
    assert author.calls[1].resume_session == res["session_id"] and res2["ok"]
    summary = usage_summary(led)
    assert summary["providers"][0]["provider"] == "author" and summary["providers"][0]["runs"] == 2
    assert summary["total"]["input_tokens"] == 200


def test_chat_refuses_switched_off_or_unknown_provider(repo):
    cfg, led = make_config(repo)
    cfg.providers["author"].enabled = False
    with pytest.raises(ConsoleError, match="switched off"):
        chat(cfg, led, {"author": FakeAdapter()}, "hi", provider="author")
    with pytest.raises(ConsoleError, match="unknown"):
        chat(cfg, led, {"author": FakeAdapter()}, "hi", provider="nope")
    with pytest.raises(ConsoleError):
        chat(cfg, led, {"author": FakeAdapter()}, "   ")


CHEAP = '\n[providers.cheap]\ntype = "fake"\nenabled = true\nrole = "summaries"\n'


def _auto_setup(repo, extra=""):
    cfg, led = make_config(repo, CHEAP + extra)
    cfg.routing["plan"] = ["author"]
    cheap = FakeAdapter(script=[FakeStep(text="cheap")] * 3, name="cheap")
    cheap.can_edit = False
    author = FakeAdapter(script=[FakeStep(text="author")] * 3)
    return cfg, led, {"author": author, "cheap": cheap}


@pytest.mark.parametrize("prompt", ["hi", "What is the capital of France?", "thanks, that helps"])
def test_classify_chat_text(prompt):
    assert classify_chat(prompt) == "text"


@pytest.mark.parametrize(
    "prompt",
    [
        "@README.md what is this",
        "explain src/app.py",
        "fix the bug",
        "def f(): pass",
        "why does it crash",
        "x " * 150,
        "a\nb\nc\nd",
    ],
)
def test_classify_chat_code(prompt):
    assert classify_chat(prompt) == "code"


def test_auto_sends_plain_text_to_a_text_only_provider(repo):
    cfg, led, ads = _auto_setup(repo)
    cfg.routing["summaries"] = ["cheap"]
    events = []
    res = chat(cfg, led, ads, "hi", session="s1", on_event=events.append)
    assert res["provider"] == "cheap" and res["route"] == "text" and res["text"] == "cheap"
    assert events[0]["type"] == "start" and events[0]["route"] == "text" and events[0]["provider"] == "cheap"
    res = chat(cfg, led, ads, "explain src/app.py", session="s1")
    assert res["provider"] == "author" and res["route"] == "code"


def test_auto_text_route_uses_the_chat_role_when_set(repo):
    cfg, led, ads = _auto_setup(repo)
    cfg.routing["chat"] = ["author"]
    res = chat(cfg, led, ads, "hi", session="s1")
    assert res["provider"] == "author" and res["route"] == "text"


def test_explicit_provider_is_never_rerouted(repo):
    cfg, led, ads = _auto_setup(repo)
    res = chat(cfg, led, ads, "hi", provider="author", session="s1")
    assert res["provider"] == "author" and res["route"] is None


def test_auto_text_route_skips_switched_off_or_paid_provider(repo):
    cfg, led, ads = _auto_setup(repo)
    cfg.providers["cheap"].enabled = False
    assert chat(cfg, led, ads, "hi", session="s1")["provider"] == "author"
    cfg.providers["cheap"].enabled = True
    cfg.providers["cheap"].paid = True
    assert chat(cfg, led, ads, "hi", session="s1")["provider"] == "author"


def test_auto_changes_provider_and_keeps_only_compatible_native_sessions(repo):
    cfg, led, ads = _auto_setup(repo)
    first = chat(cfg, led, ads, "hi", session="s1")
    assert first["provider"] == "cheap"
    second = chat(cfg, led, ads, "again", session="s1")
    assert second["provider"] == "cheap"
    assert ads["cheap"].calls[1].resume_session == first["session_id"]
    third = chat(cfg, led, ads, "explain src/app.py", session="s1", resume=second["session_id"])
    assert third["provider"] == "author" and ads["author"].calls[0].resume_session is None
    assert "Previous question: again" in ads["author"].calls[0].prompt
    assert third["agent"] == "research" and third["skills"] == ["explain-code"]
    back = chat(cfg, led, ads, "hello again", session="s1")
    assert back["provider"] == "cheap" and ads["cheap"].calls[2].resume_session is None


def test_auto_does_not_share_repository_handoff_with_third_party(repo):
    cfg, led, ads = _auto_setup(repo)
    cfg.providers["cheap"].extra["data_class"] = "third_party"
    chat(cfg, led, ads, "explain src/app.py", session="s")
    res = chat(cfg, led, ads, "say hello", session="s")
    assert res["provider"] == "cheap"
    assert ads["cheap"].calls[0].prompt == "say hello"


def test_unknown_usage_stays_unknown(repo):
    cfg, led = make_config(repo)
    cfg.routing["plan"] = ["author"]
    chat(cfg, led, {"author": FakeAdapter(script=[FakeStep(usage=Usage())])}, "hi")
    p = usage_summary(led)["providers"][0]
    assert p["input_tokens"] is None and p["unmeasured_runs"] == 1


def test_add_enable_disable_provider(repo, monkeypatch):
    make_config(repo)
    add_provider(repo, "groq", "https://api.example.com/v1", "llama", "GROQ_KEY")
    text = (repo / ".agentforge" / "config.toml").read_text()
    assert "GROQ_KEY" in text and 'type = "openai"' in text
    with pytest.raises(ConsoleError):
        add_provider(repo, "groq", "https://x/v1", "m", "K")
    with pytest.raises(ConsoleError):
        add_provider(repo, "Bad Name", "https://x/v1", "m", "K")
    with pytest.raises(ConsoleError):
        add_provider(repo, "ok", "ftp://x", "m", "K")
    cfg = Config.load(repo)
    rows = {r["name"]: r for r in provider_rows(cfg, build_adapters(cfg))}
    assert rows["groq"]["kind"] == "http" and rows["groq"]["key_set"] is False and rows["groq"]["supported"]
    monkeypatch.setenv("GROQ_KEY", "x")
    cfg = Config.load(repo)
    assert {r["name"]: r for r in provider_rows(cfg, build_adapters(cfg))}["groq"]["key_set"] is True
    set_enabled(repo, "groq", False)
    set_enabled(repo, "freellmapi", True)
    cfg = Config.load(repo)
    assert cfg.providers["groq"].enabled is False and cfg.providers["freellmapi"].enabled is True
    assert cfg.providers["claude"].enabled is True  # other sections untouched
    with pytest.raises(ConsoleError):
        set_enabled(repo, "missing", True)


def test_cli_json_commands(repo, capsys, monkeypatch):
    make_config(repo)
    assert main(["-C", str(repo), "providers", "--json"]) == 0
    names = [r["name"] for r in json.loads(capsys.readouterr().out)]
    assert {"claude", "codex", "agy", "freellmapi"} <= set(names)
    assert main(["-C", str(repo), "usage", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["providers"] == []
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("hello"))
    assert main(["-C", str(repo), "chat", "-", "--provider", "nope", "--json"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "unknown provider" in out["error"]
    with pytest.raises(SystemExit):
        main(["-C", str(repo), "providers", "enable"])


def test_set_endpoint_for_lan_freellmapi(repo, capsys):
    from agentforge.console import set_endpoint

    make_config(repo)
    assert main(["-C", str(repo), "providers", "set", "freellmapi", "--base-url", "http://192.168.1.50:3001/v1/"]) == 0
    cfg = Config.load(repo)
    assert cfg.providers["freellmapi"].extra["base_url"] == "http://192.168.1.50:3001/v1"
    assert cfg.providers["freellmapi"].extra["model"] == "auto"  # untouched without --model
    set_endpoint(repo, "freellmapi", model="gpt-x")
    assert Config.load(repo).providers["freellmapi"].extra["model"] == "gpt-x"
    with pytest.raises(ConsoleError):
        set_endpoint(repo, "freellmapi", base_url="192.168.1.50:3001")
    with pytest.raises(ConsoleError):
        set_endpoint(repo, "claude", base_url="http://x/v1")
    set_endpoint(repo, "freellmapi", base_url="http://192.168.1.50:3001")  # dashboard address: /v1 is added
    assert Config.load(repo).providers["freellmapi"].extra["base_url"] == "http://192.168.1.50:3001/v1"
    set_endpoint(repo, "claude", model="sonnet")  # CLI providers can pin a model
    assert Config.load(repo).providers["claude"].extra["model"] == "sonnet"
    set_endpoint(repo, "claude", model="default")
    assert "model" not in Config.load(repo).providers["claude"].extra
    with pytest.raises(SystemExit):
        main(["-C", str(repo), "providers", "set", "freellmapi"])
