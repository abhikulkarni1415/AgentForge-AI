"""Critical fix: bounded chat sessions (compaction thrashing) and the artifact fast path (slow file generation)."""

import json
import os

import pytest
from conftest import make_config, sh

from agentforge import artifact as A
from agentforge.adapters.base import RunResult
from agentforge.adapters.claude import ClaudeAdapter
from agentforge.adapters.fake import FakeAdapter, FakeStep
from agentforge.apply import apply_task
from agentforge.chat_guard import ChatGuard, ChatGuardStop, GuardPolicy
from agentforge.console import ConsoleError, chat

# ------------------------------------------------------------------ chat guard


class ContextAdapter(FakeAdapter):
    """A fake provider that reports a context size and native compactions, like Claude's stream-json output."""

    def __init__(self, sizes, compactions=None):
        super().__init__(script=[FakeStep(text="answer")])
        self.sizes, self.compactions_seen = list(sizes), list(compactions or [])

    def run(self, req):
        res = super().run(req)
        res.context_tokens = self.sizes.pop(0) if self.sizes else None
        res.context_window = 100_000
        res.compactions = self.compactions_seen.pop(0) if self.compactions_seen else None
        return res


def _chat(cfg, led, ad, prompt, resume):
    return chat(cfg, led, {"author": ad}, prompt, provider="author", session="s", resume=resume)


def test_chat_continues_a_small_session(repo):
    cfg, led = make_config(repo)
    ad = ContextAdapter([20_000, 30_000, 40_000])
    r1 = _chat(cfg, led, ad, "q1", None)
    r2 = _chat(cfg, led, ad, "q2", r1["session_id"])
    assert ad.calls[1].resume_session == r1["session_id"] and r2["context"]["fresh_session"] is None
    assert r2["context"]["turns"] == 2 and r2["context"]["context_tokens"] == 30_000


def test_chat_starts_fresh_with_a_handoff_before_the_window_fills(repo):
    cfg, led = make_config(repo)
    ad = ContextAdapter([70_000, 20_000])
    r1 = _chat(cfg, led, ad, "explain the runner", None)
    r2 = _chat(cfg, led, ad, "and the gates?", r1["session_id"])
    assert ad.calls[1].resume_session is None, "a full session must not be resumed"
    assert "context at 70000" in r2["context"]["fresh_session"]
    assert "explain the runner" in ad.calls[1].prompt and ad.calls[1].prompt.endswith("and the gates?")
    assert r2["context"]["turns"] == 1


def test_chat_starts_fresh_after_a_native_compaction(repo):
    cfg, led = make_config(repo)
    ad = ContextAdapter([10_000, 10_000], compactions=[1, None])
    r1 = _chat(cfg, led, ad, "q1", None)
    r2 = _chat(cfg, led, ad, "q2", r1["session_id"])
    assert ad.calls[1].resume_session is None and "compacted" in r2["context"]["fresh_session"]


def test_chat_stops_when_fresh_sessions_refill_at_once(repo):
    cfg, led = make_config(repo)
    ad = ContextAdapter([90_000] * 10)
    r = _chat(cfg, led, ad, "q1", None)
    r = _chat(cfg, led, ad, "q2", r["session_id"])  # reset 1 (not rapid: first reset)
    r = _chat(cfg, led, ad, "q3", r["session_id"])  # reset 2, rapid (1 turn after reset 1)
    with pytest.raises(ConsoleError, match="refilled its context"):
        _chat(cfg, led, ad, "q4", r["session_id"])  # would be rapid again: stop, no provider call
    assert len(ad.calls) == 3


def test_guard_turn_limit_and_atomic_state(tmp_path):
    g = ChatGuard(tmp_path, "s", GuardPolicy(max_turns=2))
    ok = RunResult(True, text="a")
    for _ in range(2):
        g.plan("sid", "q")
        g.record("q", ok)
    resume, _prompt, why = g.plan("sid", "q")
    assert resume is None and "2 turns" in why
    files = os.listdir(tmp_path / "chat")
    assert files == ["s.json"], "no temp files left behind"
    assert json.loads((tmp_path / "chat" / "s.json").read_text())["turns"] == 0


def test_guard_state_survives_a_corrupt_file(tmp_path):
    (tmp_path / "chat").mkdir()
    (tmp_path / "chat" / "s.json").write_text("{not json")
    g = ChatGuard(tmp_path, "s")
    assert g.plan("sid", "q")[0] == "sid"


