"""Owner's Windows run: the review prompt carries the whole diff, the command line passed 32,767 characters and
CreateProcess failed (WinError 206), reported as "codex.EXE not found". Then `resume` ran the author again although
only the review had failed. Long prompts now go on stdin, the error says what happened, and resume re-runs only
the review."""

import json

from conftest import make_config, stub_cli
from test_runner import APPROVE, FIX, runner, spec

from agentforge.adapters import ClaudeAdapter, CodexAdapter, FakeAdapter, FakeStep, RunRequest
from agentforge.adapters.base import LONG_PROMPT, _start_error
from agentforge.adapters.claude import STDIN_INSTRUCTION

CLAUDE_OK = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "OK", "session_id": "s"})
CODEX_OK = "\n".join(
    json.dumps(e)
    for e in [
        {"type": "thread.started", "thread_id": "th"},
        {"type": "item.completed", "item": {"id": "i", "type": "agent_message", "text": "OK"}},
        {"type": "turn.completed", "usage": {"input_tokens": 3, "cached_input_tokens": 0, "output_tokens": 1}},
    ]
)


def _recorder(monkeypatch, bindir, name, reply):
    body = (
        "import pathlib, sys\n"
        f"pathlib.Path({str(bindir / 'args.txt')!r}).write_text(chr(10).join(sys.argv[1:]), encoding='utf-8')\n"
        f"pathlib.Path({str(bindir / 'stdin.txt')!r}).write_text(sys.stdin.read(), encoding='utf-8')\n"
        f"print({reply!r})\n"
    )
    stub_cli(monkeypatch, bindir, name, body)
    return lambda: ((bindir / "args.txt").read_text(encoding="utf-8"), (bindir / "stdin.txt").read_text("utf-8"))


LONG = "Review this diff:\n" + "+ x = 1\n" * (LONG_PROMPT // 4)


def test_codex_reads_a_long_prompt_from_stdin(tmp_path, monkeypatch):
    seen = _recorder(monkeypatch, tmp_path / "bin", "codex", CODEX_OK)
    res = CodexAdapter().run(RunRequest(LONG, tmp_path, read_only=True))
    args, stdin = seen()
    assert res.ok and args.split("\n")[-1] == "-" and stdin == LONG and len(args) < 1000
    # a short prompt stays an argument, as before
    CodexAdapter().run(RunRequest("short", tmp_path, read_only=True))
    args, stdin = seen()
    assert args.split("\n")[-1] == "short" and stdin == ""
    # resume keeps the argument (stdin for `resume` is not documented)
    assert CodexAdapter().build_command(RunRequest(LONG, tmp_path, resume_session="th"))[-1] == LONG


def test_claude_reads_a_long_prompt_from_stdin_also_when_streaming(tmp_path, monkeypatch):
    seen = _recorder(monkeypatch, tmp_path / "bin", "claude", CLAUDE_OK)
    res = ClaudeAdapter().run(RunRequest(LONG, tmp_path, read_only=True))
    args, stdin = seen()
    assert res.ok and args.split("\n")[1] == STDIN_INSTRUCTION and stdin == LONG
    ClaudeAdapter().run(RunRequest(LONG, tmp_path, read_only=True, on_event=lambda e: None))
    args, stdin = seen()
    assert args.split("\n")[1] == STDIN_INSTRUCTION and stdin == LONG
    ClaudeAdapter().run(RunRequest("short", tmp_path, read_only=True))
    assert seen()[0].split("\n")[1] == "short"


def test_start_errors_do_not_blame_path_when_the_binary_exists(tmp_path):
    exe = tmp_path / "codex.EXE"
    exe.write_text("")
    too_long = FileNotFoundError(2, "The filename or extension is too long")
    too_long.winerror = 206
    assert "command line is too long" in _start_error([str(exe), "x"], too_long)
    assert "too long" in _start_error([str(exe), "y" * 40000], FileNotFoundError(2, "x"))
    assert "not found on PATH" in _start_error(["no-such-cli-xyz"], FileNotFoundError(2, "x"))
    assert "could not start" in _start_error([str(exe)], PermissionError(13, "denied"))


def test_resume_after_a_failed_reviewer_runs_only_the_review(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=FIX)])
    broken = FakeAdapter(script=[FakeStep(ok=False, text="codex.EXE not found on PATH")])
    out = runner(cfg, led, author, broken).run(spec())
    assert out.status == "needs_review" and len(author.calls) == 1
    reviewer = FakeAdapter(script=[APPROVE])
    out = runner(cfg, led, author, reviewer).resume("fix-add")
    assert out.status == "awaiting_approval"
    assert len(author.calls) == 1  # the author was not run (and paid for) again
    assert len(reviewer.calls) == 1 and reviewer.calls[0].read_only
    names = [s["name"] for s in led.steps("fix-add")]
    assert names.count("author") == 1 and names.count("review") == 2


def test_resume_after_review_changes_still_runs_the_author(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=FIX)])
    changes = FakeAdapter(script=[FakeStep(text='{"verdict": "changes", "issues": ["x"]}')])
    spec1 = spec(max_attempts=1)
    out = runner(cfg, led, author, changes).run(spec1)
    assert out.status == "failed"
    # A real verdict is not "pending": nothing is re-reviewed without a new author attempt.
    from agentforge.runner import Runner

    assert Runner._pending_review(led.steps("fix-add")) is None
