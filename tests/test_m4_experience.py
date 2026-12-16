"""M4 Phases 2-4: experience records, outcome evaluation and failure intelligence. No provider calls."""

from __future__ import annotations

import pytest
from m4_fixtures import add_task, project

from agentforge.experience import Experience, ExperienceError, ExperienceStore, from_task, sync
from agentforge.failure import FORBIDDEN_ACTIONS, STRATEGIES, FailureIntel, advise, classify, fingerprint
from agentforge.outcome import LEARNING_SIGNAL, OUTCOMES, evaluate


# ---------------------------------------------------------------- Phase 3: outcomes
@pytest.mark.parametrize(
    "ev,expected",
    [
        ({"acceptance": [True], "review": "approve"}, "verified_success"),
        ({"acceptance": [True], "review": None}, "successful_execution"),
        ({"acceptance": [True, False]}, "partial"),
        ({"acceptance": [False]}, "failed"),
        ({"status": "cancelled"}, "cancelled"),
        ({"status": "paused"}, "blocked"),
        ({"process_ok": True}, "unverified"),
        ({"acceptance": [True], "review": "approve", "owner": "rejected"}, "owner_rejected"),
        ({"acceptance": [True], "review": "approve", "security_ok": False}, "security_failure"),
        ({"acceptance": [True], "regression": True}, "regression_failure"),
        ({"acceptance": [True], "review": "request_changes"}, "failed"),
    ],
)
def test_outcome_classes(ev, expected):
    assert evaluate(ev).outcome == expected
    assert expected in OUTCOMES


def test_confidence_exit_code_and_low_tokens_are_not_success():
    v = evaluate({"process_ok": True, "confidence": 0.99, "low_tokens": True, "exit_code_zero": True})
    assert v.outcome == "unverified" and not v.verified and v.success is None
    assert any("ignored confidence" in r for r in v.reasons)


def test_incomplete_cheap_work_is_not_rewarded():
    assert LEARNING_SIGNAL[evaluate({"acceptance": [True, False], "low_tokens": True}).outcome] is False


def test_owner_acceptance_verifies_text_work_without_review():
    assert evaluate({"owner": "accepted", "review_required": True}).outcome == "verified_success"


# ---------------------------------------------------------------- Phase 2: experience records
def test_experience_from_ledger_task_references_usage(tmp_path):
    root, cfg, led = project(tmp_path)
    add_task(led, "t1")
    exp = from_task(led, cfg, "t1", skill="fix-bug", retrieval_strategy="hybrid")
    assert exp.outcome == "verified_success" and exp.verification == "verified"
    assert exp.provider == "author" and exp.model == "m1" and exp.effort == "medium"
    assert exp.skill == "fix-bug" and exp.retrieval_strategy == "hybrid"
    assert exp.escalations is None and exp.checkpoints is None  # not observed -> unknown
    store = ExperienceStore.for_config(led, cfg)
    store.put(exp)
    u = store.usage(store.get(exp.id))
    assert (u.input_tokens, u.output_tokens) == (100, 50)
    # the ledger stays the accounting source: totals are identical and nothing was copied
    assert led.task_usage("t1").input_tokens == 100
    assert "input_tokens" not in store.get(exp.id).to_dict()


def test_recording_twice_keeps_one_row_and_sync_is_idempotent(tmp_path):
    root, cfg, led = project(tmp_path)
    add_task(led, "t1")
    add_task(led, "t2", gates=(False,), review=None, status="failed", error="AssertionError in test_add")
    assert sync(led, cfg)["added"] == 2
    assert sync(led, cfg) == {"added": 0, "total": 2}
    store = ExperienceStore.for_config(led, cfg)
    store.put(from_task(led, cfg, "t1"))
    assert store.count() == 2
    failed = store.by_task("t2")[0]
    assert failed.outcome == "failed" and failed.failure_category == "test_failure"


def test_manual_records_cannot_be_verified_or_used_for_learning(tmp_path):
    root, cfg, led = project(tmp_path)
    store = ExperienceStore.for_config(led, cfg)
    eid = store.put(
        Experience(
            project=store.project,
            source_key="manual:1",
            provider="x",
            outcome="verified_success",
            provenance="manual",
            verification="verified",
        )
    )
    assert store.get(eid).verification == "unverified"
    assert store.eligible() == []
    with pytest.raises(ExperienceError):
        store.set_verification(eid, "verified")


