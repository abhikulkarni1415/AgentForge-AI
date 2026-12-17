"""T6: a retry continues the author's own session when the provider can resume; everything else starts fresh."""

import pytest
from conftest import make_config
from test_runner import APPROVE, FIX, runner, spec

from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.usage import Usage

BROKEN = {"src/calc.py": "def add(a, b):\n    return 0\n"}
REJECT = FakeStep(text='{"verdict": "changes", "issues": ["add a test"]}')


def author_calls(adapter):
    return [c for c in adapter.calls if not c.read_only]


def test_gate_failure_retry_resumes_author_session(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=BROKEN), FakeStep(writes=FIX)])
    out = runner(cfg, led, author).run(spec())
    assert out.status == "awaiting_approval"
    first, second = author.calls
    assert first.resume_session is None
    assert second.resume_session == "fake-1"
    assert "was not accepted" in second.prompt  # compact follow-up, not the full task prompt
    assert "Objective" not in second.prompt and "Feedback" in second.prompt


def test_review_changes_retry_resumes_and_carries_feedback(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=FIX), FakeStep(writes={"src/test_calc.py": "x = 1\n"})])
    reviewer = FakeAdapter(script=[REJECT, APPROVE])
    out = runner(cfg, led, author, reviewer).run(spec())
    assert out.status == "awaiting_approval"
    assert author.calls[1].resume_session == "fake-1"
    assert "add a test" in author.calls[1].prompt
    assert all(c.resume_session is None for c in reviewer.calls)  # review is always a fresh session
    assert all(c.read_only for c in reviewer.calls)


@pytest.mark.parametrize(
    "first_review",
    [FakeStep(ok=False, text="review timed out"), FakeStep(text="Review is incomplete.")],
    ids=["provider-error", "invalid-verdict"],
)
def test_resume_retries_review_of_the_same_checkpoint_at_the_author_attempt_limit(repo, first_review):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=FIX)])
    reviewer = FakeAdapter(script=[first_review, APPROVE])
    r = runner(cfg, led, author, reviewer)
    assert r.run(spec(max_attempts=1)).status == "needs_review"
    assert not led.relevant_handoffs("fix", ["src/**"])
    assert r.resume("fix-add").status == "awaiting_approval"
    assert len(author.calls) == 1
    assert len(reviewer.calls) == 2 and all(call.read_only for call in reviewer.calls)
    assert reviewer.calls[0].prompt == reviewer.calls[1].prompt
    assert [s["attempt"] for s in led.steps("fix-add") if s["name"] == "gates"] == [1, 1]


def test_resume_retries_interrupted_review_at_the_author_attempt_limit(repo, monkeypatch):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=FIX)])
    reviewer = FakeAdapter(script=[APPROVE])
    r = runner(cfg, led, author, reviewer)

    def interrupt(_request):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(reviewer, "run", interrupt)
        with pytest.raises(KeyboardInterrupt):
            r.run(spec(max_attempts=1))

    assert led.task("fix-add")["status"] == "running"
    assert r.resume("fix-add").status == "awaiting_approval"
    assert len(author.calls) == 1
    assert len(reviewer.calls) == 1 and reviewer.calls[0].read_only
    assert [s["status"] for s in led.steps("fix-add") if s["name"] == "review"] == ["interrupted", "done"]


def test_resume_preserves_a_changes_verdict_when_issues_describe_a_reviewer_error(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=FIX)])
    changes = FakeStep(text='{"verdict": "changes", "issues": "reviewer error: improve the error message"}')
    reviewer = FakeAdapter(script=[changes, APPROVE])
    r = runner(cfg, led, author, reviewer)

    assert r.run(spec(max_attempts=1)).status == "failed"
    assert r.resume("fix-add").status == "failed"
    assert len(author.calls) == len(reviewer.calls) == 1


def test_failed_author_call_makes_next_attempt_fresh(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(ok=False, text="model crashed"), FakeStep(writes=FIX)])
    out = runner(cfg, led, author).run(spec())
    assert out.status == "awaiting_approval"
    assert [c.resume_session for c in author.calls] == [None, None]
    assert "model crashed" in author.calls[1].prompt
    assert "Objective" in author.calls[1].prompt or spec().objective in author.calls[1].prompt