def test_guard_stop_is_bounded(tmp_path):
    g = ChatGuard(tmp_path, "s", GuardPolicy(max_rapid_resets=1))
    g.state.resets = [{"ts": 0, "after_turns": 1, "reason": "x"}]
    g.state.turns, g.state.context_tokens, g.state.window = 1, 99_000, 100_000
    with pytest.raises(ChatGuardStop):
        g.plan("sid", "q")


def test_claude_reports_the_last_calls_context_size():
    lines = [
        {"type": "assistant", "message": {"usage": {"input_tokens": 5, "cache_read_input_tokens": 1000}}},
        {"type": "assistant", "parent_tool_use_id": "t", "message": {"usage": {"input_tokens": 99999}}},
        {
            "type": "assistant",
            "message": {
                "usage": {"input_tokens": 7, "cache_read_input_tokens": 2000, "cache_creation_input_tokens": 300}
            },
        },
        {"type": "result", "result": "ok", "usage": {"input_tokens": 12, "cache_read_input_tokens": 3000}},
    ]
    res = ClaudeAdapter().parse("\n".join(json.dumps(x) for x in lines), "", 0)
    assert res.context_tokens == 2307  # last main-thread call, not the summed usage
    plain = ClaudeAdapter().parse(json.dumps(lines[-1]), "", 0)
    assert plain.context_tokens is None  # plain JSON output: unknown, never zero


# ------------------------------------------------------------------ artifact fast path

VALID = {
    "notes.txt": "hello\n",
    "docs/report.md": "# Report\n\n- one\n",
    "data/rows.csv": "a,b\n1,2\n",
    "data/x.json": '{"a": [1, 2]}\n',
    "site/index.html": "<!doctype html><p>hi</p>\n",
}


@pytest.mark.parametrize("rel", sorted(VALID))
def test_write_creates_a_valid_file_on_its_own_branch(repo, rel):
    cfg, led = make_config(repo)
    res = A.write(cfg, led, rel, VALID[rel], "create it")
    assert res.ok and res.path == rel and res.provider_calls == 0
    assert not (repo / rel).exists(), "nothing is written in the main folder before apply"
    assert led.task(res.task_id)["status"] == "awaiting_approval"
    assert sh(repo, "git", "show", f"{res.branch}:{rel}") == VALID[rel]
    applied = apply_task(repo, led, res.task_id, "owner")
    assert applied.files == [rel] and (repo / rel).read_text() == VALID[rel]


@pytest.mark.parametrize(
    "rel",
    ["../x.txt", "/etc/x.txt", "C:/x.txt", ".git/x.txt", ".agentforge/x.txt", "a/../../x.txt", "README.md", "x.exe"],
)
def test_write_refuses_unsafe_or_existing_paths(repo, rel):
    cfg, led = make_config(repo)
    with pytest.raises(A.ArtifactError):
        A.write(cfg, led, rel, "x\n")


def test_write_refuses_untracked_existing_file_and_symlinked_folder(repo, tmp_path):
    cfg, led = make_config(repo)
    (repo / "scratch.txt").write_text("mine")
    with pytest.raises(A.ArtifactError, match="already exists"):
        A.write(cfg, led, "scratch.txt", "x\n")
    if os.name != "nt":
        (repo / "link").symlink_to(tmp_path)
        with pytest.raises(A.ArtifactError, match="symbolic link"):
            A.write(cfg, led, "link/x.txt", "x\n")


@pytest.mark.parametrize(
    "rel,content,why",
    [
        ("x.json", "{bad", "not valid JSON"),
        ("x.csv", "a,b\n1\n", "column counts"),
        ("x.txt", "   \n", "empty"),
        ("x.html", "plain", "no tags"),
        pytest.param("x.txt", None, "limit", id="oversized"),
    ],
)
def test_write_validates_content_and_creates_no_task(repo, rel, content, why):
    cfg, led = make_config(repo)
    content = "x" * (A.MAX_BYTES + 1) if content is None else content
    with pytest.raises(A.ArtifactError, match=why):
        A.write(cfg, led, rel, content)
    assert "artifact" not in sh(repo, "git", "branch")


