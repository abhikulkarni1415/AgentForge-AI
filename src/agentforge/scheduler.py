"""Scheduled learning framework (M4 Phase 13): opt-in, local-first, bounded, audited. Recommends; never activates.

Configuration (`.agentforge/config.toml`), disabled by default:

    [m4.schedule]
    enabled = true                       # explicit owner opt-in
    jobs = ["review-experiences", "failure-scan"]
    interval_hours = 24                  # per job; minimum 1
    max_seconds = 120                    # whole run budget
    max_records = 5000                   # experiences a job may read
    max_runs_per_day = 4

Execution: `agentforge schedule run-due` runs jobs that are due, once. There is no always-on service: the owner
wires it to Windows Task Scheduler or cron (docs/m4/SCHEDULED_LEARNING.md). A lock file prevents two runs at once
(a stale lock older than 2 x max_seconds is broken); `agentforge schedule cancel` makes the run stop before the next
job. Every job start, result and failure goes to `<state>/m4/schedule-audit.jsonl`.

Jobs run as the `scheduler` actor. They may read experience, write reports and draft proposals. They can't
approve, activate or roll back anything: the policy registry and evolution engine refuse that actor.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path

ACTOR = "scheduler"
DEFAULTS = {"enabled": False, "jobs": [], "interval_hours": 24, "max_seconds": 120, "max_records": 5000}
DEFAULTS["max_runs_per_day"] = 4


def settings(config) -> dict:
    t = config.table("m4") if hasattr(config, "table") else {}
    s = dict(DEFAULTS) | dict(t.get("schedule") or {})
    s["interval_hours"] = max(1.0, float(s["interval_hours"]))
    s["max_seconds"] = max(1.0, float(s["max_seconds"]))
    return s


def _dir(config) -> Path:
    d = config.state_dir / "m4"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _audit(config, **rec) -> None:
    with (_dir(config) / "schedule-audit.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.time(), **rec}, sort_keys=True, default=str) + "\n")


def audit(config, limit: int = 50) -> list[dict]:
    p = _dir(config) / "schedule-audit.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()[-limit:]]


# ---------------------------------------------------------------- jobs
def _store(ctx):
    from .experience import ExperienceStore

    return ExperienceStore.for_config(ctx["ledger"], ctx["config"])


def job_review_experiences(ctx) -> dict:
    from .experience import sync

    return sync(ctx["ledger"], ctx["config"])


def job_model_profiles(ctx) -> dict:
    from .adaptive_routing import profiles

    ps = profiles(_store(ctx))  # profiles read eligible rows only
    return {"profiles": len(ps), "sufficient": sum(1 for p in ps if p["sufficient"])}


def job_failure_scan(ctx) -> dict:
    from .failure import FailureIntel

    rep = FailureIntel(_store(ctx)).report()
    return {"repeated": [r for r in rep if r["repeated"]][:10]}


def job_knowledge_freshness(ctx) -> dict:
    from .graph import KnowledgeGraph
    from .graph_extract import namespace_for
    from .knowledge import KnowledgeLifecycle

    g = KnowledgeGraph.for_config(ctx["config"])
    try:
        return KnowledgeLifecycle(g).freshness(namespace_for(ctx["config"], ctx["config"].root))
    finally:
        g.close()


def job_stale_policies(ctx) -> dict:
    from .experience import project_scope
    from .policy_registry import PolicyRegistry

    reg = PolicyRegistry(ctx["ledger"], project_scope(ctx["config"]))
    old = [p.ref for p in reg.list(status="active") if time.time() - p.created > 90 * 86400]
    return {"active_older_than_90_days": old, "action": "owner review"}


def job_skill_effectiveness(ctx) -> dict:
    from .skill_learning import effectiveness

    return {"skills": effectiveness(_store(ctx))}


def job_connector_health(ctx) -> dict:
    from .capability_lifecycle import health

    return health(ctx["config"])


def job_capability_changes(ctx) -> dict:
    from .capability_lifecycle import baseline, diff, scan

    return {"changes": diff(baseline(ctx["config"]), scan(ctx["config"]))[:50], "installs": 0}


def job_improvement_proposals(ctx) -> dict:
    from .evolution import suggest

    return {"drafts": suggest(_store(ctx)), "note": "drafts only; `agentforge evolve propose` records them"}


def job_project_summary(ctx) -> dict:
    s = _store(ctx)
    exps = s.list(limit=ctx["max_records"])  # every job reads at most max_records experiences
    by = {}
    for e in exps:
        by[e.outcome or "unknown"] = by.get(e.outcome or "unknown", 0) + 1
    return {"experiences": len(exps), "outcomes": by}


JOBS: dict[str, Callable] = {
    "review-experiences": job_review_experiences,
    "model-profiles": job_model_profiles,
    "failure-scan": job_failure_scan,
    "knowledge-freshness": job_knowledge_freshness,
    "stale-policies": job_stale_policies,
    "skill-effectiveness": job_skill_effectiveness,
    "connector-health": job_connector_health,
    "capability-changes": job_capability_changes,
    "improvement-proposals": job_improvement_proposals,
    "project-summary": job_project_summary,
}


# ---------------------------------------------------------------- runner
def _last_runs(config) -> dict:
    p = _dir(config) / "schedule-state.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return {}


def _save_runs(config, state: dict) -> None:
    p = _dir(config) / "schedule-state.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)


def cancel(config) -> None:
    (_dir(config) / "schedule.cancel").write_text("cancel", encoding="utf-8")


def status(config) -> dict:
    s = settings(config)
    last = _last_runs(config)
    return {
        "enabled": bool(s["enabled"]),
        "jobs": s["jobs"],
        "unknown_jobs": [j for j in s["jobs"] if j not in JOBS],
        "last_runs": last.get("jobs", {}),
        "runs_today": len([t for t in last.get("runs", []) if time.time() - t < 86400]),
        "locked": (_dir(config) / "schedule.lock").exists(),
        "available_jobs": sorted(JOBS),
    }


def run_due(config, ledger, now: float | None = None, jobs: dict | None = None) -> dict:
    from .governance import module_on

    s = settings(config)
    if not s["enabled"]:
        return {"ran": [], "skipped": "scheduled learning is disabled ([m4.schedule] enabled = false)"}
    if not module_on(config, "schedule"):
        return {"ran": [], "skipped": "scheduled learning is disabled (learning or the schedule module is off)"}
    jobs = jobs or JOBS
    now = now or time.time()
    d = _dir(config)
    lock = d / "schedule.lock"
    token = f"{os.getpid()}-{time.time_ns()}"
    busy = {"ran": [], "skipped": "another scheduled run is in progress"}
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            age = time.time() - lock.stat().st_mtime
        except FileNotFoundError:
            age = 0.0  # the other run just finished; treat as busy rather than race it
        if age < 2 * s["max_seconds"]:
            _audit(config, event="duplicate_run_refused")
            return busy
        lock.unlink(missing_ok=True)
        _audit(config, event="stale_lock_broken", age_s=round(age, 1))
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return busy
    os.write(fd, token.encode())
    os.close(fd)
    (d / "schedule.cancel").unlink(missing_ok=True)
    state = _last_runs(config)
    state.setdefault("jobs", {})
    state["runs"] = [t for t in state.get("runs", []) if now - t < 86400]
    out = {"ran": [], "failed": [], "not_due": [], "results": {}}
    try:
        if len(state["runs"]) >= int(s["max_runs_per_day"]):
            _audit(config, event="daily_limit")
            return {"ran": [], "skipped": f"daily run limit {s['max_runs_per_day']} reached"}
        state["runs"].append(now)
        start = time.monotonic()
        ctx = {"config": config, "ledger": ledger, "max_records": int(s["max_records"]), "actor": ACTOR}
        for name in s["jobs"]:
            if name not in jobs:
                out["failed"].append(name)
                _audit(config, event="unknown_job", job=name)
                continue
            if (d / "schedule.cancel").exists():
                _audit(config, event="cancelled", before=name)
                out["cancelled"] = True
                break
            if time.monotonic() - start > s["max_seconds"]:
                _audit(config, event="budget_exhausted", before=name)
                out["budget_exhausted"] = True
                break
            last = state["jobs"].get(name, {}).get("at", 0)
            if now - last < s["interval_hours"] * 3600:
                out["not_due"].append(name)
                continue
            _audit(config, event="job_start", job=name)
            try:
                res = jobs[name](ctx)
                out["ran"].append(name)
                out["results"][name] = res
                state["jobs"][name] = {"at": now, "ok": True}
                _audit(config, event="job_done", job=name, summary=str(res)[:500])
            except Exception as exc:  # noqa: BLE001 - one failing job must not stop the others
                out["failed"].append(name)
                state["jobs"][name] = {"at": now, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
                _audit(config, event="job_failed", job=name, error=f"{type(exc).__name__}: {exc}"[:300])
        _save_runs(config, state)
        if out["results"]:
            (d / "schedule-last-report.json").write_text(
                json.dumps(out["results"], indent=2, sort_keys=True, default=str), encoding="utf-8"
            )
        return out
    finally:
        try:  # remove only our own lock: a run whose stale lock was broken must not delete the next run's lock
            if lock.read_text(encoding="utf-8") == token:
                lock.unlink()
        except OSError:
            pass
