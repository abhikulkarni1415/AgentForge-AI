"""M2 Phase 7 and spec 10A: budget, compression, compaction, anti-thrashing, checkpoints. Synthetic events only."""

from __future__ import annotations

import json

import pytest

from agentforge.cli import main
from agentforge.context import (
    EvidenceStore,
    Item,
    bounded_read,
    compose,
    contributors,
    estimate_tokens,
    filter_log,
    model_limit,
    paginate,
)
from agentforge.ledger import Ledger
from agentforge.lifecycle import (
    CheckpointError,
    Lifecycle,
    Policy,
    load_checkpoint,
    make_checkpoint,
    resume_plan,
    save_checkpoint,
    validate_checkpoint,
)

LIMIT = 100_000


def drive(lc, utils, start=1, native_at=()):
    """Feed utilization values; perform Nexora compactions when asked. Returns the actions."""
    acts = []
    for i, u in enumerate(utils, start):
        native = [{"type": "compact_boundary", "pre_tokens": int(u * LIMIT), "turn": i}] if i in native_at else None
        a = lc.observe(i, None if u is None else int(u * LIMIT), LIMIT, "reported", native)
        if a["action"] == "checkpoint_and_compact":
            lc.record_compaction(i, int(u * LIMIT), a["target_tokens"], f"content-{i}")
            lc.validated(True, i)
        acts.append(a["action"])
    return acts


# --- Phase 7: budget and compression ---


def test_compose_keeps_protected_and_drops_low_priority_with_evidence(tmp_path):
    ev = EvidenceStore(tmp_path / "ev")
    items = [
        Item("objective", "Fix the add() bug"),
        Item("security", "Never push without approval."),
        Item("acceptance", "pytest passes"),
        Item("history", "old chat " * 400, ref="turns 1-9"),
        Item("snippet", "def add(a, b): return a - b", ref="src/calc.py:1-2"),
        Item("error", "AssertionError: 3 != -1"),
    ]
    out = compose(items, limit_tokens=200, output_reserve=20, evidence=ev)
    kinds = [k["kind"] for k in out.kept]
    assert {"security", "acceptance", "error", "objective", "snippet"} <= set(kinds)
    assert out.dropped[0]["kind"] == "history" and out.dropped[0]["evidence"].startswith("evidence:")
    assert ev.get(out.dropped[0]["evidence"]).startswith("old chat")
    assert not out.over_budget and out.provenance == "estimated"


def test_protected_items_never_cut_even_over_budget():
    out = compose([Item("constraint", "x " * 1000), Item("history", "y")], limit_tokens=50)
    assert out.over_budget and [k["kind"] for k in out.kept] == ["constraint"]


def test_dedupe_instructions_and_log_filter(tmp_path):
    rule = "Always run the tests before finishing."
    out = compose([Item("instructions", rule), Item("instructions", rule + "\n\nUse English.")], None)
    assert out.text.count(rule) == 1 and "Use English." in out.text
    log = "\n".join([f"ok {i}" for i in range(300)] + ["Traceback: boom", "ValueError: bad"] + ["tail"] * 5)
    short = filter_log(log, max_lines=40)
    assert "Traceback: boom" in short and "ValueError: bad" in short and "lines omitted" in short
    assert short.count("\n") < 60
    big = compose([Item("tool_output", log)], None, evidence=EvidenceStore(tmp_path / "e"))
    assert "[full output: evidence:" in big.text


def test_bounded_read_and_paginate(tmp_path):
    p = tmp_path / "f.txt"
    p.write_text("\n".join(f"line {i}" for i in range(1, 501)))
    r = bounded_read(p, start=10, max_lines=20)
    assert r["start"] == 10 and r["end"] == 29 and r["truncated"] and r["next"].endswith(":30")
    r = bounded_read(p, max_lines=500, max_bytes=100)
    assert r["end"] < 20
    text, pages = paginate("\n".join(map(str, range(250))), page=2, page_lines=100)
    assert pages == 3 and "page 2 of 3" in text