def test_write_refuses_secrets(repo):
    cfg, led = make_config(repo)
    with pytest.raises(A.ArtifactError, match="secret"):
        A.write(cfg, led, "keys.txt", "aws = AKIAABCDEFGHIJKLMNOP\n")
    tid = led.db.execute("SELECT id FROM tasks WHERE status='failed'").fetchone()[0]
    assert "keys.txt" not in sh(repo, "git", "ls-tree", "-r", "--name-only", f"agentforge/{tid}")


def test_artifact_literal_paths_ignored_files_and_committed_bytes(repo):
    cfg, led = make_config(repo)
    sh(repo, "git", "config", "core.autocrlf", "true")
    (repo / ".gitignore").write_text("ignored/\n")
    (repo / "n1.md").write_text("# Existing\n")
    sh(repo, "git", "add", ".gitignore", "n1.md")
    sh(repo, "git", "commit", "-qm", "set up paths")
    result = A.write(cfg, led, "n[1].md", "# New\r\n")
    assert result.path == "n[1].md"
    assert result.bytes == len(b"# New\n")
    assert sh(repo, "git", "show", f"{result.branch}:n[1].md") == "# New\n"
    for path in (".", ".GIT/n.md", ".AgentForge/n.md", "NUL.md", "n.md:stream"):
        with pytest.raises(A.ArtifactError):
            A.write(cfg, led, path, "# Invalid\n")
    author = FakeAdapter()
    with pytest.raises(A.ArtifactError, match="ignored by Git"):
        A.generate(cfg, led, {"author": author}, "ignored/guide.md", "write a guide", provider="author")
    assert author.calls == []


def test_artifact_refuses_a_symlink_restored_in_the_worktree(repo, tmp_path):
    cfg, led = make_config(repo)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = repo / "old-link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are unavailable")
    sh(repo, "git", "config", "core.symlinks", "true")
    sh(repo, "git", "add", "old-link")
    sh(repo, "git", "commit", "-qm", "commit a symlink")
    link.unlink()
    link.mkdir()
    with pytest.raises(A.ArtifactError, match="symbolic link"):
        A.write(cfg, led, "old-link/new/guide.md", "# Guide\n")
    assert not (outside / "new").exists()
    assert led.db.execute("SELECT status FROM tasks").fetchone()[0] == "failed"


def test_generate_refuses_before_provider_call_without_an_initial_commit(tmp_path):
    sh(tmp_path, "git", "init", "-q")
    cfg, led = make_config(tmp_path)
    author = FakeAdapter()
    with pytest.raises(A.ArtifactError, match="initial Git commit"):
        A.generate(cfg, led, {"author": author}, "guide.md", "write a guide", provider="author")
    assert author.calls == []


def test_generate_makes_one_tool_less_call_and_writes_locally(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(text='Here:\n```json\n{"items": [1, 2]}\n```\n', writes={"evil.txt": "x"})])
    res = A.generate(cfg, led, {"author": author}, "out/items.json", "a list with 1 and 2", provider="author")
    assert res.ok and res.provider_calls == 1 and len(author.calls) == 1
    req = author.calls[0]
    assert req.read_only and req.tools == "" and req.max_turns == 1 and req.resume_session is None
    assert "calc.py" not in req.prompt and "a list with 1 and 2" in req.prompt
    assert sh(repo, "git", "show", f"{res.branch}:out/items.json") == '{"items": [1, 2]}\n'
    assert not (repo / "evil.txt").exists()


def test_generate_fails_without_a_file_when_the_answer_is_invalid(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(text="```json\n{oops\n```")])
    with pytest.raises(A.ArtifactError, match="JSON"):
        A.generate(cfg, led, {"author": author}, "x.json", "anything", provider="author")
    assert "artifact" not in sh(repo, "git", "branch")


def test_generated_markdown_retains_code_examples(repo):
    cfg, led = make_config(repo)
    content = "# Example\n\n```sh\npython -m agentforge --help\n```\n\nMore details.\n"
    author = FakeAdapter(script=[FakeStep(text="````md\n" + content + "````\n")])
    res = A.generate(cfg, led, {"author": author}, "guide.md", "write a guide", provider="author")
    assert sh(repo, "git", "show", f"{res.branch}:guide.md") == content
    assert A.extract_content(content, markdown=True) == content


def test_generate_checks_the_path_before_spending_a_call(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter()
    with pytest.raises(A.ArtifactError):
        A.generate(cfg, led, {"author": author}, "README.md", "x", provider="author")
    assert author.calls == []
