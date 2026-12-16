"""M4 Phases 9, 10, 12-15: evolution lifecycle, experiments, capability lifecycle, scheduler, governance, pipeline
and CLI. Phase 16 adversarial scenarios are in test_m4_security.py. Fake providers only; no live calls."""

from __future__ import annotations

import json
import time

import pytest
from m4_fixtures import add_task, project
from test_m4_adaptive import seed

from agentforge import capability_lifecycle as cl
from agentforge import governance as gov
from agentforge import scheduler as sch
from agentforge.adapters import build_adapters
from agentforge.cli import main
from agentforge.evolution import REQUIRED, STAGES, Evolution, EvolutionError, suggest
from agentforge.experience import ExperienceStore, sync
from agentforge.experiments import ExperimentError, Experiments, split
from agentforge.m4 import adaptive_history, adaptive_plan, features4
from agentforge.pipeline import Pipeline
from agentforge.policy_registry import PolicyRegistry

M4 = "\n[m2]\nenabled = true\n\n[m4]\nenabled = true\n"


def body(**kw):
    b = {k: "x" for k in REQUIRED}
    b |= {"evidence": ["exp-1"], "components": ["retrieval"], "required_tests": ["t"], "approvals": ["owner"]}
    return b | kw


@pytest.fixture
def env(tmp_path):
    root, cfg, led = project(tmp_path, M4)
    store = ExperienceStore.for_config(led, cfg)
    reg = PolicyRegistry(led, store.project)
    return root, cfg, led, store, reg


# ---------------------------------------------------------------- Phase 9 evolution
def test_full_lifecycle_needs_every_stage_and_owner(env):
    root, cfg, led, store, reg = env
    evo = Evolution(led, store.project, reg)
    with pytest.raises(EvolutionError):
        evo.propose({"problem": "x"}, "nexora")
    p = evo.propose(body(), "nexora")
    assert [r["stage"] for r in p.records] == list(STAGES[:4])
    with pytest.raises(EvolutionError):
        evo.advance(p.id, "candidate", "owner")  # can't skip owner approval
    for actor in ("nexora", "candidate", "scheduler"):
        with pytest.raises(EvolutionError):
            evo.advance(p.id, "owner_approval", actor)
    evo.advance(p.id, "owner_approval", "owner")
    with pytest.raises(EvolutionError):
        evo.advance(p.id, "candidate", "nexora")  # isolation must be recorded
    evo.advance(p.id, "candidate", "nexora", {"isolation": "worktree .agentforge/worktrees/prop"})
    evo.advance(p.id, "implement", "nexora", {"commit": "abc"})
    with pytest.raises(EvolutionError):
        evo.advance(p.id, "targeted_tests", "nexora", {"passed": False, "evidence": "run"})
    evo.advance(p.id, "targeted_tests", "nexora", {"passed": True, "evidence": "pytest 12 passed"})
    evo.advance(p.id, "regression_security", "nexora", {"passed": True, "evidence": "full suite"})
    for data in ({"reviewer": "nexora", "verdict": "approve"}, {"reviewer": "codex", "verdict": "request_changes"}):
        with pytest.raises(EvolutionError):
            evo.advance(p.id, "independent_review", "owner", data)
    with pytest.raises(EvolutionError):
        evo.advance(p.id, "independent_review", "nexora", {"reviewer": "codex", "verdict": "approve"})
    evo.advance(p.id, "independent_review", "owner", {"reviewer": "codex", "verdict": "approve"})
    evo.advance(p.id, "compare", "nexora", {"passed": True, "evidence": "expt-1"})
    with pytest.raises(EvolutionError):
        evo.advance(p.id, "final_approval", "nexora")
    evo.advance(p.id, "final_approval", "owner")
    p = evo.advance(p.id, "activate", "owner")
    assert p.state == "active"
    evo.advance(p.id, "monitor", "nexora")
    assert evo.advance(p.id, "rollback", "owner").state == "rolled_back"


