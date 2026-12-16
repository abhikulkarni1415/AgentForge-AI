"""M4 commands: experience learning, outcomes, failure intelligence, recommendations, policies, experiments,
controlled evolution, capability lifecycle, scheduled learning, owner controls and the adaptive plan.

None of these commands calls a model provider. Commands that approve, activate, roll back or change controls act
as the `owner` and need `--yes`, so a script or an agent can't do it by accident; the engine itself never uses the
owner actor.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .config import Config

OWNER = "owner"


def _root(args) -> Path:
    return Path(getattr(args, "project", None) or os.getcwd()).resolve()


def _out(obj) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True, default=str))


def _ctx(args):
    from .experience import ExperienceStore
    from .ledger import Ledger

    cfg = Config.load(_root(args))
    led = Ledger(cfg.db_path)
    return cfg, led, ExperienceStore.for_config(led, cfg)


def _owner(args) -> str:
    if not getattr(args, "yes", False):
        print("this is an owner action: re-run with --yes to confirm", file=sys.stderr)
        raise SystemExit(2)
    return OWNER


READ_ONLY = {"list", "show", "history", "status", "audit", "scan", "diff", "health"}


def _module(cfg, name: str, action: str) -> bool:
    """A switched-off module (or learning off) still answers read-only actions, nothing else."""
    from .governance import module_on

    if action in READ_ONLY or module_on(cfg, name):
        return True
    print(f"the {name} module is off (learning disabled or `learn module {name} off`)", file=sys.stderr)
    return False


def _done(led, obj) -> int:
    _out(obj)
    led.close()
    return 0


def cmd_learn(args) -> int:
    from . import governance as gov
    from .experience import from_task, sync

    cfg, led, store = _ctx(args)
    a = args.action
    if a == "status":
        return _done(led, {"controls": gov.controls(cfg), "experiences": store.count(), "project": store.project})
    if a in ("enable", "disable", "freeze", "unfreeze"):
        kw = {"learning": a == "enable"} if a in ("enable", "disable") else {"frozen": a == "freeze"}
        res = gov.set_control(cfg, _owner(args), **kw)
        if a in ("freeze", "unfreeze"):
            from .policy_registry import PolicyRegistry

            PolicyRegistry(led, store.project).freeze(OWNER, a == "freeze")
        return _done(led, res)
    if a == "module":
        name, state = (args.args + ["", ""])[:2]
        return _done(led, gov.set_control(cfg, _owner(args), module=name, module_on=state == "on"))
    if not gov.controls(cfg)["learning"] and a in ("sync", "record"):
        print("learning is off: `agentforge learn enable --yes` (or [m4] enabled = true)", file=sys.stderr)
        led.close()
        return 2
    if a == "sync":
        return _done(led, sync(led, cfg))
    if a == "record":
        eid = store.put(from_task(led, cfg, args.args[0]))
        return _done(led, store.get(eid).to_dict())
    if a == "list":
        return _done(led, [
            {k: e.to_dict()[k] for k in ("id", "task_id", "task_class", "provider", "outcome", "verification")}
            for e in store.list(limit=args.limit)
        ])  # fmt: skip
    if a == "show":
        e = store.get(args.args[0])
        return _done(led, e.to_dict() | {"usage": store.usage(e).to_dict(), "feedback": store.feedback(e.id)})
    if a == "feedback":
        eid, value = args.args[:2]
        return _done(led, {"feedback_id": store.add_feedback(eid, _owner(args), value, " ".join(args.args[2:]))})
    if a == "correct":
        fid, value = args.args[:2]
        return _done(led, {"feedback_id": store.correct_feedback(int(fid), _owner(args), value)})
    if a == "delete":
        _owner(args)
        return _done(led, {"deleted": store.delete(args.args[0])})
    if a == "export":
        return _done(led, {"exported": len(store.export(Path(args.args[0]))["experiences"]), "path": args.args[0]})
    led.close()
    return 2


def cmd_outcome(args) -> int:
    from .outcome import evaluate, evidence_from_ledger

    cfg, led, _ = _ctx(args)
    ev = evidence_from_ledger(led, args.task)
    v = evaluate(ev)
    return _done(led, {"task": args.task, "outcome": v.outcome, "verified": v.verified, "reasons": v.reasons,
                       "evidence": ev})  # fmt: skip


def cmd_failures(args) -> int:
    from .failure import FailureIntel

    cfg, led, store = _ctx(args)
    intel = FailureIntel(store)
    if args.text:
        a = intel.advise(" ".join(args.text))
        return _done(led, a.__dict__)
    return _done(led, intel.report(args.min_count))


def cmd_recommend(args) -> int:
    from . import adaptive_retrieval as ar
    from . import adaptive_routing as rt
    from . import skill_learning as sl
    from . import workflow_learning as wl

    cfg, led, store = _ctx(args)
    tc = args.task_class
    k = args.kind
    if not _module(cfg, {"profiles": "routing"}.get(k, k), "recommend"):
        led.close()
        return 2
    if k == "routing":
        cands = args.candidates.split(",") if args.candidates else cfg.routing.get("coding", [])
        res = rt.recommend_provider(store, tc, cands)
        if res["order"]:
            res["effort"] = rt.recommend_effort(store, tc, res["order"][0])
    elif k == "profiles":
        res = rt.profiles(store)
    elif k == "retrieval":
        res = {
            "strategy": ar.recommend_strategy(store, tc),
            "budget": ar.recommend_budget(store, tc),
            "signals": ar.context_signals(store, tc),
            "template": ar.template(tc, store),
        }
    elif k == "workflow":
        res = {"selection": wl.recommend_workflow(store, tc), "improvements": wl.recommendations(cfg.state_dir)}
    else:
        res = {"effectiveness": sl.effectiveness(store), "patterns": sl.recurring_patterns(store)}
    return _done(led, res)


def cmd_policy(args) -> int:
    from .policy_registry import PolicyRegistry

    cfg, led, store = _ctx(args)
    reg = PolicyRegistry(led, store.project)
    a = args.action
    if a == "list":
        return _done(led, [p.to_dict() for p in reg.list(args.type)])
    if a == "history":
        return _done(led, reg.history(args.args[0] if args.args else None))
    if a == "create":
        data = json.loads(Path(args.args[0]).read_text(encoding="utf-8"))
        # drafted from the owner's file; the author is recorded apart from the approving owner
        p = reg.create(data["type"], data["body"], data["source_evidence"], "owner-draft", data.get("id"))
        return _done(led, reg.submit(p, "owner-draft").to_dict())
    if a == "show":
        return _done(led, reg.ref(args.args[0]).to_dict())
    if a == "validate":
        from .experiments import Experiments

        p = reg.ref(args.args[0])
        res = Experiments(led, store, reg).validation_for(args.args[1], p)
        return _done(led, reg.validate(p, "experiment", res).to_dict())
    if a == "rollback":
        r = reg.rollback(args.args[0], _owner(args))
        return _done(led, {"restored": r.ref if r else None, "fallback": r is None})
    p = reg.ref(args.args[0])
    actor = _owner(args) if a in ("approve", "activate", "retire", "reject") else OWNER
    fn = {"approve": reg.approve, "activate": reg.activate, "retire": reg.retire, "reject": reg.reject}
    if a == "suspend":
        return _done(led, reg.suspend(p, actor, "owner request").to_dict())
    return _done(led, fn[a](p, actor).to_dict())


def cmd_experiment(args) -> int:
    from .experiments import Experiments
    from .policy_registry import PolicyRegistry

    cfg, led, store = _ctx(args)
    if not _module(cfg, "experiments", args.action):
        led.close()
        return 2
    ex = Experiments(led, store, PolicyRegistry(led, store.project))
    if args.action == "create":
        data = json.loads(Path(args.args[0]).read_text(encoding="utf-8"))
        x = ex.create(
            data["kind"],
            data["baseline"],
            data["candidate"],
            mode=data.get("mode", "offline"),
            criteria=data.get("criteria"),
            candidate_sources=data.get("candidate_sources"),
            policy=data.get("policy"),
        )
        return _done(led, {k: x[k] for k in ("id", "kind", "mode", "criteria")} | {"heldout": len(x["heldout"])})
    if args.action == "run":
        return _done(led, ex.run(args.args[0]))
    if args.action == "approve-live":
        ex.approve_live(args.args[0], _owner(args))
        return _done(led, {"live_approved": args.args[0]})
    if args.action == "show":
        return _done(led, ex.get(args.args[0]))
    return _done(led, [{k: x[k] for k in ("id", "kind", "mode", "status")} for x in ex.list()])


def cmd_evolve(args) -> int:
    from .evolution import Evolution, suggest
    from .policy_registry import PolicyRegistry

    cfg, led, store = _ctx(args)
    if not _module(cfg, "evolution", args.action):
        led.close()
        return 2
    ev = Evolution(led, store.project, PolicyRegistry(led, store.project))
    a = args.action
    if a == "suggest":
        return _done(led, suggest(store))
    if a == "list":
        return _done(led, [p.to_dict() for p in ev.list()])
    if a == "show":
        return _done(led, ev.get(args.args[0]).to_dict())
    if a == "propose":
        body = json.loads(Path(args.args[0]).read_text(encoding="utf-8"))
        return _done(led, ev.propose(body, "nexora").to_dict())
    if a == "reject":
        return _done(led, ev.reject(args.args[0], _owner(args)).to_dict())
    if a == "security-review":
        pid, verdict = args.args[:2]
        return _done(led, ev.security_review(pid, _owner(args), verdict == "approve").to_dict())
    if a == "advance":
        pid, stage = args.args[:2]
        data = json.loads(args.data) if args.data else {}
        from .evolution import OWNER_STAGES

        actor = _owner(args) if stage in OWNER_STAGES else (args.actor or OWNER)
        return _done(led, ev.advance(pid, stage, actor, data).to_dict())
    led.close()
    return 2


def cmd_capabilities(args) -> int:
    from . import capability_lifecycle as cl

    cfg = Config.load(_root(args))
    a = args.action
    if not _module(cfg, "capabilities", a):
        return 2
    if a == "scan":
        _out(cl.scan(cfg))
    elif a == "diff":
        _out(cl.diff(cl.baseline(cfg), cl.scan(cfg)))
    elif a == "accept":
        _out({"baseline": str(cl.accept(cfg, cl.scan(cfg), _owner(args)))})
    elif a == "health":
        _out(cl.health(cfg))
    elif a == "history":
        _out(cl.history(cfg))
    elif a in ("activate", "retire"):
        kind, ident = args.args[:2]
        _out((cl.activate if a == "activate" else cl.retire)(cfg, kind, ident, _owner(args)))
    elif a == "rollback":
        _out(cl.rollback(cfg, _owner(args)))
    return 0


def cmd_schedule(args) -> int:
    from . import scheduler as sch
    from .ledger import Ledger

    cfg = Config.load(_root(args))
    if args.action == "status":
        _out(sch.status(cfg))
    elif args.action == "audit":
        _out(sch.audit(cfg))
    elif args.action == "cancel":
        sch.cancel(cfg)
        _out({"cancel": "requested"})
    else:
        led = Ledger(cfg.db_path)
        try:
            _out(sch.run_due(cfg, led))
        finally:
            led.close()
    return 0


def cmd_adapt(args) -> int:
    from .m4 import adaptive_plan

    cfg, led, _ = _ctx(args)
    req = sys.stdin.read() if args.request == ["-"] else " ".join(args.request)
    return _done(led, adaptive_plan(cfg, led, req, _root(args), use_m3=not args.no_m3))


def cmd_m4_eval(args) -> int:
    from .m4_eval import run_eval, to_markdown

    res = run_eval()
    if args.out:
        Path(args.out).write_text(to_markdown(res), encoding="utf-8")
    _out(res) if args.json else print(to_markdown(res))
    return 0 if res["passed"] == res["total"] else 1


def _clean(fn):
    """Report the engine's refusals (unknown id, wrong stage, not allowed) as one line instead of a traceback."""

    def run(args) -> int:
        try:
            return fn(args)
        except (ValueError, PermissionError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    return run


def register(sub) -> None:
    def p(name, help_, fn, actions=None):
        x = sub.add_parser(name, help=help_)
        if actions:
            x.add_argument("action", choices=actions)
            x.add_argument("args", nargs="*")
        x.add_argument("--yes", action="store_true", help="confirm an owner action")
        x.set_defaults(fn=_clean(fn))
        return x

    le = p("learn", "experience learning: status, sync, record, list, show, feedback, correct, delete, export, "
           "enable, disable, freeze, unfreeze, module", cmd_learn,
           ["status", "sync", "record", "list", "show", "feedback", "correct", "delete", "export", "enable",
            "disable", "freeze", "unfreeze", "module"])  # fmt: skip
    le.add_argument("--limit", type=int, default=50)
    oc = p("outcome", "verified outcome of one ledger task", cmd_outcome)
    oc.add_argument("task")
    fa = p("failures", "repeated failures and recovery advice (pass error text to classify it)", cmd_failures)
    fa.add_argument("text", nargs="*")
    fa.add_argument("--min-count", type=int, default=2)
    rc = p("recommend", "adaptive recommendations from verified experience (shadow; nothing is applied)", cmd_recommend)
    rc.add_argument("kind", choices=["routing", "profiles", "retrieval", "workflow", "skills"])
    rc.add_argument("--task-class", default="code:normal")
    rc.add_argument("--candidates")
    po = p("policy", "adaptive policy registry: list, show, history, create, validate, approve, activate, "
           "suspend, retire, reject, rollback", cmd_policy,
           ["list", "show", "history", "create", "validate", "approve", "activate", "suspend", "retire",
            "reject", "rollback"])  # fmt: skip
    po.add_argument("--type")
    p("experiment", "policy experiments: list, create, run, show, approve-live", cmd_experiment,
      ["list", "create", "run", "show", "approve-live"])  # fmt: skip
    ev = p("evolve", "controlled improvement proposals: suggest, list, show, propose, advance, "
           "security-review, reject", cmd_evolve,
           ["suggest", "list", "show", "propose", "advance", "security-review", "reject"])  # fmt: skip
    ev.add_argument("--data", help="JSON evidence for the stage")
    ev.add_argument("--actor", help="who records a non-owner stage (for example the reviewer)")
    p("capabilities", "capability lifecycle: scan, diff, accept, health, history, activate, retire, rollback",
      cmd_capabilities, ["scan", "diff", "accept", "health", "history", "activate", "retire", "rollback"])  # fmt: skip
    p("schedule", "opt-in scheduled learning: status, run-due, cancel, audit", cmd_schedule,
      ["status", "run-due", "cancel", "audit"])  # fmt: skip
    ad = p("adapt", "M4 adaptive request plan with explained recommendations (no model call)", cmd_adapt)
    ad.add_argument("request", nargs="+")
    ad.add_argument("--no-m3", action="store_true")
    me = p("m4-eval", "offline M4 functional evaluation on synthetic fixtures (no model calls)", cmd_m4_eval)
    me.add_argument("--json", action="store_true")
    me.add_argument("--out")
