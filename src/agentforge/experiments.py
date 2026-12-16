"""Evaluation and policy experimentation (M4 Phase 10). Offline and shadow by default; live needs approval.

An experiment compares a baseline policy with a candidate policy on a fixed set of experiences:

- Dataset: experience ids frozen when the experiment is created. A deterministic hash split puts
  `heldout_fraction` of them in a held-out set. Ids tagged as benchmark data stay apart from learning data.
- Contamination guard: a candidate whose `source_evidence` includes any held-out id is refused, because it was
  tuned on the data it would be judged on.
- Replay (offline): for each held-out experience, the policy names a choice (for example a provider). Only
  experiences whose logged choice equals the policy's choice have a known outcome (off-policy evaluation without
  guessing). The others are reported as `unknown`, never imputed.
- Shadow: the candidate's recommendation is recorded next to the live decision and never applied.
- Live: refused unless `live_approved` was recorded by the owner (a live run calls providers and spends budget).
- Decision: the candidate passes only when both arms have at least `min_samples` matched outcomes, the candidate's
  Wilson lower bound beats the baseline rate by `min_delta`, and it has no more security failures. These criteria
  are stored with the experiment and can't change after creation. Callers may tighten them but never loosen
  them below the defaults (`clamp`). An experiment linked to a policy (`policy=`) uses that policy's
  `source_evidence` for the contamination check, and only that experiment can validate it.

Cache reuse is not part of replay (no provider calls are made), so cached answers can't contaminate results.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import Callable

from .learnstats import DEFAULT_MIN_SAMPLES, Tally, wilson

SCHEMA = """
CREATE TABLE IF NOT EXISTS m4_experiments(
  id TEXT PRIMARY KEY, scope TEXT NOT NULL, kind TEXT NOT NULL, baseline TEXT NOT NULL, candidate TEXT NOT NULL,
  dataset TEXT NOT NULL, heldout TEXT NOT NULL, criteria TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
  results TEXT, created REAL NOT NULL, live_approved TEXT, policy TEXT);