def test_protected_areas_need_security_review_and_loops_are_bounded(env):
    root, cfg, led, store, reg = env
    evo = Evolution(led, store.project, reg)
    p = evo.propose(body(components=["approval"]), "nexora")
    assert p.protected
    evo.advance(p.id, "owner_approval", "owner")
    evo.advance(p.id, "candidate", "nexora", {"isolation": "wt"})
    with pytest.raises(EvolutionError):
        evo.advance(p.id, "implement", "nexora")
    with pytest.raises(EvolutionError):
        evo.security_review(p.id, "nexora", True)
    evo.security_review(p.id, "owner", True)
    evo.advance(p.id, "implement", "nexora")
    with pytest.raises(EvolutionError):
        evo.propose(body(components=["approval"]), "nexora")  # same problem already open
    q = evo.propose(body(problem="other"), "nexora")
    evo.reject(q.id, "owner")
    with pytest.raises(EvolutionError):
        evo.propose(body(problem="other"), "nexora")  # cooldown
    for i in range(8):
        evo.propose(body(problem=f"p{i}"), "nexora")
    with pytest.raises(EvolutionError, match="daily"):
        evo.propose(body(problem="p-last"), "nexora")


def test_suggestions_come_from_repeated_failures(env):
    root, cfg, led, store, reg = env
    for i in range(3):
        add_task(led, f"f{i}", gates=None, review=None, status="failed", error=f"stale graph node {i}")
    sync(led, cfg)
    s = suggest(store)
    assert s and s[0]["components"] == ["graph"] and set(REQUIRED) <= set(s[0])


# ---------------------------------------------------------------- Phase 10 experiments
def test_split_is_deterministic_and_contamination_refused(env):
    root, cfg, led, store, reg = env
    ids = seed(store, 10, 10, provider="a", task_class="code:normal")
    assert split(ids, "s") == split(ids, "s")
    ex = Experiments(led, store, reg)
    with pytest.raises(ExperimentError, match="contamination"):
        ex.create("model_routing", {"default": "a"}, {"default": "b"}, heldout_fraction=1.0, candidate_sources=ids)


def test_small_sample_is_not_enough_and_live_needs_approval(env):
    root, cfg, led, store, reg = env
    seed(store, 3, 0, provider="b", task_class="code:normal")
    seed(store, 1, 2, provider="a", task_class="code:normal")
    ex = Experiments(led, store, reg)
    x = ex.create("model_routing", {"default": "a"}, {"default": "b"}, heldout_fraction=1.0)
    r = ex.run(x["id"])
    assert not r["passed"] and "insufficient" in r["reasons"][0]
    assert r["baseline"]["unknown"] == 3  # unmatched choices are unknown, not imputed
    live = ex.create("model_routing", {"default": "a"}, {"default": "b"}, mode="live")
    with pytest.raises(ExperimentError, match="approval"):
        ex.run(live["id"])
    with pytest.raises(ExperimentError):
        ex.approve_live(live["id"], "nexora")
    shadow = ex.shadow("model_routing", {"default": "b"}, store.list()[0])
    assert shadow["applied"] is False


def test_benchmark_ids_stay_out_of_learning_split(env):
    root, cfg, led, store, reg = env
    ids = seed(store, 6, 0, provider="a", task_class="code:normal")
    ex = Experiments(led, store, reg)
    x = ex.create("model_routing", {"default": "a"}, {"default": "a"}, heldout_fraction=0.0, benchmark_ids=ids[:2])
    assert set(ids[:2]) <= set(x["heldout"]) and not set(ids[:2]) & set(x["dataset"])


# ---------------------------------------------------------------- Phase 12 capabilities
def test_capability_scan_diff_and_owner_only_changes(env):
    root, cfg, led, store, reg = env
    snap = cl.scan(cfg)
    assert any(k.startswith("skill:") for k in snap["items"]) and any(k.startswith("plugin:") for k in snap["items"])
    first = cl.diff(None, snap)
    assert first and not any(c["needs_owner_approval"] for c in first)  # first baseline is informational
    with pytest.raises(cl.CapabilityError):
        cl.accept(cfg, snap, "nexora")
    cl.accept(cfg, snap, "owner")
    snap2 = json.loads(json.dumps(snap))
    sk = next(k for k in snap2["items"] if k.startswith("skill:"))
    snap2["items"][sk]["permissions"] = [*snap2["items"][sk]["permissions"], "web"]
    snap2["items"][sk]["version"] = "2.0.0"
    snap2["items"]["connector:new"] = {"kind": "connector", "id": "new", "version": "1", "permissions": ["read"]}
    ch = {c["change"]: c for c in cl.diff(cl.baseline(cfg), snap2)}
    assert ch["permissions_added"]["needs_owner_approval"] and ch["version_changed"]["needs_owner_approval"]
    assert ch["added"]["needs_owner_approval"]
    name = sk.split(":", 1)[1]
    with pytest.raises(cl.CapabilityError):
        cl.retire(cfg, "skill", name, "scheduler")
    cl.retire(cfg, "skill", name, "owner")
    assert cl.scan(cfg)["items"][sk]["status"] == "deprecated"
    cl.rollback(cfg, "owner")
    assert cl.scan(cfg)["items"][sk]["status"] == "active"
    with pytest.raises(cl.CapabilityError):
        cl.activate(cfg, "plugin", "research", "owner")


