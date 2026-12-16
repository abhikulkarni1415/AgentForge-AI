"""Task outcome evaluation (M4 Phase 3).

`evaluate(evidence)` classifies one task attempt from verifiable evidence only: acceptance commands and quality gates,
independent review, security validation, owner approval and recorded process state. Model confidence, a clean
process exit and low token use are never evidence of success. A result without independent verification is
`unverified` (or `successful_execution` when the work ran cleanly but verification is still pending); neither counts
as a success when profiles are learned.

Outcome classes, in the order the rules apply:
  security_failure > owner_rejected > regression_failure > cancelled > blocked > failed / partial
  > verified_success > successful_execution > unverified
"""

from __future__ import annotations

from dataclasses import dataclass, field

OUTCOMES = (
    "verified_success",
    "successful_execution",
    "partial",
    "failed",
    "cancelled",
    "blocked",
    "unverified",
    "owner_rejected",
    "security_failure",
    "regression_failure",
)
# How each outcome counts as learning evidence: True = success, False = failure, None = not evidence either way.
LEARNING_SIGNAL = {
    "verified_success": True,
    "successful_execution": None,
    "partial": False,
    "failed": False,
    "cancelled": None,
    "blocked": None,
    "unverified": None,
    "owner_rejected": False,
    "security_failure": False,
    "regression_failure": False,
}
IGNORED_SIGNALS = ("confidence", "self_reported_success", "low_tokens", "exit_code_zero")


@dataclass
class Verdict:
    outcome: str
    verified: bool
    reasons: list[str] = field(default_factory=list)

    @property
    def success(self) -> bool | None:
        return LEARNING_SIGNAL[self.outcome]


def evaluate(ev: dict) -> Verdict:
    """Evidence keys (all optional; missing = unknown):

    process_ok (bool), status (ledger task status), cancelled, blocked (bool), acceptance (list[bool]: one per
    criterion), tests_passed / tests_failed (int), review ('approve' | 'request_changes' | 'unavailable' | None),
    review_required (bool, default True), security_ok (bool), regression (bool: a previously passing test now
    fails), owner ('accepted' | 'rejected' | None).
    """
    reasons = [f"ignored {k}: not evidence of success" for k in IGNORED_SIGNALS if k in ev]
    status = ev.get("status")
    acc = [bool(a) for a in (ev.get("acceptance") or [])]
    t_pass, t_fail = ev.get("tests_passed"), ev.get("tests_failed")
    review = ev.get("review")
    review_required = ev.get("review_required", True)

    def v(outcome: str, why: str, verified: bool = True) -> Verdict:
        return Verdict(outcome, verified, [*reasons, why])

    if ev.get("security_ok") is False:
        return v("security_failure", "security validation failed")
    if ev.get("owner") == "rejected":
        return v("owner_rejected", "the owner rejected the result")
    if ev.get("regression"):
        return v("regression_failure", "a previously passing check now fails")
    if ev.get("cancelled") or status == "cancelled":
        return v("cancelled", "the task was cancelled")
    if ev.get("blocked") or status in ("paused", "needs_review"):
        return v("blocked", f"the task is blocked ({status or 'blocked'})")
    some_ok = any(acc) or bool(t_pass)
    some_bad = (acc and not all(acc)) or bool(t_fail)
    if some_bad:
        if some_ok:
            return v("partial", "some acceptance checks passed and some failed")
        return v("failed", "acceptance checks or tests failed")
    if review == "request_changes":
        return v("failed", "independent review requested changes")
    if ev.get("process_ok") is False or status == "failed":
        return v("failed", "the task failed before verification")
    verified_by = []
    if acc and all(acc):
        verified_by.append("acceptance checks passed")
    elif t_pass and not t_fail:
        verified_by.append("tests passed")
    if ev.get("owner") == "accepted":
        verified_by.append("owner accepted")
    review_ok = review == "approve" or not review_required
    if verified_by and (review_ok or ev.get("owner") == "accepted") and ev.get("security_ok") is not False:
        if review == "approve":
            verified_by.append("independent review approved")
        return v("verified_success", "; ".join(verified_by))
    if verified_by:
        return v("successful_execution", "; ".join(verified_by) + "; independent review still required", False)
    if ev.get("process_ok") or status in ("completed", "awaiting_approval"):
        return v("unverified", "ran without errors but no independent verification is recorded", False)
    return v("unverified", "no verification evidence", False)


def evidence_from_ledger(ledger, task_id: str) -> dict:
    """Evidence the M1 runner already records: task status, gate results and the review step."""
    task = ledger.task(task_id)
    ev: dict = {"status": task["status"] if task else None}
    gates = [dict(g) for g in ledger.db.execute("SELECT * FROM gates WHERE task_id=? ORDER BY id", (task_id,))]
    if gates:
        last_step = max(g["step_id"] or 0 for g in gates)
        final = [g for g in gates if (g["step_id"] or 0) == last_step]
        ev["gates"] = [g["name"] for g in final]
        ev["acceptance"] = [bool(g["passed"]) for g in final]
        ev["tests_passed"] = sum(1 for g in final if g["passed"])
        ev["tests_failed"] = sum(1 for g in final if not g["passed"])
    steps = [dict(s) for s in ledger.steps(task_id)]
    reviews = [s for s in steps if s["name"] == "review"]
    if reviews:
        last = reviews[-1]
        if last["status"] == "done":
            ev["review"] = "approve"
        elif str(last.get("detail") or "").lower().startswith("reviewer error"):
            ev["review"] = "unavailable"  # an outage is not a verdict on the author's work
        else:
            ev["review"] = "request_changes"
    work = [s for s in steps if s["name"] != "review"]  # review is judged separately (verdict or outage)
    if work:
        ev["process_ok"] = work[-1]["status"] in ("done", "passed")
    try:
        import json

        spec = json.loads(task["spec"]) if task else {}
        ev["review_required"] = bool(spec.get("require_review", True)) and spec.get("kind", "coding") == "coding"
    except (TypeError, ValueError):
        pass
    for e in ledger.db.execute(
        "SELECT type, data FROM events WHERE task_id=? AND type IN ('owner.accepted','owner.rejected')", (task_id,)
    ):
        ev["owner"] = "accepted" if e["type"] == "owner.accepted" else "rejected"
    return ev
