import json

from agentforge.adapters.agy import AntigravityAdapter
from agentforge.adapters.base import RunRequest, classify
from agentforge.adapters.claude import ClaudeAdapter
from agentforge.adapters.codex import CodexAdapter
from agentforge.adapters.openai_compat import OpenAICompatAdapter

CLAUDE_OK = json.dumps(
    {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "OK",
        "session_id": "s-1",
        "total_cost_usd": 0.0123,
        "usage": {
            "input_tokens": 12,
            "output_tokens": 5,
            "cache_read_input_tokens": 900,
            "cache_creation_input_tokens": 40,
        },
    }
)

CODEX_OK = "\n".join(
    json.dumps(e)
    for e in [
        {"type": "thread.started", "thread_id": "th-9"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "OK"}},
        {
            "type": "turn.completed",
            "usage": {
                "input_tokens": 300,
                "cached_input_tokens": 200,
                "output_tokens": 7,
                "reasoning_output_tokens": 3,
            },
        },
    ]
)

AGY_OK = json.dumps(
    {
        "conversation_id": "c-1",
        "status": "success",
        "response": "OK",
        "duration_seconds": 2.1,
        "num_turns": 1,
        "usage": {
            "input_tokens": 50,
            "output_tokens": 4,
            "thinking_tokens": 10,
            "cache_read_tokens": 0,
            "total_tokens": 64,
        },
    }
)


def test_claude_parse_and_command(tmp_path):
    ad = ClaudeAdapter()
    r = ad.parse(CLAUDE_OK, "", 0)
    assert r.ok and r.text == "OK" and r.session_id == "s-1"
    assert (r.usage.input_tokens, r.usage.output_tokens, r.usage.cache_read_tokens, r.usage.cache_write_tokens) == (
        12,
        5,
        900,
        40,
    )
    assert r.usage.cost_usd == 0.0123
    cmd = ad.build_command(RunRequest("hi", tmp_path, read_only=True, max_turns=3))
    assert cmd[:5] == ["claude", "-p", "hi", "--output-format", "json"]
    assert "plan" in cmd and "--max-turns" in cmd
    assert "bypassPermissions" not in cmd and "--dangerously-skip-permissions" not in cmd


def test_claude_error_and_missing_usage_is_unknown():
    r = ClaudeAdapter().parse(json.dumps({"is_error": True, "result": "Usage limit reached"}), "", 1)
    assert not r.ok and r.usage.input_tokens is None
    assert classify(r.error) == "quota"
    assert not ClaudeAdapter().parse("not json", "boom", 1).ok


def test_claude_reasoning_is_a_breakdown_of_reported_output():
    data = json.loads(CLAUDE_OK)
    assert ClaudeAdapter().parse(CLAUDE_OK, "", 0).usage.reasoning_tokens is None
    data["usage"]["output_tokens_details"] = {"thinking_tokens": 3}
    result = ClaudeAdapter().parse(json.dumps(data), "", 0)
    assert (result.usage.output_tokens, result.usage.reasoning_tokens) == (5, 3)


def test_codex_parse_and_sandbox(tmp_path):
    ad = CodexAdapter()
    r = ad.parse(CODEX_OK, "", 0)
    assert r.ok and r.session_id == "th-9" and r.text == "OK"
    # normalised: Codex counts cached tokens inside input_tokens (300 = 100 uncached + 200 cached); raw is kept
    assert (r.usage.input_tokens, r.usage.cache_read_tokens, r.usage.output_tokens, r.usage.reasoning_tokens) == (
        100,
        200,
        7,
        3,
    )
    assert r.usage_raw["turns"][0]["input_tokens"] == 300
    assert "read-only" in ad.build_command(RunRequest("x", tmp_path, read_only=True))
    assert "workspace-write" in ad.build_command(RunRequest("x", tmp_path))
    resume = ad.build_command(RunRequest("x", tmp_path, resume_session="th-9"))
    # exec options before `resume`, then the session id and the prompt last
    assert resume[-3:] == ["resume", "th-9", "x"] and resume.index("--sandbox") < resume.index("resume")