def test_project_isolation(tmp_path):
    root, cfg, led = project(tmp_path)
    a, b = ExperienceStore(led, "alpha"), ExperienceStore(led, "beta")
    eid = a.put(Experience(project="alpha", source_key="k"))
    assert b.list() == [] and a.count() == 1
    with pytest.raises(ExperienceError):
        b.get(eid)
    with pytest.raises(ExperienceError):
        b.put(Experience(project="alpha", source_key="k2"))


def test_feedback_only_from_trusted_actors_and_corrections_supersede(tmp_path):
    root, cfg, led = project(tmp_path)
    add_task(led, "t1")
    store = ExperienceStore.for_config(led, cfg)
    eid = store.put(from_task(led, cfg, "t1"))
    for actor in ("tool", "model", "connector", "scheduler"):
        with pytest.raises(ExperienceError):
            store.add_feedback(eid, actor, "rejected")
    fid = store.add_feedback(eid, "owner", "rejected", "wrong")
    assert store.eligible()[0].outcome == "owner_rejected"
    store.correct_feedback(fid, "owner", "accepted", "my mistake")
    fb = store.feedback(eid)
    assert [f["value"] for f in fb] == ["accepted"]
    assert store.eligible()[0].outcome == "verified_success"


def test_delete_and_export(tmp_path):
    root, cfg, led = project(tmp_path)
    add_task(led, "t1")
    store = ExperienceStore.for_config(led, cfg)
    eid = store.put(from_task(led, cfg, "t1"))
    store.add_feedback(eid, "owner", "useful")
    out = tmp_path / "x.json"
    data = store.export(out)
    assert out.exists() and len(data["experiences"]) == 1 and len(data["feedback"]) == 1
    assert store.delete(eid) and store.count() == 0
    assert store.export()["feedback"] == []


# ---------------------------------------------------------------- Phase 4: failure intelligence
@pytest.mark.parametrize(
    "text,cat",
    [
        ("HTTP 429 Too Many Requests", "rate_limit"),
        ("request timed out after 120s", "provider_timeout"),
        ("Permission denied: /etc/passwd", "permission_denial"),
        ("provider foo is not configured", "invalid_configuration"),
        ("context length exceeded: 210000 tokens", "excessive_context"),
        ("compaction thrashing detected", "compaction_thrashing"),
        ("stale graph node for src/a.py", "stale_graph"),
        ("delegation depth exceeded", "repeated_agent_delegation"),
        ("budget reached: max_calls 20", "resource_budget_exhaustion"),
        ("codex cannot edit files", "unsupported_model_capability"),
        ("something odd", "unknown"),
    ],
)
def test_failure_classification(text, cat):
    assert classify(text).category == cat


def test_fingerprint_ignores_volatile_parts():
    a = fingerprint("tool_failure", "exit code 2 in /tmp/a/b.py at 0xdeadbeef1")
    b = fingerprint("tool_failure", "exit code 7 in /home/x/c.py at 0xfeedface9")
    assert a == b


def test_permanent_failures_are_never_retried_and_repeats_are_suppressed():
    perm = advise(classify("Permission denied"), occurrences=1)
    assert not perm.retry_allowed and perm.human_needed
    first = advise(classify("request timed out"), occurrences=1)
    assert first.retry_allowed
    third = advise(classify("request timed out"), occurrences=3)
    assert not third.retry_allowed and third.human_needed and "suppressed" in third.recommendation
    assert not advise(classify("request timed out"), occurrences=1, attempts_so_far=2).retry_allowed


def test_strategies_never_weaken_security():
    assert not {a for a, _ in STRATEGIES.values()} & FORBIDDEN_ACTIONS
    for _, text in STRATEGIES.values():
        assert "disable" not in text.lower() or "do not" in text.lower()


def test_repeated_failure_report_from_experience(tmp_path):
    root, cfg, led = project(tmp_path)
    for i in range(3):
        add_task(led, f"f{i}", gates=None, review=None, status="failed", error=f"request timed out after {i}0s")
    sync(led, cfg)
    intel = FailureIntel(ExperienceStore.for_config(led, cfg))
    rep = intel.report()
    assert rep and rep[0]["category"] == "provider_timeout" and rep[0]["count"] == 3 and rep[0]["retry_suppressed"]
    adv = intel.advise("request timed out after 99s")
    assert adv.occurrences == 4 and not adv.retry_allowed
