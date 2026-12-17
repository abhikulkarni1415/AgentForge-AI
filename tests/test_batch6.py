"""M5 Batch 6: provider features through documented CLI options (image, JSON schema, fork, budget cap, web
search), declared per adapter and required by routing."""

import json

import pytest
from conftest import make_config

from agentforge import capabilities as CAPS
from agentforge.adapters import FakeAdapter, RunRequest
from agentforge.adapters.claude import ClaudeAdapter
from agentforge.adapters.codex import CodexAdapter
from agentforge.adapters.contract import UNSUPPORTED, Capability
from agentforge.cli import main
from agentforge.console import ConsoleError, chat

SCHEMA = '{"type":"object","properties":{"n":{"type":"integer"}},"required":["n"]}'


class NoImages(FakeAdapter):
    def feature_support(self):
        caps = super().feature_support()
        caps["input.image"] = Capability(UNSUPPORTED, "text only")
        return caps


def _png(repo):
    path = repo / "shot.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    return path


def test_registry_lists_feature_capabilities():
    caps = CAPS.provider_capabilities(ClaudeAdapter())
    assert caps["output.json_schema"]["status"] == "supported"
    assert caps["input.image"]["status"] == "unsupported"
    codex = CAPS.provider_capabilities(CodexAdapter())
    assert codex["input.image"]["status"] == "supported"
    assert codex["budget.max_usd"]["status"] == "unsupported"
    assert set(CAPS.FEATURE_IDS) <= set(CAPS.KNOWN)


def test_claude_flags():
    req = RunRequest("hi", ".", read_only=True, resume_session="abc", fork_session=True)
    req.json_schema, req.max_budget_usd = SCHEMA, 0.5
    cmd = ClaudeAdapter().build_command(req)
    assert cmd[cmd.index("--json-schema") + 1] == SCHEMA
    assert cmd[cmd.index("--max-budget-usd") + 1] == "0.5"
    assert cmd[cmd.index("--resume") + 1 :] == ["abc", "--fork-session"]


def test_claude_web_search_keeps_web_tools_in_a_trimmed_tool_list():
    cmd = ClaudeAdapter().build_command(RunRequest("hi", ".", read_only=True, tools="Read,Grep", web_search=True))
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep,WebSearch,WebFetch"


def test_claude_reads_structured_output():
    out = json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "result": "",
            "structured_output": {"n": 3},
            "session_id": "s",
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    )
    res = ClaudeAdapter().parse(out, "", 0)
    assert json.loads(res.text) == {"n": 3}


def test_codex_flags(tmp_path):
    req = RunRequest("describe it", tmp_path, read_only=True, images=("/a.png", "/b.png"), web_search=True)
    req.json_schema = SCHEMA
    cmd = CodexAdapter().build_command(req)
    assert cmd[1:4] == ["exec", "--image", "/a.png,/b.png"]
    assert cmd[4].startswith("--")  # a flag follows --image, so the prompt can never be read as an image
    assert ["-c", 'web_search="live"'] == cmd[cmd.index('web_search="live"') - 1 : cmd.index('web_search="live"') + 1]
    schema_path = cmd[cmd.index("--output-schema") + 1]
    assert json.loads(open(schema_path, encoding="utf-8").read())["required"] == ["n"]
    assert cmd[-1] == "describe it"


def test_deny_web_wins_over_web_search():
    cmd = CodexAdapter().build_command(RunRequest("x", ".", deny_web=True, web_search=True))
    assert 'web_search="live"' not in cmd and 'web_search="disabled"' in cmd


def test_chat_passes_features_and_validates_them(repo):
    cfg, led = make_config(repo)
    fake = FakeAdapter(name="author")
    chat(
        cfg,
        led,
        {"author": fake},
        "what is this?",
        provider="author",
        features={"images": [str(_png(repo))], "json_schema": SCHEMA, "max_budget_usd": 1, "web_search": True},
    )
    req = fake.calls[-1]
    assert req.images == (str(_png(repo).resolve()),) and json.loads(req.json_schema)["type"] == "object"
    assert req.max_budget_usd == 1.0 and req.web_search
    with pytest.raises(ConsoleError, match="not an image"):
        chat(cfg, led, {"author": fake}, "x", provider="author", features={"images": ["README.md"]})
    with pytest.raises(ConsoleError, match="not valid JSON"):
        chat(cfg, led, {"author": fake}, "x", provider="author", features={"json_schema": "{nope"})
    with pytest.raises(ConsoleError, match="fork needs"):
        chat(cfg, led, {"author": fake}, "x", provider="author", features={"fork_session": True})
    with pytest.raises(ConsoleError, match="unknown chat feature"):
        chat(cfg, led, {"author": fake}, "x", provider="author", features={"video": True})


def test_chat_refuses_a_named_provider_without_the_feature(repo):
    cfg, led = make_config(repo)
    with pytest.raises(ConsoleError, match="does not support input.image"):
        chat(
            cfg,
            led,
            {"author": NoImages(name="author")},
            "x",
            provider="author",
            features={"images": [str(_png(repo))]},
        )


def test_auto_chat_routes_to_a_provider_with_the_feature(repo):
    cfg, led = make_config(repo)
    text_only, vision = NoImages(name="author"), FakeAdapter(name="reviewer")
    cfg.routing["plan"] = ["author", "reviewer"]
    cfg.routing["coding"] = ["author", "reviewer"]
    res = chat(
        cfg,
        led,
        {"author": text_only, "reviewer": vision},
        "what is this?",
        provider="auto",
        features={"images": [str(_png(repo))]},
    )
    assert res["provider"] == "reviewer" and not text_only.calls


def test_web_search_is_refused_when_the_project_denies_web(repo):
    cfg, led = make_config(repo, '\n[permissions]\nweb = "deny"\n')
    with pytest.raises(ConsoleError, match="denied"):
        chat(cfg, led, {"author": FakeAdapter(name="author")}, "x", provider="author", features={"web_search": True})


def test_cli_chat_feature_flags(repo, capsys):
    make_config(repo)
    (repo / "schema.json").write_text(SCHEMA)
    code = main(
        [
            "-C",
            str(repo),
            "chat",
            "hello",
            "--provider",
            "author",
            "--json",
            "--json-schema",
            "schema.json",
            "--image",
            str(_png(repo)),
            "--search",
            "--max-budget-usd",
            "0.25",
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["ok"], out