def test_codex_completed_turns_can_have_partial_usage():
    missing = json.dumps({"type": "turn.completed", "usage": {"output_tokens": 3}})
    result = CodexAdapter().parse(f"{CODEX_OK}\n{missing}", "", 0)
    assert result.ok and result.num_turns == 2
    assert result.usage.output_tokens == 10
    assert result.usage.input_tokens is result.usage.cache_read_tokens is result.usage.reasoning_tokens is None


def test_cli_output_is_decoded_as_utf8_whatever_the_locale(tmp_path, monkeypatch):
    """Windows decodes with its ANSI code page by default; a stray byte must not crash the parse (B1)."""
    from conftest import stub_cli

    body = f"import sys\nsys.stdout.buffer.write(b'caf\\xc3\\xa9 \\xff\\n' + {CODEX_OK!r}.encode() + b'\\n')\n"
    stub_cli(monkeypatch, tmp_path / "bin", "codex", body)
    seen = {}
    real_run = __import__("subprocess").run

    def spy(*a, **k):
        seen.update(k)
        return real_run(*a, **k)

    monkeypatch.setattr("agentforge.adapters.base.subprocess.run", spy)
    res = CodexAdapter().run(RunRequest("x", tmp_path, read_only=True))
    assert seen.get("encoding") == "utf-8" and seen.get("errors") == "replace"
    assert res.ok and res.text == "OK"


def test_codex_failed_turn():
    out = json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit"}})
    r = CodexAdapter().parse(out, "", 1)
    assert not r.ok and "usage limit" in r.error and classify(r.error) == "quota"


def test_agy_parse():
    r = AntigravityAdapter().parse(AGY_OK, "", 0)
    assert r.ok and r.session_id == "c-1"
    assert (r.usage.input_tokens, r.usage.output_tokens, r.usage.reasoning_tokens) == (50, 4, 10)
    bad = AntigravityAdapter().parse(json.dumps({"status": "error", "response": "authentication required"}), "", 1)
    assert not bad.ok and classify(bad.error) == "auth"


def test_openai_compat_parse():
    body = json.dumps(
        {
            "model": "x",
            "choices": [{"message": {"content": "OK"}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 2},
        }
    )
    r = OpenAICompatAdapter().parse_body(body, routed="groq/some-model")
    assert r.ok and r.model == "groq/some-model" and r.usage.input_tokens == 9
    assert not OpenAICompatAdapter.can_edit


def test_subprocess_path_with_stub_cli(tmp_path, monkeypatch):
    """Runs the real subprocess code path against a stub `claude` that prints documented JSON."""
    from conftest import stub_cli

    body = f"import pathlib\npathlib.Path('touched.txt').write_text('x')\nprint({CLAUDE_OK!r})\n"
    stub_cli(monkeypatch, tmp_path / "bin", "claude", body)
    work = tmp_path / "w"
    work.mkdir()
    res = ClaudeAdapter().run(RunRequest("do it", work))
    assert res.ok and res.usage.input_tokens == 12 and (work / "touched.txt").exists()


def test_missing_binary_reports_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    res = CodexAdapter().run(RunRequest("x", tmp_path))
    assert not res.ok and "not found" in res.error


def test_openai_compat_explains_bad_replies():
    from agentforge.adapters.openai_compat import OpenAICompatAdapter

    a = OpenAICompatAdapter()
    html = a.parse_body("<!DOCTYPE html><html><body>FreeLLMAPI dashboard</body></html>")
    assert not html.ok and "/v1" in html.error
    err = a.parse_body('{"error": {"message": "Invalid API key"}}')
    assert not err.ok and "Invalid API key" in err.error and err.error_kind == "auth"
    odd = a.parse_body('{"result": "hi"}')
    assert not odd.ok and "result" in odd.error
    parts = a.parse_body('{"choices": [{"message": {"content": [{"type": "text", "text": "Hi"}]}}]}')
    assert parts.ok and parts.text == "Hi" and parts.usage.input_tokens is None
    sse = (
        'data: {"model": "m", "choices": [{"delta": {"content": "O"}}]}\n\n'
        'data: {"choices": [{"delta": {"content": "K"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 1}}\n\n'
        "data: [DONE]\n"
    )
    s = a.parse_body(sse)
    assert s.ok and s.text == "OK" and s.usage.input_tokens == 5 and s.model == "m"