def test_limits_contributors_and_estimates():
    assert estimate_tokens("abcd" * 10) == 10
    assert model_limit(observed_window=200000) == (200000, "provider_reported")
    assert model_limit(adapter_kind="cli") == (None, "unknown")
    c = contributors([Item("snippet", "abcd")], adapter_kind="cli")
    assert c["snippet"]["est_tokens"] == 1 and c["agent_file_reads"]["est_tokens"] is None


# --- 10A: lifecycle ---


def test_normal_pressure_compact_and_hysteresis():
    lc = Lifecycle("s")
    acts = drive(lc, [0.2, 0.5, 0.76])
    assert acts == ["none", "none", "checkpoint_and_compact"]
    assert lc.state == "normal" and len(lc.compactions) == 1


def test_unknown_metrics_never_trigger():
    lc = Lifecycle("s")
    assert drive(lc, [None] * 10) == ["none"] * 10
    assert lc.status()["metric_provenance"] == "unknown"


def test_three_turn_three_cycle_thrashing_detected_and_bounded():
    """The owner incident: context back at the limit within three turns of each compaction, three times."""
    lc = Lifecycle("s", policy=Policy(cooldown_turns=1))
    cycle = [0.30, 0.55, 0.80]  # compaction drops to ~30%, refills to the limit in 3 turns
    acts = drive(lc, [0.80] + cycle * 12)
    first_recover = acts.index("recover")
    assert acts[:first_recover].count("checkpoint_and_compact") == 4  # 3 refill cycles of 3 turns
    assert lc.batch_factor < 1 and not lc.allow_oversized_reads
    assert "pause" in acts and lc.state == "paused"  # bounded: never an endless compact/retry loop
    pol = lc.policy
    assert acts.count("recover") == pol.max_recovery
    assert acts.count("checkpoint_and_compact") <= (pol.thrash_cycles + 1) * (pol.max_recovery + 1)
    after = drive(lc, [0.9, 0.9, 0.9], start=100)
    assert after == ["pause"] * 3


def test_cooldown_and_native_coordination_and_duplicate_events():
    lc = Lifecycle("s", ownership="provider")
    acts = drive(lc, [0.5, 0.8, 0.8], native_at=(2,))
    assert acts[1] == "none" and "cooldown" in lc.last_event.get("reason", "cooldown")
    ev = [{"id": "e1", "pre_tokens": 90000}]
    lc.observe(10, 30000, LIMIT, "reported", ev)
    lc.observe(11, 30000, LIMIT, "reported", ev)  # same event again
    assert sum(1 for c in lc.compactions if c["id"] == "e1") == 1
    assert lc.status()["native_compaction"] == "observed"


def test_provider_owned_context_recommends_fresh_session_only():
    lc = Lifecycle("s", ownership="provider")
    assert drive(lc, [0.2, 0.9])[1] == "recommend_fresh_session"


def test_auto_off_warns_and_rapid_refill_triggers_early():
    lc = Lifecycle("s", policy=Policy(auto=False))
    assert drive(lc, [0.9]) == ["warn"]
    lc2 = Lifecycle("s", policy=Policy(cooldown_turns=1))
    drive(lc2, [0.8])  # compaction at turn 1
    acts = drive(lc2, [0.10, 0.38, 0.66], start=2)
    assert acts[-1] == "checkpoint_and_compact"  # +28% per turn, below the high-water mark


def test_repeated_compaction_of_unchanged_content_is_skipped_and_failed_validation_recovers():
    lc = Lifecycle("s")
    lc.record_compaction(1, 100, 50, "same text")
    assert not lc.should_compact("same text") and lc.should_compact("other")
    assert lc.validated(False, 1)["action"] == "recover"


def test_policy_validation(tmp_path):
    from agentforge.config import DEFAULT_TOML, Config

    cfg = Config.parse(tmp_path, DEFAULT_TOML + "\n[context]\nhigh_water = 0.3\ntarget = 0.5\n")
    with pytest.raises(ValueError):
        Policy.from_config(cfg)
    cfg = Config.parse(
        tmp_path, DEFAULT_TOML + '\n[context]\nhigh_water = 0.8\n[context.models."claude/opus"]\nhigh_water = 0.7\n'
    )
    assert Policy.from_config(cfg, "claude/opus").high_water == 0.7