def test_provider_without_resume_starts_fresh(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=BROKEN), FakeStep(writes=FIX)])
    author.capabilities = {**author.capabilities, "resume": False}
    out = runner(cfg, led, author).run(spec())
    assert out.status == "awaiting_approval"
    assert [c.resume_session for c in author.calls] == [None, None]
    assert spec().objective in author.calls[1].prompt


def test_reopened_task_only_reuses_session_with_matching_context(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=FIX), FakeStep(writes=FIX), FakeStep(writes=FIX)])
    assert runner(cfg, led, author).run(spec()).status == "awaiting_approval"
    assert runner(cfg, led, author).revise("fix-add", "Review again").status == "awaiting_approval"
    cfg.providers["author"].extra["model"] = "new-model"
    assert runner(cfg, led, author).revise("fix-add", "Review again under the new model").status == "awaiting_approval"
    assert [c.resume_session for c in author.calls] == [None, "fake-1", None]
    assert author.calls[-1].model == "new-model"
    assert spec().objective in author.calls[-1].prompt


def test_failed_resume_falls_back_to_fresh_in_same_attempt(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(
        script=[FakeStep(writes=BROKEN), FakeStep(ok=False, text="no conversation found"), FakeStep(writes=FIX)]
    )
    out = runner(cfg, led, author).run(spec(max_attempts=2))
    assert out.status == "awaiting_approval"  # the failed resume did not use up the second attempt
    assert [c.resume_session for c in author.calls] == [None, "fake-1", None]
    assert spec().objective in author.calls[2].prompt
    steps = [(s["name"], s["attempt"], s["status"]) for s in led.steps("fix-add") if s["name"] == "author"]
    assert steps == [("author", 1, "done"), ("author", 2, "resume_failed"), ("author", 2, "done")]
    failed = next(s for s in led.steps("fix-add") if s["status"] == "resume_failed")
    assert "no conversation found" in failed["detail"]


def test_pausable_error_on_resume_still_pauses(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(script=[FakeStep(writes=BROKEN), FakeStep(ok=False, text="limit", error_kind="quota")])
    out = runner(cfg, led, author).run(spec())
    assert out.status == "paused"
    assert len(author.calls) == 2 and author.calls[1].resume_session == "fake-1"


def test_interrupted_author_step_resumes_task_fresh(repo):
    from agentforge.workspace import Workspace

    cfg, led = make_config(repo)
    s = spec()
    led.create_task(s)
    author = FakeAdapter(script=[FakeStep(writes=FIX)])
    r = runner(cfg, led, author)
    ws = Workspace(repo, s.id, cfg.state_dir)
    led.update_task(s.id, base_commit=ws.create(), status="running")
    sid = led.start_step(s.id, "author", 1, "author")  # crashed mid-step, after the CLI reported a session
    led.db.execute("UPDATE steps SET session_id='stale-session' WHERE id=?", (sid,))
    out = r.resume(s.id)
    assert out.status == "awaiting_approval"
    assert [c.resume_session for c in author.calls] == [None]  # an interrupted session is never continued
    assert spec().objective in author.calls[0].prompt


def test_resumed_call_records_cost_delta(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(
        script=[
            FakeStep(writes=BROKEN, usage=Usage(100, 20, 0, 0, 0, 0.10)),
            FakeStep(writes=FIX, usage=Usage(50, 10, 0, 0, 0, 0.25)),
        ]
    )
    author.capabilities = {**author.capabilities, "cumulative_cost_on_resume": True}
    runner(cfg, led, author).run(spec())
    rows = led.db.execute(
        "SELECT cost_usd, reported_cost_usd FROM usage WHERE provider='author' ORDER BY id"
    ).fetchall()
    assert [r["reported_cost_usd"] for r in rows] == [0.10, 0.25]
    assert rows[0]["cost_usd"] == 0.10
    assert abs(rows[1]["cost_usd"] - 0.15) < 1e-9  # this call's share, not the session's running total
