"""Faster chat: streaming from each provider type, chat speed settings and the `chat --stream` protocol."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import make_config, stub_cli

from agentforge.adapters import ClaudeAdapter, CodexAdapter, RunRequest
from agentforge.adapters.openai_compat import OpenAICompatAdapter
from agentforge.cli import main
from agentforge.config import Config, ProviderConfig
from agentforge.console import ConsoleError, chat_settings, hint, set_chat_speed

# Lines shaped like the documented `claude -p --output-format stream-json --verbose --include-partial-messages`.
CLAUDE_STREAM = [
    {"type": "system", "subtype": "init", "session_id": "s-1", "model": "claude-sonnet"},
    {"type": "stream_event", "parent_tool_use_id": None, "event": {"type": "message_start"}},
    {
        "type": "assistant",
        "parent_tool_use_id": None,
        "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "src/calc.py"}}]},
    },
    {
        "type": "assistant",
        "parent_tool_use_id": "toolu_sub",
        "message": {"content": [{"type": "tool_use", "name": "Grep", "input": {"pattern": "secret"}}]},
    },
    {"type": "stream_event", "parent_tool_use_id": None, "event": {"type": "message_start"}},
    {
        "type": "stream_event",
        "parent_tool_use_id": None,
        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "add() "}},
    },
    {
        "type": "stream_event",
        "parent_tool_use_id": None,
        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "subtracts."}},
    },
    {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "add() subtracts.",
        "session_id": "s-1",
        "usage": {"input_tokens": 30, "output_tokens": 5, "cache_read_input_tokens": 100},
        "total_cost_usd": 0.01,
    },
]


def _stub(monkeypatch, bindir, name, lines, delay=0):
    """A stub CLI, first on PATH, that records its arguments and prints the given lines, optionally slowly."""
    body = (
        "import json, pathlib, sys, time\n"
        f"pathlib.Path({str(bindir / (name + '.args'))!r}).write_text(chr(10).join(sys.argv[1:]))\n"
        f"for line in {[json.dumps(x) for x in lines]!r}:\n"
        f"    print(line, flush=True)\n"
        f"    time.sleep({delay})\n"
    )
    return stub_cli(monkeypatch, bindir, name, body)


def test_claude_streams_text_and_tools(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    _stub(monkeypatch, bindir, "claude", CLAUDE_STREAM)
    events = []
    req = RunRequest("why?", tmp_path, read_only=True, max_turns=8, model="sonnet", fast_start=True, tools="Read")
    req.on_event = events.append
    res = ClaudeAdapter().run(req)
    assert res.ok and res.text == "add() subtracts." and res.session_id == "s-1"
    assert res.usage.input_tokens == 30 and res.usage.cache_read_tokens == 100
    assert {"type": "tool", "name": "Read", "detail": "src/calc.py"} in events
    assert not any(e.get("name") == "Grep" for e in events)  # subagent activity is left out
    assert "".join(e["text"] for e in events if e["type"] == "text") == "add() subtracts."
    args = (bindir / "claude.args").read_text().split("\n")
    assert "stream-json" in args and "--verbose" in args and "--include-partial-messages" in args
    assert "--strict-mcp-config" in args and "--bare" not in args  # bare mode would drop the subscription login
    assert args[args.index("--max-turns") + 1] == "8" and args[args.index("--model") + 1] == "sonnet"
    assert args[args.index("--tools") + 1] == "Read"


def test_claude_without_streaming_is_unchanged(tmp_path):
    cmd = ClaudeAdapter().build_command(RunRequest("x", tmp_path))
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert "--strict-mcp-config" not in cmd and "--effort" not in cmd
    # stream-json output is parsed by its result event even when another line follows it
    out = "\n".join(json.dumps(x) for x in [*CLAUDE_STREAM, {"type": "system", "subtype": "task_notification"}])
    assert ClaudeAdapter().parse(out, "", 0).text == "add() subtracts."


def test_streaming_timeout_stops_the_cli(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    _stub(monkeypatch, bindir, "claude", CLAUDE_STREAM[:2], delay=5)
    req = RunRequest("x", tmp_path, timeout_s=1, on_event=lambda e: None)
    res = ClaudeAdapter().run(req)
    assert not res.ok and res.error_kind == "timeout"


def test_codex_stream_events_and_effort(tmp_path):
    ad = CodexAdapter()
    cmd = ad.build_command(RunRequest("x", tmp_path, read_only=True, effort="low"))
    assert cmd[cmd.index("-c") + 1] == "model_reasoning_effort=low"
    started = {"type": "item.started", "item": {"type": "command_execution", "command": "rg add"}}
    assert ad.stream_events(json.dumps(started)) == [{"type": "tool", "name": "shell", "detail": "rg add"}]
    done = {"type": "item.completed", "item": {"type": "agent_message", "text": "Hi"}}
    assert ad.stream_events(json.dumps(done))[-1] == {"type": "text", "text": "Hi"}
    assert ad.stream_events("not json") == []


class _SSE(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen = body
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for part in ("Hel", "lo"):
            chunk = {"model": "m1", "choices": [{"delta": {"content": part}}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
        usage = {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 2}}
        self.wfile.write(f"data: {json.dumps(usage)}\n\ndata: [DONE]\n\n".encode())

    def log_message(self, *args):
        pass


def test_openai_compat_streams(tmp_path, monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _SSE)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("TEST_KEY", "k")
        pc = ProviderConfig(
            "free", extra={"base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key_env": "TEST_KEY"}
        )
        events = []
        res = OpenAICompatAdapter(pc).run(RunRequest("hi", tmp_path, on_event=events.append))
    finally:
        server.shutdown()
    assert _SSE.seen["stream"] is True and _SSE.seen["stream_options"] == {"include_usage": True}
    assert [e["text"] for e in events] == ["Hel", "lo"]
    assert res.ok and res.text == "Hello" and res.usage.input_tokens == 4 and res.usage.output_tokens == 2
    t = res.timings
    assert 0 <= t["connected"] <= t["first_token"] <= t["total"]


def test_chat_speed_defaults_and_overrides(repo):
    make_config(repo)
    cfg = Config.load(repo)
    claude = chat_settings("claude", cfg.providers["claude"])
    assert claude == {"model": "sonnet", "max_turns": 8, "effort": None, "fast_start": True, "tools": "Read,Grep,Glob"}
    assert chat_settings("codex", cfg.providers["codex"])["tools"] is None  # only Claude chat narrows its tools
    assert chat_settings("codex", cfg.providers["codex"])["effort"] == "low"
    assert chat_settings("freellmapi", cfg.providers["freellmapi"])["model"] == "auto"  # its pinned model
    set_chat_speed(repo, "claude", model="opus", max_turns=15, effort="high", fast_start=False, tools="Read")
    claude = chat_settings("claude", Config.load(repo).providers["claude"])
    assert claude == {"model": "opus", "max_turns": 15, "effort": "high", "fast_start": False, "tools": "Read"}
    set_chat_speed(repo, "claude", model="default", effort="default")
    claude = chat_settings("claude", Config.load(repo).providers["claude"])
    assert claude["model"] is None and claude["effort"] is None  # the CLI's own defaults
    with pytest.raises(ConsoleError):
        set_chat_speed(repo, "claude", max_turns=0)
    with pytest.raises(ConsoleError):
        set_chat_speed(repo, "claude", effort="turbo")
    with pytest.raises(ConsoleError):
        set_chat_speed(repo, "claude", model="a b")
    assert main(["-C", str(repo), "providers", "speed", "codex", "--turns", "5", "--effort", "medium"]) == 0
    codex = chat_settings("codex", Config.load(repo).providers["codex"])
    assert codex["max_turns"] == 5 and codex["effort"] == "medium"
    assert main(["-C", str(repo), "providers", "speed", "claude", "--fast-start", "on"]) == 0
    assert chat_settings("claude", Config.load(repo).providers["claude"])["fast_start"] is True


def test_chat_tools_setting(repo):
    make_config(repo)
    get = lambda: chat_settings("claude", Config.load(repo).providers["claude"])["tools"]  # noqa: E731
    set_chat_speed(repo, "claude", tools="default")
    assert get() is None  # the flag is left out, so the CLI uses its full default set
    set_chat_speed(repo, "claude", tools="")
    assert get() == ""  # no tools at all
    set_chat_speed(repo, "claude", tools="Read, Grep")
    assert get() == "Read,Grep"
    for bad in ("Read;rm", "Read,", "Bash(rm -rf)", "x" * 201):
        with pytest.raises(ConsoleError):
            set_chat_speed(repo, "claude", tools=bad)
    assert get() == "Read,Grep"  # a rejected value changes nothing
    assert main(["-C", str(repo), "providers", "speed", "claude", "--tools", "Read,Glob"]) == 0
    assert get() == "Read,Glob"
    assert main(["-C", str(repo), "providers", "speed", "claude", "--tools", ""]) == 0
    assert get() == ""


def test_claude_tools_flag(tmp_path):
    build = ClaudeAdapter().build_command
    assert "--tools" not in build(RunRequest("x", tmp_path))  # tasks, review and planning keep the CLI default
    cmd = build(RunRequest("x", tmp_path, tools=""))
    assert cmd[cmd.index("--tools") + 1] == ""
    cmd = build(RunRequest("x", tmp_path, tools="Read,Grep,Glob"))
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep,Glob"


def test_cli_chat_stream_protocol(repo, tmp_path, monkeypatch, capsys):
    make_config(repo)
    bindir = tmp_path / "bin"
    _stub(monkeypatch, bindir, "claude", CLAUDE_STREAM)
    assert main(["-C", str(repo), "chat", "why", "--provider", "claude", "--session", "s", "--stream"]) == 0
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert events[0] == {"type": "start", "provider": "claude", "model": "sonnet", "route": None}
    assert {"type": "tool", "name": "Read", "detail": "src/calc.py"} in events
    done = events[-1]
    assert done["type"] == "done" and done["ok"] and done["text"] == "add() subtracts."
    assert done["model"] == "sonnet" and isinstance(done["elapsed_s"], float)
    t = done["timings"]  # one clock: set-up, then the provider's stages, never first token after the end
    assert t["setup"] <= t["connected"] <= t["first_token"] <= t["total"] <= done["elapsed_s"] + 0.1
    assert done["usage"]["input_tokens"] == 30
    args = (bindir / "claude.args").read_text().split("\n")
    assert args[args.index("--tools") + 1] == "Read,Grep,Glob"  # chat reads code; it does not edit or run it


def test_hints_for_turn_limit_and_old_cli():
    assert "Speed" in hint("claude", "error_max_turns")
    assert "claude update" in hint("claude", "error: unknown option '--include-partial-messages'")
    assert "--tools default" in hint("claude", "error: unknown option '--tools'")
