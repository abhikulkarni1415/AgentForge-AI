"""Regression tests for the 12 findings of the independent M4 review (one test or more per finding)."""

from __future__ import annotations

import json

import pytest
from m4_fixtures import add_task, project
from test_m4_adaptive import seed

from agentforge import adaptive_routing as rt
from agentforge import capability_lifecycle as cl
from agentforge import governance as gov
from agentforge import scheduler as sch
from agentforge import skill_learning as sl
from agentforge.cli import main
from agentforge.evolution import REQUIRED, Evolution
from agentforge.experience import Experience, ExperienceStore, from_task, sync
from agentforge.experiments import ExperimentError, Experiments, clamp
from agentforge.failure import FailureIntel, fingerprint
from agentforge.m4 import adaptive_history
from agentforge.outcome import evaluate, evidence_from_ledger
from agentforge.policy_registry import PolicyRegistry
from agentforge.workflow import Workflow, builtin
from agentforge.workflow_learning import check_change

M4 = "\n[m2]\nenabled = true\n\n[m4]\nenabled = true\n"


@pytest.fixture
def env(tmp_path):
    root, cfg, led = project(tmp_path, M4)
    store = ExperienceStore.for_config(led, cfg)
    return root, cfg, led, store, PolicyRegistry(led, store.project)


def test_f1_unverified_tasks_are_not_failures(env):
    root, cfg, led, store, reg = env
    for i in range(3):
        add_task(led, f"r{i}", gates=None, review=None, status="completed", kind="research")
    sync(led, cfg)
    assert all(e.failure_fingerprint is None for e in store.list())
    assert FailureIntel(store).report() == []


def test_f2_cli_policy_create_then_owner_approves(env, tmp_path, monkeypatch, capsys):
    root, cfg, led, store, reg = env
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"type": "context_retrieval", "body": {"strategy": "graph"}, "source_evidence": ["e"],
                             "id": "r"}))  # fmt: skip
    monkeypatch.chdir(root)
    assert main(["policy", "create", str(f)]) == 0
    p = reg.get("r")
    reg.validate(p, "experiment", {"passed": True, "evidence": "x"})
    assert main(["policy", "approve", "r", "--yes"]) == 0
    assert reg.get("r").status == "approved"


def test_f3_review_and_validation_steps_cannot_be_weakened():
    old = builtin("feature")
    steps = [dict(s.__dict__) for s in old.steps]
    by = {s["id"]: s for s in steps}
    by["review"]["agent"] = "developer"
    by["gates"]["when"] = "not tests.ok"
    errs = check_change(old, Workflow.from_dict({"name": "feature", "version": "1.1.0", "steps": steps}))
    assert any("changes required step 'review'" in e for e in errs)
    assert any("conditional" in e for e in errs)
    steps2 = [dict(s.__dict__) for s in builtin("cross-repo-change").steps]
    for s in steps2:
        if s["id"] == "review":
            s["needs"] = []
    new2 = Workflow.from_dict({"name": "cross-repo-change", "version": "1.1.0", "steps": steps2})
    errs2 = check_change(builtin("cross-repo-change"), new2)
    assert any("drops dependencies" in e or "no longer waits" in e for e in errs2)


def test_f4_front_matter_injection_refused(env, tmp_path):
    root, cfg, led, store, reg = env
    ids = seed(store, 3, 0, skill="fix-bug")
    p = sl.SkillProposal("fix-bug", "1.1.0", ids, "fewer retries", "Reproduce first.", ["read"], "ok", "replay",
                         "restore", triggers=["fix bug\nstatus: active"])  # fmt: skip
    assert any("front-matter" in e for e in sl.check_proposal(p, store))
    with pytest.raises(ValueError):
        sl.manifest_text(p)
    p.triggers, p.changed_instructions = [], "---\nstatus: active\n---\nx"
    assert any("front-matter" in e for e in sl.check_proposal(p, store))


def test_f5_learning_off_stops_scheduler_and_modules(env, monkeypatch, capsys):
    root, cfg, led, store, reg = env
    from conftest import make_config

    cfg2, led2 = make_config(root, M4 + '\n[m4.schedule]\nenabled = true\njobs = ["review-experiences"]\n')
    gov.set_control(cfg2, "owner", learning=False)
    assert "learning" in sch.run_due(cfg2, led2)["skipped"]
    gov.set_control(cfg2, "owner", learning=True, module="evolution", module_on=False)
    monkeypatch.chdir(root)
    assert main(["evolve", "suggest"]) == 2
    assert main(["evolve", "list"]) == 0  # read-only still answers


def test_f6_reviewer_outage_is_not_a_failed_task(env):
    root, cfg, led, store, reg = env
    add_task(led, "t", review="failed")
    led.db.execute("UPDATE steps SET detail='reviewer error: timeout' WHERE task_id='t' AND name='review'")
    ev = evidence_from_ledger(led, "t")
    assert ev["review"] == "unavailable" and evaluate(ev).outcome == "successful_execution"


