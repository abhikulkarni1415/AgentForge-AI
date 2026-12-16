"""Adaptive workflow intelligence (M4 Phase 7): learn from M3 workflow runs and propose, never silently apply.

Sources: the M3 `WorkflowEngine` checkpoints (`<state>/workflows/<run>.json`, with per-step results and attempts),
their event logs (approval waits), and experience rows that name a workflow.

Analysis per workflow: run outcomes, failing steps, retry patterns, steps that are always skipped, approval waiting
time, and failures that happened with no validation step before them.

Recommendations:
- `recommend_workflow(task_class)`: the workflow with the best verified record, else the approved template default.
- `propose_change(...)`: a new *version* of a workflow, checked by `check_change()`, which refuses any change that
  removes or weakens an approval, validation, review or security step, makes a guarding approval conditional,
  un-protects a protected step, or fails M3 `workflow.validate`. Proposals become `workflow_selection` policies or
  evolution proposals; they are never activated here.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

from .learnstats import DEFAULT_MIN_SAMPLES, Tally, better, wilson
from .workflow import BUILTIN, Workflow, validate

TEMPLATE_DEFAULTS = {"code": "feature", "text": "research"}
REQUIRED_TOOLS = {"gates", "secret-scan", "citations"}
REQUIRED_SKILLS = {"review-code", "security-audit"}


def _required(step) -> bool:
    return (
        step.type in ("approval", "validate")
        or step.protected
        or (step.tool in REQUIRED_TOOLS)
        or (step.skill in REQUIRED_SKILLS)
        or (step.agent in ("reviewer", "security"))
    )


def check_change(old: Workflow, new: Workflow, agents=None, skills=None) -> list[str]:
    """Reasons a proposed workflow version is unsafe or invalid (empty list = acceptable for review)."""
    errs = [f"invalid: {e}" for e in validate(new, agents, skills)]
    if new.name != old.name:
        errs.append("a workflow change must keep the workflow name")
    by_new = {s.id: s for s in new.steps}
    for s in old.steps:
        if not _required(s):
            continue
        n = by_new.get(s.id)
        if n is None:
            errs.append(f"removes required step {s.id!r} ({s.type})")
            continue
        if (
            n.type != s.type
            or (s.tool and n.tool != s.tool)
            or (s.skill and n.skill != s.skill)
            or (s.agent and n.agent != s.agent)
        ):
            errs.append(f"changes required step {s.id!r}")
        if s.protected and not n.protected:
            errs.append(f"un-protects step {s.id!r}")
        if n.when and n.when != s.when:
            errs.append(f"makes required step {s.id!r} conditional")
        if set(s.needs) - set(n.needs):
            errs.append(f"drops dependencies of required step {s.id!r}")
    required_ids = {s.id for s in old.steps if _required(s)}
    for s in old.steps:  # a step that waited for a required step must keep waiting for it
        n = by_new.get(s.id)
        lost = (set(s.needs) & required_ids) - set(n.needs) if n else set()
        if n is not None and lost and not _required(s):
            errs.append(f"step {s.id!r} no longer waits for required step(s) {sorted(lost)}")
    old_ver = tuple(int(x) for x in old.version.split(".") if x.isdigit())
    new_ver = tuple(int(x) for x in new.version.split(".") if x.isdigit())
    if new_ver <= old_ver:
        errs.append(f"version {new.version} must be newer than {old.version}")
    return errs


def runs(state_dir: Path) -> list[dict]:
    d = Path(state_dir) / "workflows"
    out = []
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            run = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        log = d / f"{p.stem}.log.jsonl"
        events = []
        if log.exists():
            for line in log.read_text(encoding="utf-8").splitlines()[-500:]:
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
        run["events"] = events
        out.append(run)
    return out


def analyze(state_dir: Path) -> dict:
    per: dict[str, dict] = defaultdict(
        lambda: {
            "runs": 0,
            "status": Counter(),
            "step_failures": Counter(),
            "retries": Counter(),
            "skipped": Counter(),
            "seen": Counter(),
            "approval_wait_s": [],
            "unvalidated_failures": 0,
        }
    )
    wf_steps = {w.name: w for w in BUILTIN}
    for r in runs(state_dir):
        a = per[f"{r.get('workflow')}@{r.get('version')}"]
        a["runs"] += 1
        a["status"][r.get("status")] += 1
        results = r.get("results") or {}
        for sid, res in results.items():
            a["seen"][sid] += 1
            if res.get("skipped"):
                a["skipped"][sid] += 1
            elif not res.get("ok"):
                a["step_failures"][sid] += 1
            if (res.get("attempts") or 0) > 1:
                a["retries"][sid] += 1
        waits = [e["at"] for e in r["events"] if e.get("event") == "awaiting_approval"]
        resumes = [e["at"] for e in r["events"] if e.get("event") == "resume"]
        for w in waits:
            later = [x for x in resumes if x >= w]
            if later:
                a["approval_wait_s"].append(round(min(later) - w, 1))
        wf = wf_steps.get(r.get("workflow"))
        if wf and r.get("status") == "failed":
            types = {s.id: s.type for s in wf.steps}
            failed = [s for s, res in results.items() if not res.get("ok") and not res.get("skipped")]
            if failed and not any(types.get(s) == "validate" for s in results):
                a["unvalidated_failures"] += 1
    out = {}
    for k, a in per.items():
        out[k] = {
            "runs": a["runs"],
            "status": dict(a["status"]),
            "failing_steps": a["step_failures"].most_common(5),
            "retry_steps": a["retries"].most_common(5),
            "always_skipped": [s for s, n in a["skipped"].items() if n == a["seen"][s] and n >= 3],
            "median_approval_wait_s": sorted(a["approval_wait_s"])[len(a["approval_wait_s"]) // 2]
            if a["approval_wait_s"]
            else None,
            "failures_without_validation": a["unvalidated_failures"],
        }
    return out


def recommendations(state_dir: Path) -> list[dict]:
    """Human-readable improvement ideas from the analysis. Each is a proposal, not a change."""
    recs = []
    for key, a in analyze(state_dir).items():
        name = key.split("@")[0]
        try:
            wf = next(w for w in BUILTIN if w.name == name)
        except StopIteration:
            wf = None
        req = {s.id for s in wf.steps if _required(s)} if wf else set()
        for sid in a["always_skipped"]:
            if sid in req:
                recs.append({"workflow": key, "kind": "keep", "step": sid, "why": "required step; never removed"})
            else:
                recs.append({"workflow": key, "kind": "review_step", "step": sid, "why": "always skipped (>=3 runs)"})
        for sid, n in a["retry_steps"]:
            if n >= 3:
                recs.append({"workflow": key, "kind": "add_context", "step": sid, "why": f"needed retries in {n} runs"})
        if a["failures_without_validation"]:
            recs.append({"workflow": key, "kind": "add_validation", "why": "failures happened with no validation step"})
        if a["median_approval_wait_s"] and a["median_approval_wait_s"] > 3600:
            recs.append(
                {
                    "workflow": key,
                    "kind": "approval_bottleneck",
                    "why": f"median approval wait {a['median_approval_wait_s']}s (approval stays; notify earlier)",
                }
            )
    return recs


def recommend_workflow(store, task_class: str, min_samples: int = DEFAULT_MIN_SAMPLES) -> dict:
    intent = (task_class or "text:normal").split(":")[0]
    default = TEMPLATE_DEFAULTS.get(intent, "research")
    stats: dict[str, Tally] = {}
    for e in store.eligible(task_class=task_class):
        if e.workflow:
            stats.setdefault(e.workflow, Tally()).add(e)
    ev = {w: t.to_dict(min_samples) for w, t in stats.items()}
    enough = [w for w, t in stats.items() if t.n >= min_samples]
    if not enough:
        return {"task_class": task_class, "workflow": default, "fallback": True, "evidence": ev}
    best = max(enough, key=lambda w: wilson(stats[w].successes, stats[w].n)[0])
    if best != default and default in stats and not better(stats[best], stats[default], min_samples):
        return {"task_class": task_class, "workflow": default, "fallback": True, "evidence": ev}
    return {"task_class": task_class, "workflow": best, "fallback": False, "evidence": ev}


def propose_change(old: Workflow, new: Workflow, source_evidence: list, why: str, agents=None, skills=None) -> dict:
    errs = check_change(old, new, agents, skills)
    return {
        "workflow": old.name,
        "from_version": old.version,
        "to_version": new.version,
        "accepted_for_review": not errs,
        "problems": errs,
        "why": why,
        "source_evidence": source_evidence,
        "candidate": asdict(new),
        "activation": "owner approval via the policy registry; never automatic",
    }
