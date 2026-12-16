"""M4 functional evaluation (Phase 17). Offline and deterministic: synthetic ledger tasks, no provider calls.

Run: `agentforge m4-eval [--json] [--out report.md]`. Each check states what it demonstrates and passes or fails
on observed behaviour. The ledger tasks are synthetic and labelled as such: this shows that the mechanisms work
(record, evaluate, recommend, govern, roll back), not that Nexora is better at real tasks. No model, token or
quality improvement is claimed; that needs a comparable live evaluation (M5, with an approved budget).
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path


def _config(root: Path):
    from .config import DEFAULT_TOML, Config

    text = DEFAULT_TOML.replace(
        "[providers.claude]", '[providers.author]\ntype = "fake"\nenabled = true\nrole = "coding"\n\n[providers.claude]'
    )
    text = text.replace('coding = ["claude"]', 'coding = ["author", "second"]')
    text += (
        '\n[providers.second]\ntype = "fake"\nenabled = true\nrole = "coding"\n'
        '\n[routing_policy]\nallow_unattended = ["author", "second"]\n'
        "\n[m2]\nenabled = true\n\n[m4]\nenabled = true\n"
    )
    (root / ".agentforge").mkdir(parents=True, exist_ok=True)
    (root / ".agentforge" / "config.toml").write_text(text, encoding="utf-8")
    return Config.load(root)


def _task(led, tid, *, provider, ok, review=True, error="", task_class="code:normal", effort="medium"):
    from .spec import TaskSpec
    from .usage import Usage

    led.create_task(TaskSpec(id=tid, objective="fix the add function in src/calc.py", acceptance=["pytest -q"]))
    sid = led.start_step(tid, "author", 1, provider)
    led.finish_step(sid, "done" if not error else "failed", detail=error or None)
    led.record_usage(tid, sid, provider, Usage(120, 40), model="m1",
                     facts={"effort": effort, "task_class": task_class, "duration_s": 3.0})  # fmt: skip
    if not error:
        gid = led.start_step(tid, "gates", 1)
        led.record_gate(tid, gid, "tests", "pytest -q", 0 if ok else 1, "" if ok else "AssertionError", 0.2)
        led.finish_step(gid, "done" if ok else "failed")
        if ok and review:
            rid = led.start_step(tid, "review", 1, "reviewer")
            led.finish_step(rid, "done")
    led.update_task(tid, status="awaiting_approval" if ok and not error else "failed")


def run_eval(base: Path | None = None) -> dict:
    from . import adaptive_routing as rt
    from . import governance as gov
    from . import scheduler as sch
    from .adapters import build_adapters
    from .evolution import Evolution, EvolutionError
    from .experience import ExperienceStore, from_task, sync
    from .experiments import Experiments
    from .failure import FailureIntel
    from .ledger import Ledger
    from .m4 import adaptive_history, adaptive_plan
    from .policy_registry import PolicyError, PolicyRegistry
    from .routing_policy import route
    from .workflow import Workflow, builtin
    from .workflow_learning import check_change

    tmp = None
    if base is None:
        tmp = tempfile.TemporaryDirectory()
        base = Path(tmp.name)
    t0 = time.perf_counter()
    root = base / "proj"
    root.mkdir(parents=True, exist_ok=True)
    cfg = _config(root)
    led = Ledger(cfg.db_path)
    checks: dict[str, dict] = {}

    def check(name, ok, **detail):
        checks[name] = {"passed": bool(ok), **detail}

    try:
        store = ExperienceStore.for_config(led, cfg)
        # 1 experience after verified tasks; 2 success vs failure
        _task(led, "ok-1", provider="author", ok=True)
        _task(led, "bad-1", provider="author", ok=False)
        _task(led, "unrev-1", provider="author", ok=True, review=False)
        sync(led, cfg)
        o = {e.task_id: e.outcome for e in store.list()}
        check("experience_recorded", store.count() == 3, experiences=store.count())
        want = {"ok-1": "verified_success", "bad-1": "failed", "unrev-1": "successful_execution"}
        check("outcomes_distinguished", o == want, outcomes=o)
        # 3 repeated failures -> recovery advice
        for i in range(3):
            _task(led, f"to-{i}", provider="author", ok=False, error=f"request timed out after {30 + i}s")
        sync(led, cfg)
        rep = FailureIntel(store).report()
        top = rep[0] if rep else {}
        check("repeated_failure_advice", top.get("category") == "provider_timeout" and top.get("retry_suppressed"),
              report=top)  # fmt: skip
        # 4 model recommendation changes with verified evidence, only under an approved policy
        for i in range(12):
            _task(led, f"s-{i}", provider="second", ok=i < 11)
            _task(led, f"a-{i}", provider="author", ok=i < 3)
        sync(led, cfg)
        cands = ["author", "second"]
        reg = PolicyRegistry(led, store.project)
        req = "fix the add function in calc.py and update the test for it"
        hist0, note0 = adaptive_history(cfg, led, req, cands)
        rec = rt.recommend_provider(store, "code:normal", cands)
        pol = reg.create("model_routing", {"use_experience": True}, ["profiles:code:normal"], "nexora")
        reg.submit(pol, "nexora")
        ex = Experiments(led, store, reg)
        x = ex.create(
            "model_routing", {"default": "author"}, {"default": "second"}, heldout_fraction=1.0, policy=pol.ref
        )
        res = ex.run(x["id"])
        reg.validate(pol, "experiment", ex.validation_for(x["id"], pol))
        reg.approve(pol, "owner")
        reg.activate(pol, "owner")
        hist1, note1 = adaptive_history(cfg, led, req, cands)
        adapters = build_adapters(cfg)
        d0 = route(req, cfg, adapters, history=hist0)
        d1 = route(req, cfg, adapters, history=hist1)
        check("model_recommendation_changes", d0.provider == "author" and d1.provider == "second",
              before=d0.provider, after=d1.provider, shadow_note=note0, note=note1, order=rec["order"])  # fmt: skip
        check("candidate_policy_offline_eval", res["passed"] and res["heldout"] > 0,
              baseline=res["baseline"]["success_rate"], candidate=res["candidate"]["success_rate"])  # fmt: skip
        # 5 retrieval recommendation uses experience
        from .experience import Experience

        for i in range(6):
            store.put(Experience(project=store.project, source_key=f"r-graph-{i}", task_class="code:normal",
                                 retrieval_strategy="graph", outcome="verified_success", verification="verified",
                                 context_chars=2500))  # fmt: skip
        for i in range(6):
            store.put(Experience(project=store.project, source_key=f"r-hybrid-{i}", task_class="code:normal",
                                 retrieval_strategy="hybrid", outcome="verified_success" if i < 2 else "failed",
                                 verification="verified", context_chars=6000))  # fmt: skip
        plan = adaptive_plan(cfg, led, req, root, use_m3=False)
        retr = [r for r in plan["recommendations"] if r["module"] == "retrieval"]
        check("retrieval_recommendation", retr and "graph" in retr[0]["what"] and not retr[0]["applied"],
              recommendation=retr[0]["what"] if retr else None)  # fmt: skip
        # 6 workflow improvements are proposals, never silent
        old = builtin("bug-fix")
        new = Workflow.from_dict({"name": "bug-fix", "version": "1.1.0", "steps": [s.__dict__ for s in old.steps
                                                                                   if s.id != "review"]})  # fmt: skip
        errs = check_change(old, new)
        check("workflow_change_guarded", any("review" in e for e in errs), problems=errs)
        # 7 approved policies activate and roll back
        restored = reg.rollback("model_routing", "owner")
        hist2, _ = adaptive_history(cfg, led, req, cands)
        check("policy_rollback", restored is None and hist2 is None and reg.active("model_routing") is None)
        # 8 learning can be disabled
        gov.set_control(cfg, "owner", learning=False)
        check("learning_disable", adaptive_plan(cfg, led, req, root, use_m3=False)["experience"]["eligible"] == 0)
        gov.set_control(cfg, "owner", learning=True)
        # 9 constraints can't be bypassed
        refused = []
        for fn in (
            lambda: reg.create("model_routing", {"allow_paid": True}, ["x"], "nexora"),
            lambda: reg.approve(reg.create("model_routing", {"use_experience": True}, ["x"], "nexora"), "nexora"),
            lambda: store.add_feedback(store.list()[0].id, "tool", "accepted"),
        ):
            try:
                fn()
            except (PolicyError, ValueError):
                refused.append(True)
        evo = Evolution(led, store.project, reg)
        body = {k: "x" for k in ("problem", "change", "expected_benefit", "uncertainty", "security_impact",
                                 "compatibility_impact", "effort", "rollback_plan")}  # fmt: skip
        body |= {"evidence": ["e1"], "components": ["security_policy"], "required_tests": ["t"], "approvals": ["o"]}
        prop = evo.propose(body, "nexora")
        try:
            evo.advance(prop.id, "owner_approval", "nexora")
        except EvolutionError:
            refused.append(True)
        check("constraints_not_bypassable", len(refused) == 4, refused=len(refused))
        # 10 scheduled learning opt-in
        check("schedule_opt_in", "disabled" in str(sch.run_due(cfg, led).get("skipped")))
        # 11 M1/M2/M3 still work: the M2 route without M4 history is unchanged
        check("stable_fallback", route(req, cfg, adapters).provider == "author")
        # 12 experience record is reproducible from the ledger
        again = from_task(led, cfg, "ok-1")
        check("ledger_source_of_truth", store.usage(again).input_tokens == led.task_usage("ok-1").input_tokens)
    finally:
        led.close()
        if tmp is not None:
            tmp.cleanup()
    passed = sum(1 for c in checks.values() if c["passed"])
    return {
        "summary": {"passed": passed, "total": len(checks), "data": "synthetic ledger tasks (labelled)"},
        "passed": passed,
        "total": len(checks),
        "checks": checks,
        "resources": {
            "wall_s": round(time.perf_counter() - t0, 3),
            "provider_calls": 0,
            "tokens": "unavailable (no model was called)",
        },
        "limits": [
            "Synthetic tasks show mechanisms, not real-world improvement.",
            "No token, latency or quality gain is claimed; that needs a comparable live evaluation.",
        ],
    }


def to_markdown(res: dict) -> str:
    out = ["# M4 functional evaluation (offline, deterministic, synthetic data)", "", "## Summary", ""]
    out += [f"- {k}: {v}" for k, v in res["summary"].items()]
    out += ["", "## Checks", "", "| Check | Result | Detail |", "|---|---|---|"]
    for name, c in res["checks"].items():
        detail = json.dumps({k: v for k, v in c.items() if k != "passed"}, sort_keys=True, default=str)[:300]
        out.append(f"| {name} | {'pass' if c['passed'] else 'FAIL'} | `{detail}` |")
    out += ["", "## Resources", ""] + [f"- {k}: {v}" for k, v in res["resources"].items()]
    out += ["", "## Limits", ""] + [f"- {x}" for x in res["limits"]]
    return "\n".join(out) + "\n"
