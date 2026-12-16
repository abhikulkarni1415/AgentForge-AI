"""Integrated adaptive request flow (M4 Phase 15). Deterministic; execution stays with the M1/M2 kernel.

`adaptive_plan()` follows the spec's 19 steps. Steps 1-10 are planned here (receive, permissions and scope, intent and
risk, verified experience, approved policies, retrieval strategy, evidence via M3 `plan_request`, workflow/skill/
agents, provider/model/reasoning, bounded context). Steps 11-19 (execute, validate, review, protected approval,
record outcome and usage, classify, update experience, propose improvements, explain) happen in `agentforge ask` or
`agentforge run`, followed by `agentforge learn record <task>`; the plan lists them as `next`.

Every adaptive recommendation is explained (`governance.Recommendation`) and is *applied* only when an active,
owner-approved policy of that type exists and the module is switched on. Otherwise it is shown as a shadow
recommendation and the stable M2/M3 behaviour is used. A greeting or other trivial request takes the light path
with no experience lookup at all.

`adaptive_history()` is the one hook in the M2 `ask` pipeline: when `[m4] enabled = true`, learning is on, the
routing module is on, and an active `model_routing` policy has `use_experience = true`, verified experience may
reorder the eligible providers. An explicit provider choice skips it; any error falls back to M2 routing.
"""

from __future__ import annotations

import re
from pathlib import Path

from .governance import Recommendation, controls, module_on

_WRITES = re.compile(r"\b(change|modify|fix|add|remove|delete|update|refactor|rename|migrate)\b", re.I)


def features4(config) -> dict:
    t = config.table("m4") if hasattr(config, "table") else {}
    c = controls(config)
    on = bool(t.get("enabled", False))
    return {"enabled": on, "learning": on and c["learning"], "frozen": c["frozen"], "disabled": c["disabled_modules"]}


def _active(config, ledger, type_: str):
    from .experience import project_scope
    from .policy_registry import PolicyRegistry

    return PolicyRegistry(ledger, project_scope(config)).active(type_)


def adaptive_history(config, ledger, request: str, candidates: list[str]) -> tuple[dict | None, str | None]:
    """History for routing_policy.route(), or (None, reason). Never raises."""
    try:
        f = features4(config)
        if not f["enabled"] or not f["learning"] or not module_on(config, "routing"):
            return None, None
        from .routing_policy import signals

        sig = signals(request)
        if sig.intent == "text" and sig.complexity == "trivial":
            return None, None
        pol = _active(config, ledger, "model_routing")
        if pol is None or not pol.body.get("use_experience"):
            return None, "adaptive routing: no active owner-approved policy; M2 order kept"
        from .adaptive_routing import history_for_route
        from .experience import ExperienceStore

        store = ExperienceStore.for_config(ledger, config)
        tc = f"{sig.intent}:{sig.complexity}"
        from .learnstats import DEFAULT_MIN_SAMPLES

        min_samples = max(DEFAULT_MIN_SAMPLES, int(pol.body.get("min_samples", DEFAULT_MIN_SAMPLES)))
        hist, rec = history_for_route(store, tc, candidates, min_samples)
        if hist is None:
            return None, f"adaptive routing ({pol.ref}): {rec.get('why', 'fallback')}; M2 order kept"
        return hist, f"adaptive routing ({pol.ref}): {rec['why']}"
    except Exception as exc:  # noqa: BLE001 - adaptive input is optional; M2 routing is the fallback
        return None, f"adaptive routing unavailable ({type(exc).__name__}); M2 order kept"