"""
MODES = ("offline", "shadow", "live")
DEFAULT_CRITERIA = {"min_samples": DEFAULT_MIN_SAMPLES, "min_delta": 0.05, "max_security_failures_delta": 0}


class ExperimentError(ValueError):
    pass


def clamp(criteria: dict | None) -> dict:
    """Callers may tighten the acceptance criteria, never loosen them below the defaults."""
    c = dict(DEFAULT_CRITERIA) | dict(criteria or {})
    c["min_samples"] = max(DEFAULT_CRITERIA["min_samples"], int(c["min_samples"]))
    c["min_delta"] = max(DEFAULT_CRITERIA["min_delta"], float(c["min_delta"]))
    c["max_security_failures_delta"] = 0
    return c


def split(ids: list[str], salt: str, heldout_fraction: float = 0.3) -> tuple[list[str], list[str]]:
    train, held = [], []
    for i in sorted(ids):
        h = int(hashlib.sha256(f"{salt}:{i}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
        (held if h < heldout_fraction else train).append(i)
    return train, held


def choice_field(kind: str) -> str:
    return {
        "model_routing": "provider",
        "reasoning_selection": "effort",
        "context_retrieval": "retrieval_strategy",
        "workflow_selection": "workflow",
        "skill_selection": "skill",
    }.get(kind, "provider")


def rule_policy(body: dict, field_: str) -> Callable:
    """A deterministic policy from a body like {"choose": {"code:normal": "b"}, "default": "a"}."""
    table = body.get("choose", {})
    default = body.get("default")

    def pick(exp):
        return table.get(exp.task_class, default)

    pick.field = field_
    return pick


class Experiments:
    def __init__(self, ledger, store, policies=None):
        self.db = ledger.db
        self.store = store
        self.policies = policies
        self.db.executescript(SCHEMA)

    def create(
        self,
        kind: str,
        baseline: dict,
        candidate: dict,
        *,
        mode: str = "offline",
        criteria: dict | None = None,
        heldout_fraction: float = 0.3,
        candidate_sources: list | None = None,
        benchmark_ids: list | None = None,
        policy: str | None = None,
    ) -> dict:
        if mode not in MODES:
            raise ExperimentError(f"mode must be one of {', '.join(MODES)}")
        sources = set(candidate_sources or [])
        if policy:
            if self.policies is None:
                raise ExperimentError("linking an experiment to a policy needs the policy registry")
            pol = self.policies.ref(policy)
            if pol.type != kind:
                raise ExperimentError(f"policy {pol.ref} is {pol.type}, not {kind}")
            sources |= set(pol.source_evidence)
        eid = "expt-" + uuid.uuid4().hex[:10]
        bench = set(benchmark_ids or [])
        ids = [e.id for e in self.store.eligible() if e.id not in bench]
        _, held = split(ids, eid, heldout_fraction)
        if bench:
            held = sorted(set(held) | bench)
        leak = sorted(sources & set(held))
        if leak:
            raise ExperimentError(f"contamination: candidate was built from held-out experiences {leak[:5]}")
        crit = clamp(criteria)
        self.db.execute(
            "INSERT INTO m4_experiments VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                eid,
                self.store.project,
                kind,
                json.dumps(baseline, sort_keys=True),
                json.dumps(candidate, sort_keys=True),
                json.dumps(ids),
                json.dumps(held),
                json.dumps(crit, sort_keys=True),
                mode,
                "created",
                None,
                time.time(),
                None,
                policy,
            ),
        )
        return self.get(eid)

    def get(self, eid: str) -> dict:
        r = self.db.execute("SELECT * FROM m4_experiments WHERE id=? AND scope=?", (eid, self.store.project)).fetchone()
        if r is None:
            raise ExperimentError(f"no experiment {eid}")
        d = dict(r)
        for k in ("baseline", "candidate", "dataset", "heldout", "criteria", "results"):
            d[k] = json.loads(d[k]) if d[k] else None
        return d

    def list(self) -> list[dict]:
        rows = self.db.execute("SELECT id FROM m4_experiments WHERE scope=? ORDER BY created", (self.store.project,))
        return [self.get(r[0]) for r in rows]

    def approve_live(self, eid: str, actor: str) -> None:
        if actor != "owner":
            raise ExperimentError("only the owner can approve a live experiment")
        self.get(eid)  # must exist in this project
        self.db.execute(
            "UPDATE m4_experiments SET live_approved=? WHERE id=? AND scope=?",
            (json.dumps({"by": actor}), eid, self.store.project),
        )

    def run(self, eid: str) -> dict:
        x = self.get(eid)
        if x["mode"] == "live" and not x["live_approved"]:
            raise ExperimentError("a live experiment needs owner approval first (it calls providers)")
        if x["mode"] == "live":
            raise ExperimentError("live execution goes through `agentforge ask`/`run` with the approved budget")
        f = choice_field(x["kind"])
        base, cand = rule_policy(x["baseline"], f), rule_policy(x["candidate"], f)
        held = set(x["heldout"])
        arms = {"baseline": Tally(), "candidate": Tally()}
        sec = {"baseline": 0, "candidate": 0}
        unknown = {"baseline": 0, "candidate": 0}
        disagreements = 0
        for e in self.store.eligible():
            if e.id not in held:
                continue
            logged = getattr(e, f)
            picks = {"baseline": base(e), "candidate": cand(e)}
            disagreements += picks["baseline"] != picks["candidate"]
            for arm, pick in picks.items():
                if pick is not None and pick == logged:
                    arms[arm].add(e)
                    sec[arm] += e.outcome == "security_failure"
                else:
                    unknown[arm] += 1
        c = x["criteria"]
        b, k = arms["baseline"], arms["candidate"]
        reasons = []
        if b.n < c["min_samples"] or k.n < c["min_samples"]:
            reasons.append(f"insufficient matched outcomes (baseline {b.n}, candidate {k.n}, need {c['min_samples']})")
        else:
            lo = wilson(k.successes, k.n)[0]
            rate = b.successes / b.n
            if lo < rate + c["min_delta"]:
                reasons.append(f"candidate lower bound {lo:.2f} < baseline {rate:.2f} + {c['min_delta']}")
        if sec["candidate"] - sec["baseline"] > c["max_security_failures_delta"]:
            reasons.append("candidate has more security failures")
        results = {
            "mode": x["mode"],
            "heldout": len(held),
            "disagreements": disagreements,
            "baseline": b.to_dict(c["min_samples"]) | {"unknown": unknown["baseline"]},
            "candidate": k.to_dict(c["min_samples"]) | {"unknown": unknown["candidate"]},
            "security_failures": sec,
            "passed": not reasons,
            "reasons": reasons or ["meets the recorded acceptance criteria"],
            "note": "offline replay of logged outcomes; unmatched choices are unknown, not imputed",
        }
        if x["mode"] == "shadow":
            results["applied"] = False
        self.db.execute(
            "UPDATE m4_experiments SET status=?, results=? WHERE id=?",
            ("passed" if not reasons else "failed", json.dumps(results, sort_keys=True), eid),
        )
        return results

    def shadow(self, kind: str, candidate: dict, exp) -> dict:
        """What the candidate would recommend for one live decision. Never applied."""
        f = choice_field(kind)
        return {"field": f, "candidate_choice": rule_policy(candidate, f)(exp), "applied": False}

    def validation_for(self, eid: str, policy=None) -> dict:
        """A validation result for PolicyRegistry.validate(); with `policy`, the experiment must be about it."""
        x = self.get(eid)
        if not x["results"]:
            raise ExperimentError("run the experiment first")
        if policy is not None and (x["kind"] != policy.type or x.get("policy") != policy.ref):
            raise ExperimentError(f"experiment {eid} was not run for policy {policy.ref}")
        return {"passed": bool(x["results"]["passed"]), "evidence": eid, "reasons": x["results"]["reasons"]}