def test_lifecycle_persists(tmp_path):
    lc = Lifecycle("a/b", ownership="provider")
    drive(lc, [0.9])
    lc.save(tmp_path)
    again = Lifecycle.load(tmp_path, "a/b")
    assert again.ownership == "provider" and again.state == lc.state and again.turns


# --- checkpoints ---


def cp_fields(**kw):
    base = dict(
        objective="Ship M2",
        requirements=["stdlib only"],
        approvals=["owner approved Phase 7"],
        branch="feature/x",
        head="abc123",
        worktree="/w",
        changed_files=["src/a.py"],
        verified_facts=["tests pass"],
        hypotheses=["maybe slow on Windows"],
        failed_attempts=["approach A"],
        test_evidence=["pytest: 10 passed"],
        completed_steps=["s1"],
        pending_tasks=["s1", "s2"],
        next_step="write docs",
    )
    base.update(kw)
    return base


def test_checkpoint_atomic_versioned_validated_and_idempotent(tmp_path):
    led = Ledger(tmp_path / "l.db")
    cp = make_checkpoint("sess", **cp_fields())
    a = save_checkpoint(led, tmp_path, cp)
    b = save_checkpoint(led, tmp_path, make_checkpoint("sess", **cp_fields(next_step="tests")))
    assert (a["version"], b["version"]) == (1, 2)
    got, meta = load_checkpoint(led, "sess")
    assert meta["version"] == 2 and got["next_step"] == "tests"
    assert validate_checkpoint(got, meta, repo_head="abc123") == []
    stale = validate_checkpoint(got, meta, repo_head="def456")
    assert stale and stale[0].startswith("stale")
    tampered = dict(meta, body=meta["body"].replace("tests", "hack"))
    assert any("integrity" in i for i in validate_checkpoint(got, tampered))
    plan = resume_plan(led, got, meta)
    assert plan["status"] == "resumed" and plan["pending"] == ["s2"]
    assert "Hypotheses (not verified)" in plan["prompt"] and "Verified facts" in plan["prompt"]
    assert "owner approved Phase 7" in plan["prompt"]
    assert resume_plan(led, got, meta)["status"] == "already_resumed"


def test_failed_checkpoint_write_leaves_nothing_half_written(tmp_path):
    led = Ledger(tmp_path / "l.db")
    with pytest.raises(CheckpointError):
        save_checkpoint(led, tmp_path, make_checkpoint("s", **cp_fields()), fail_after_db=True)
    with pytest.raises(CheckpointError):
        load_checkpoint(led, "s")
    with pytest.raises(CheckpointError):
        make_checkpoint("s", objective="")
    with pytest.raises(CheckpointError):
        make_checkpoint("s", objective="x", bogus=1)


def test_cross_project_isolation(tmp_path):
    a, b = Ledger(tmp_path / "a.db"), Ledger(tmp_path / "b.db")
    save_checkpoint(a, tmp_path / "a", make_checkpoint("k", **cp_fields()))
    with pytest.raises(CheckpointError):
        load_checkpoint(b, "k")


def test_cli_context_flow(repo, tmp_path, capsys):
    r = str(repo)
    assert (
        main(["-C", r, "context", "compact", "--objective", "Fix add", "--approval", "owner ok", "--next", "run tests"])
        == 0
    )
    capsys.readouterr()
    assert main(["-C", r, "context", "resume"]) == 0
    out = capsys.readouterr().out
    assert "Objective: Fix add" in out and "owner ok" in out
    assert main(["-C", r, "context", "resume"]) == 0
    assert "already resumed" in capsys.readouterr().out
    assert main(["-C", r, "context", "auto", "off"]) == 0
    capsys.readouterr()
    assert main(["-C", r, "context", "status"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["auto"] is False and st["checkpoint"]["version"] == 1
    turns = [{"turn": i + 1, "used": int(u * 1000), "limit": 1000} for i, u in enumerate([0.8] + [0.3, 0.55, 0.8] * 12)]
    f = tmp_path / "turns.json"
    f.write_text(json.dumps(turns))
    assert main(["-C", r, "context", "simulate", str(f)]) == 0
    out = capsys.readouterr().out
    assert "recover" in out and "final state: paused" in out