def adaptive_plan(config, ledger, request: str, root: Path | None = None, use_m3: bool = True) -> dict:
    from .adaptive_retrieval import recommend_budget, recommend_strategy
    from .adaptive_routing import expectations, recommend_effort, recommend_provider
    from .experience import ExperienceStore
    from .failure import FailureIntel
    from .routing_policy import signals
    from .sensitivity import classify, project_policy
    from .workflow_learning import recommend_workflow

    root = Path(root or config.root).resolve()
    sig = signals(request)
    out: dict = {"request": request, "features": features4(config), "steps": ["receive", "scope", "classify"]}
    out["classification"] = {
        "intent": sig.intent,
        "complexity": sig.complexity,
        "risk": sig.risk,
        "sensitivity": classify(request).level,
    }
    out["data_sharing"] = project_policy(config)
    if sig.intent == "text" and sig.complexity == "trivial":
        out["path"] = "light"
        out["next"] = "answer directly (no experience lookup, retrieval, graph or agents)"
        return out
    out["path"] = "full"
    tc = f"{sig.intent}:{sig.complexity}"
    store = ExperienceStore.for_config(ledger, config)
    learning = out["features"]["learning"]
    exps = store.eligible(task_class=tc) if learning else []
    out["experience"] = {"task_class": tc, "eligible": len(exps), "learning": learning}
    out["steps"].append("experience")
    recs: list[Recommendation] = []

    def rec(module, type_, what, why, evidence, fallback, alternatives=()):
        pol = _active(config, ledger, type_) if learning else None
        applied = bool(pol) and not fallback and module_on(config, module)
        recs.append(
            Recommendation(
                what=what,
                why=why,
                supporting_experience=list(evidence)[:20],
                uncertainty="insufficient evidence: stable default used" if fallback else "95% Wilson interval shown",
                previous_policy="M2/M3 stable behaviour",
                proposed_policy=pol.ref if pol else None,
                expected_impact="higher verified success rate (hypothesis until an experiment confirms it)",
                required_approvals=[] if applied else ["owner approval of a policy before this is applied"],
                alternatives=list(alternatives),
                applied=applied,
                module=module,
            )
        )

    if learning:
        cands = list(dict.fromkeys(config.routing.get("coding" if sig.intent == "code" else "summaries", [])))
        if module_on(config, "routing") and cands:
            r = recommend_provider(store, tc, cands)
            top = r["order"][0]
            ev = [f"{c}: {v['decided']} decided, {v['interval95']}" for c, v in r["evidence"].items()]
            why = r.get("why", "evidence")
            rec("routing", "model_routing", f"provider order {r['order']}", why, ev, r["fallback"], r["order"][1:])
            e = recommend_effort(store, tc, top)
            if e["effort"]:
                rec("routing", "reasoning_selection", f"reasoning {e['effort']} on {top}", "lowest level not worse",
                    [], e["fallback"])  # fmt: skip
            out["expectations"] = expectations(store, tc, top)
        if module_on(config, "retrieval"):
            s = recommend_strategy(store, tc)
            b = recommend_budget(store, tc, s["strategy"])
            rec("retrieval", "context_retrieval", f"retrieval {s['strategy']}, budget {b['budget_chars']}",
                s.get("why", "verified outcomes by strategy"), [], s["fallback"])  # fmt: skip
        if module_on(config, "workflow"):
            w = recommend_workflow(store, tc)
            rec("workflow", "workflow_selection", f"workflow {w['workflow']}", "verified outcomes by workflow", [],
                w["fallback"])  # fmt: skip
        if module_on(config, "failure"):
            out["known_failures"] = [r for r in FailureIntel(store).report() if r["repeated"]][:5]
    out["steps"] += ["policies", "recommendations"]
    out["recommendations"] = [r.to_dict() for r in recs]
    if use_m3:
        try:
            from .m3 import plan_request

            m3 = plan_request(config, ledger, request, root)
            out["m3"] = {k: m3.get(k) for k in ("path", "skill", "workflow", "agents", "impact", "context_chars")}
            out["m3_evidence"] = len(m3.get("evidence") or [])
            out["steps"] += ["retrieve", "select-workflow-skill-agents"]
        except Exception as exc:  # noqa: BLE001 - M3 planning is optional; M2 still works
            out["m3"] = {"fallback": type(exc).__name__}
    out["steps"] += ["select-model", "bound-context"]
    writes = bool(_WRITES.search(request))
    out["next"] = [
        "execute: agentforge run <task.toml>" if writes else "execute: agentforge ask",
        "validate (gates), independent review, owner approval for protected actions",
        "agentforge learn record <task-id> (verified outcome + usage references)",
        "agentforge failures / evolve suggest (when justified)",
    ]
    return out


def capture_experience(config, ledger, task_id: str) -> str | None:
    """Record one finished task as an experience right after it ends (M5 Batch 1). Never raises.

    Runs only when M4 learning is on and not frozen, and `[m4] auto_capture` is not false. Returns the experience
    id, or None when nothing was recorded. The same task recorded twice keeps one row (ExperienceStore.put).
    """
    try:
        f = features4(config)
        t = config.table("m4") if hasattr(config, "table") else {}
        if not f["learning"] or f["frozen"] or t.get("auto_capture", True) is False:
            return None
        row = ledger.task(task_id)
        if row is None or row["status"] not in ("completed", "awaiting_approval", "failed", "cancelled", "paused"):
            return None
        from .experience import ExperienceStore, from_task

        return ExperienceStore.for_config(ledger, config).put(from_task(ledger, config, task_id))
    except Exception:  # noqa: BLE001 - learning must never break a task
        return None