def test_f7_experiment_criteria_and_policy_link(env):
    root, cfg, led, store, reg = env
    assert clamp({"min_samples": 0, "min_delta": -1, "max_security_failures_delta": 5}) == {
        "min_samples": 5, "min_delta": 0.05, "max_security_failures_delta": 0}  # fmt: skip
    ids = seed(store, 6, 0, provider="b", task_class="code:normal")
    pol = reg.create("model_routing", {"use_experience": True}, ids, "nexora")
    ex = Experiments(led, store, reg)
    with pytest.raises(ExperimentError, match="contamination"):
        ex.create("model_routing", {"default": "a"}, {"default": "b"}, heldout_fraction=1.0, policy=pol.ref)
    with pytest.raises(ExperimentError):
        ex.create("context_retrieval", {}, {}, policy=pol.ref)
    other = ex.create("model_routing", {"default": "a"}, {"default": "b"}, heldout_fraction=1.0)
    ex.run(other["id"])
    with pytest.raises(ExperimentError, match="not run for policy"):
        ex.validation_for(other["id"], pol)
    with pytest.raises(ExperimentError):
        ex.approve_live("expt-missing", "owner")


def test_f8_policy_cannot_lower_min_samples(env):
    root, cfg, led, store, reg = env
    seed(store, 2, 0, provider="reviewer", task_class="code:normal")
    seed(store, 0, 2, provider="author", task_class="code:normal")
    p = reg.create("model_routing", {"use_experience": True, "min_samples": 0}, ["e"], "nexora")
    reg.submit(p, "nexora")
    reg.validate(p, "experiment", {"passed": True, "evidence": "x"})
    reg.approve(p, "owner")
    reg.activate(p, "owner")
    hist, note = adaptive_history(cfg, led, "fix the add function in calc.py and its test", ["author", "reviewer"])
    assert hist is None and "insufficient" in note


def test_f9_no_unproven_reordering_after_filtering(env):
    root, cfg, led, store, reg = env
    seed(store, 1, 19, provider="A", task_class="code:normal")
    seed(store, 12, 8, provider="B", task_class="code:normal")
    seed(store, 14, 6, provider="C", task_class="code:normal")
    rec = rt.recommend_provider(store, "code:normal", ["A", "B", "C"])
    assert rec["order"].index("B") < rec["order"].index("C")  # C never beat B directly
    hist, _ = rt.history_for_route(store, "code:normal", ["A", "B", "C"])
    remaining = sorted(["B", "C"], key=lambda n: -hist[(n, "code:normal")]["success"])
    assert remaining == ["B", "C"]


def test_f11_manual_failures_do_not_count(env):
    root, cfg, led, store, reg = env
    fp = fingerprint("rate_limit", "429")
    for i in range(5):
        store.put(Experience(project=store.project, source_key=f"m{i}", provenance="manual", outcome="failed",
                             failure_category="rate_limit", failure_fingerprint=fp))  # fmt: skip
    assert FailureIntel(store).occurrences(fp) == 0 and FailureIntel(store).report() == []


def test_f12_misc(env):
    root, cfg, led, store, reg = env
    evo = Evolution(led, store.project, reg)
    b = {k: "x" for k in REQUIRED} | {"evidence": ["e"], "required_tests": ["t"], "approvals": ["o"]}
    for comp in ("Security", "approvals", "Security_Policy", "credential-store"):
        assert evo.propose(b | {"components": [comp], "problem": comp}, "nexora").protected
    skill = next(k for k in cl.scan(cfg)["items"] if k.startswith("skill:")).split(":", 1)[1]
    cl.retire(cfg, "skill", skill, "owner")
    cl.rollback(cfg, "owner")
    with pytest.raises(cl.CapabilityError):
        cl.rollback(cfg, "owner")  # nothing left; the first rollback isn't repeated
    p = reg.create("context_retrieval", {"strategy": "graph"}, ["e"], "nexora")
    assert reg.history() and PolicyRegistry(led, "other").history() == []
    (cfg.state_dir / "m4").mkdir(parents=True, exist_ok=True)
    (cfg.state_dir / "m4" / "controls.json").write_text("[1, 2]")
    assert gov.controls(cfg)["learning"] is False
    a = store.put(Experience(project=store.project, source_key="x"))
    other = ExperienceStore(led, "other")
    other.put(Experience(project="other", source_key="y", id=a))
    assert store.get(a).source_key == "x"  # a caller-chosen id can't overwrite another project's row
    assert p.status == "draft"
    add_task(led, "t")
    assert from_task(led, cfg, "t").outcome == "verified_success"


def test_m4_cli_reports_unknown_ids_without_traceback(tmp_path, capsys):
    import argparse

    from agentforge import cli_m4

    def boom(args):
        raise cli_m4.sys.modules["agentforge.policy_registry"].PolicyError("no policy p-x in this project")

    import agentforge.policy_registry  # noqa: F401

    assert cli_m4._clean(boom)(argparse.Namespace()) == 1
    assert "error: no policy p-x in this project" in capsys.readouterr().err