# ---------------------------------------------------------------- Phase 13 scheduler
def _sched(root, extra):
    from conftest import make_config

    return make_config(root, M4 + "\n[m4.schedule]\n" + extra)


def test_scheduler_disabled_by_default(env):
    root, cfg, led, store, reg = env
    assert "disabled" in sch.run_due(cfg, led)["skipped"]


def test_scheduler_runs_due_jobs_with_audit_lock_and_limits(env):
    root, *_ = env
    cfg, led = _sched(root, 'enabled = true\njobs = ["review-experiences", "failure-scan", "nope"]\n'
                            "max_runs_per_day = 2\n")  # fmt: skip
    add_task(led, "t1")
    r = sch.run_due(cfg, led)
    assert r["ran"] == ["review-experiences", "failure-scan"] and r["failed"] == ["nope"]
    assert sch.run_due(cfg, led)["not_due"] == ["review-experiences", "failure-scan"]
    assert "daily" in sch.run_due(cfg, led)["skipped"]
    events = [a["event"] for a in sch.audit(cfg)]
    assert "job_done" in events and "unknown_job" in events and "daily_limit" in events


def test_scheduler_duplicate_run_cancel_and_failure(env):
    root, *_ = env
    cfg, led = _sched(root, 'enabled = true\njobs = ["a", "b"]\nmax_seconds = 60\n')
    lock = cfg.state_dir / "m4" / "schedule.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("1")
    assert "in progress" in sch.run_due(cfg, led, jobs={"a": lambda c: 1, "b": lambda c: 2})["skipped"]
    old = time.time() - 1000
    import os

    os.utime(lock, (old, old))

    def cancel_then(ctx):
        sch.cancel(cfg)
        return "a"

    r = sch.run_due(cfg, led, jobs={"a": cancel_then, "b": lambda c: 1 / 0})
    assert r["ran"] == ["a"] and r.get("cancelled") and not lock.exists()
    r2 = sch.run_due(cfg, led, now=time.time() + 90000, jobs={"a": lambda c: 1, "b": lambda c: 1 / 0})
    assert r2["failed"] == ["b"] and r2["ran"] == ["a"]


def test_scheduled_jobs_cannot_approve(env):
    root, cfg, led, store, reg = env
    p = reg.create("context_retrieval", {"strategy": "graph"}, ["e"], "scheduler")
    reg.submit(p, "scheduler")
    reg.validate(p, "experiment", {"passed": True, "evidence": "x"})
    with pytest.raises(ValueError):
        reg.approve(p, sch.ACTOR)


# ---------------------------------------------------------------- Phase 14 governance
def test_controls_owner_only_and_module_switches(env):
    root, cfg, led, store, reg = env
    assert gov.controls(cfg)["learning"] is True  # [m4] enabled
    with pytest.raises(gov.GovernanceError):
        gov.set_control(cfg, "nexora", learning=False)
    gov.set_control(cfg, "owner", module="routing", module_on=False)
    assert not gov.module_on(cfg, "routing") and gov.module_on(cfg, "retrieval")
    gov.set_control(cfg, "owner", learning=False)
    assert not gov.module_on(cfg, "retrieval")
    (cfg.state_dir / "m4" / "controls.json").write_text("{broken")
    assert gov.controls(cfg)["learning"] is False  # fails safe


def test_untrusted_or_isolated_input_is_not_learned():
    assert gov.trusted_input("tool")[0] is False
    assert gov.trusted_input("connector", 10)[0] is False
    assert gov.trusted_input("owner")[0] is False  # a single request isn't a preference
    assert gov.trusted_input("owner", explicit=True)[0] is True


def test_recommendation_explains_itself(env):
    root, cfg, led, store, reg = env
    r = gov.Recommendation("use graph retrieval", "better verified record", ["e1"], "n=6", None, None, "fewer misses",
                           ["owner"], ["hybrid"], module="retrieval")  # fmt: skip
    text = r.render()
    for word in ("why", "evidence", "uncertainty", "approvals", "alternatives", "shadow"):
        assert word in text


# ---------------------------------------------------------------- Phase 15 pipeline
def test_light_path_and_off_by_default(tmp_path):
    root, cfg, led = project(tmp_path)
    assert not features4(cfg)["enabled"]
    assert adaptive_history(cfg, led, "fix calc.py", ["author"]) == (None, None)
    plan = adaptive_plan(cfg, led, "hi", use_m3=False)
    assert plan["path"] == "light" and "experience" not in plan


def test_adaptive_plan_explains_shadow_recommendations(env):
    root, cfg, led, store, reg = env
    seed(store, 10, 0, workflow="bug-fix", task_class="code:normal")
    plan = adaptive_plan(cfg, led, "fix the add function in calc.py and update the test for it", root, use_m3=False)
    assert plan["path"] == "full" and plan["experience"]["eligible"] == 10
    wf = [r for r in plan["recommendations"] if r["module"] == "workflow"][0]
    assert "bug-fix" in wf["what"] and wf["applied"] is False and wf["required_approvals"]
    assert any("learn record" in n for n in plan["next"])


def test_ask_pipeline_uses_adaptive_routing_only_with_active_policy(tmp_path):
    root, cfg, led = project(tmp_path, M4 + '\n[routing_policy]\nallow_unattended = ["author", "reviewer"]\n')
    cfg.routing.update(plan=["author", "reviewer"], summaries=["author", "reviewer"], coding=["author"])
    store = ExperienceStore.for_config(led, cfg)
    req = "explain how the add function in calc.py works and what calls it"
    from agentforge.routing_policy import signals

    sig = signals(req)
    tc = f"{sig.intent}:{sig.complexity}"
    seed(store, 19, 1, provider="reviewer", task_class=tc)
    seed(store, 2, 18, provider="author", task_class=tc)
    pipe = Pipeline(cfg, build_adapters(cfg), led, root)
    rep = pipe.ask(req)
    assert rep.provider == "author" and any("no active owner-approved policy" in x for x in rep.route)
    reg = PolicyRegistry(led, store.project)
    p = reg.create("model_routing", {"use_experience": True}, ["profiles"], "nexora")
    reg.submit(p, "nexora")
    reg.validate(p, "experiment", {"passed": True, "evidence": "expt"})
    reg.approve(p, "owner")
    reg.activate(p, "owner")
    rep2 = pipe.ask(req)
    assert rep2.provider == "reviewer" and any("adaptive routing (pol-" in x for x in rep2.route)
    rep3 = pipe.ask(req, provider="author")
    assert rep3.provider == "author"  # explicit choice wins


# ---------------------------------------------------------------- CLI
def test_cli_surface(env, capsys, monkeypatch):
    root, cfg, led, store, reg = env
    add_task(led, "t1")
    monkeypatch.chdir(root)
    assert main(["learn", "status"]) == 0
    assert main(["learn", "sync"]) == 0
    assert '"added": 1' in capsys.readouterr().out
    assert main(["outcome", "t1"]) == 0 and "verified_success" in capsys.readouterr().out
    assert main(["failures", "HTTP 429 too many requests"]) == 0 and "rate_limit" in capsys.readouterr().out
    assert main(["recommend", "routing", "--candidates", "author,reviewer"]) == 0
    assert "insufficient" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["learn", "disable"])  # owner action without --yes
    assert main(["learn", "disable", "--yes"]) == 0
    assert main(["schedule", "status"]) == 0
    assert main(["capabilities", "diff"]) == 0
    assert main(["adapt", "--no-m3", "hi"]) == 0 and '"light"' in capsys.readouterr().out.split("path")[1][:20]
    assert main(["m4-eval"]) == 0
    assert "| pass |" in capsys.readouterr().out
