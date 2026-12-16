"""Controlled self-improvement (M4 Phase 9): a governed proposal lifecycle, not a self-modifying engine.

Nexora may observe and evaluate its own behaviour and write improvement *proposals*. Every proposal carries the
fields the spec requires and then moves through a fixed 15-stage lifecycle:

  1 observe  2 evaluate  3 identify  4 propose  5 owner_approval  6 candidate  7 implement  8 targeted_tests
  9 regression_security  10 independent_review  11 compare  12 final_approval  13 activate  14 monitor  15 rollback

Rules enforced here:
- Stages advance one at a time; none can be skipped (rollback is reachable from activate/monitor only).
- `owner_approval` and `final_approval` can be recorded only by the `owner` actor; never by the proposal's author,
  an engine actor, or the candidate.
- `independent_review` needs a reviewer that is not the author and not an engine actor, and a passing verdict.
- `targeted_tests`, `regression_security` and `compare` need recorded evidence with `passed: true`.
- A proposal that touches the security policy, the approval mechanism or credential handling (`PROTECTED_AREAS`)
  additionally needs a separate owner-approved `security_review` before `implement`.
- Loop guards: one open proposal per (component, problem fingerprint); a rejected one can't be re-proposed within
  the cooldown; a global cap on open proposals; a cap on proposals per day.

Implementation happens in an isolated candidate (`agentforge run` worktree, M1); this module records it. The stable
engine never modifies or activates itself: activation is an owner action on a recorded, reviewed candidate.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import asdict, dataclass, field

STAGES = (
    "observe",
    "evaluate",
    "identify",
    "propose",
    "owner_approval",
    "candidate",
    "implement",
    "targeted_tests",
    "regression_security",
    "independent_review",
    "compare",
    "final_approval",
    "activate",
    "monitor",
    "rollback",
)
REQUIRED = (
    "problem",
    "evidence",
    "components",
    "change",
    "expected_benefit",
    "uncertainty",
    "security_impact",
    "compatibility_impact",
    "effort",
    "required_tests",
    "approvals",
    "rollback_plan",
)
PROTECTED_AREAS = frozenset({"security_policy", "approval", "credentials", "permissions", "data_sharing"})
ENGINE_ACTORS = frozenset({"nexora", "candidate", "scheduler", "evolution", "experiment", "agent"})
OWNER_STAGES = {"owner_approval", "final_approval", "activate", "rollback"}
EVIDENCE_STAGES = {"targeted_tests", "regression_security", "compare"}
MAX_OPEN = 20
MAX_PER_DAY = 10
REJECT_COOLDOWN_S = 7 * 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS m4_proposals(
  id TEXT PRIMARY KEY, scope TEXT NOT NULL, key TEXT NOT NULL, stage TEXT NOT NULL, state TEXT NOT NULL,
  author TEXT NOT NULL, body TEXT NOT NULL, records TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS m4_prop_key ON m4_proposals(scope, key);
"""


class EvolutionError(ValueError):
    pass


@dataclass
class Proposal:
    id: str
    scope: str
    author: str
    body: dict
    stage: str = "propose"
    state: str = "open"  # open | rejected | active | rolled_back | closed
    records: list = field(default_factory=list)
    created: float = 0.0
    updated: float = 0.0

    @property
    def key(self) -> str:
        comps = ",".join(sorted(self.body.get("components", [])))
        raw = comps + "|" + " ".join(str(self.body.get("problem", "")).lower().split())
        return hashlib.sha1(raw.encode()).hexdigest()[:16]  # noqa: S324

    @property
    def protected(self) -> bool:
        """Matches loosely: "Security_Policy", "approvals", "security", "credential-store" all count."""
        for c in self.body.get("components", []):
            norm = str(c).lower().replace("-", "_").replace(" ", "_")
            if any(a in norm or norm in a for a in PROTECTED_AREAS) or norm.startswith(("secur", "approv", "credent")):
                return True
        return False

    def to_dict(self) -> dict:
        return asdict(self) | {"key": self.key, "protected": self.protected}


class Evolution:
    def __init__(self, ledger, scope: str, policies=None):
        self.db = ledger.db
        self.scope = scope
        self.policies = policies
        self.db.executescript(SCHEMA)

    def _save(self, p: Proposal) -> None:
        p.updated = time.time()
        self.db.execute(
            "INSERT OR REPLACE INTO m4_proposals VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                p.id,
                p.scope,
                p.key,
                p.stage,
                p.state,
                p.author,
                json.dumps(p.body, sort_keys=True),
                json.dumps(p.records, default=str),
                p.created,
                p.updated,
            ),
        )

    @staticmethod
    def _load(r) -> Proposal:
        return Proposal(
            r["id"],
            r["scope"],
            r["author"],
            json.loads(r["body"]),
            r["stage"],
            r["state"],
            json.loads(r["records"]),
            r["created"],
            r["updated"],
        )

    def get(self, pid: str) -> Proposal:
        r = self.db.execute("SELECT * FROM m4_proposals WHERE id=? AND scope=?", (pid, self.scope)).fetchone()
        if r is None:
            raise EvolutionError(f"no proposal {pid} in this project")
        return self._load(r)

    def list(self, state: str | None = None) -> list[Proposal]:
        sql, args = "SELECT * FROM m4_proposals WHERE scope=?", [self.scope]
        if state:
            sql, args = sql + " AND state=?", [*args, state]
        return [self._load(r) for r in self.db.execute(sql + " ORDER BY created", args)]

    # ------------------------------------------------------------------ create
    def propose(self, body: dict, author: str, observations: dict | None = None) -> Proposal:
        missing = [k for k in REQUIRED if not body.get(k)]
        if missing:
            raise EvolutionError(f"a proposal needs: {', '.join(missing)}")
        if not isinstance(body.get("components"), list) or not isinstance(body.get("evidence"), list):
            raise EvolutionError("components and evidence must be lists")
        now = time.time()
        p = Proposal("prop-" + uuid.uuid4().hex[:10], self.scope, author, dict(body), created=now)
        same = self.db.execute(
            "SELECT state, updated FROM m4_proposals WHERE scope=? AND key=?", (self.scope, p.key)
        ).fetchall()
        if any(r["state"] == "open" for r in same):
            raise EvolutionError("an open proposal for this problem and component already exists")
        if any(r["state"] == "rejected" and now - r["updated"] < REJECT_COOLDOWN_S for r in same):
            raise EvolutionError("this proposal was rejected recently; the cooldown prevents an improvement loop")
        if len(self.list("open")) >= MAX_OPEN:
            raise EvolutionError(f"{MAX_OPEN} proposals are already open; review those first")
        today = self.db.execute(
            "SELECT COUNT(*) FROM m4_proposals WHERE scope=? AND created>?", (self.scope, now - 86400)
        ).fetchone()[0]
        if today >= MAX_PER_DAY:
            raise EvolutionError(f"daily proposal limit ({MAX_PER_DAY}) reached")
        p.records = [
            {"stage": s, "by": author, "at": now, **({"data": observations} if observations and s == "observe" else {})}
            for s in ("observe", "evaluate", "identify", "propose")
        ]
        self._save(p)
        return p

    # ------------------------------------------------------------------ advance
    def _check_actor(self, p: Proposal, stage: str, actor: str, data: dict) -> None:
        if stage in OWNER_STAGES and actor != "owner":
            raise EvolutionError(f"only the owner can record {stage} (actor {actor!r})")
        if actor == p.author and stage in OWNER_STAGES | {"independent_review"}:
            raise EvolutionError("the author of a proposal can't approve or review it")
        if stage == "independent_review":
            reviewer = data.get("reviewer")
            if not reviewer or reviewer in ENGINE_ACTORS or reviewer == p.author or actor in ENGINE_ACTORS:
                raise EvolutionError("independent review needs a reviewer other than the author and the engine")
            if data.get("verdict") != "approve":
                raise EvolutionError("the independent review did not approve")

    def security_review(self, pid: str, actor: str, approved: bool, note: str = "") -> Proposal:
        p = self.get(pid)
        if actor != "owner":
            raise EvolutionError("only the owner can record a security review decision")
        p.records.append(
            {"stage": "security_review", "by": actor, "approved": approved, "note": note, "at": time.time()}
        )
        self._save(p)
        return p

    def advance(self, pid: str, stage: str, actor: str, data: dict | None = None) -> Proposal:
        data = data or {}
        p = self.get(pid)
        if p.state not in ("open", "active"):
            raise EvolutionError(f"proposal is {p.state}")
        if stage not in STAGES:
            raise EvolutionError(f"unknown stage {stage}")
        cur = STAGES.index(p.stage)
        nxt = STAGES.index(stage)
        if stage == "rollback":
            if p.stage not in ("activate", "monitor"):
                raise EvolutionError("only an activated change can be rolled back")
        elif nxt != cur + 1:
            raise EvolutionError(f"stage {stage} can't follow {p.stage}; stages can't be skipped")
        self._check_actor(p, stage, actor, data)
        if stage in EVIDENCE_STAGES and not (data.get("passed") is True and data.get("evidence")):
            raise EvolutionError(f"{stage} needs evidence with passed: true")
        if stage == "implement" and p.protected:
            sr = [r for r in p.records if r["stage"] == "security_review"]
            if not sr or not sr[-1].get("approved"):
                raise EvolutionError("this proposal touches a protected area and needs an approved security review")
        if stage == "candidate" and not data.get("isolation"):
            raise EvolutionError("record the isolated candidate (worktree/branch) for this proposal")
        if stage == "activate" and self.policies is not None and data.get("policy"):
            pol = self.policies.ref(data["policy"])
            self.policies.activate(pol, actor)
        if stage == "rollback" and self.policies is not None and data.get("policy_type"):
            self.policies.rollback(data["policy_type"], actor)
        p.stage = stage
        p.state = {"activate": "active", "rollback": "rolled_back"}.get(stage, p.state)
        p.records.append({"stage": stage, "by": actor, "at": time.time(), "data": data})
        self._save(p)
        return p

    def reject(self, pid: str, actor: str, note: str = "") -> Proposal:
        if actor != "owner":
            raise EvolutionError("only the owner can reject a proposal")
        p = self.get(pid)
        p.state = "rejected"
        p.records.append({"stage": "rejected", "by": actor, "note": note, "at": time.time()})
        self._save(p)
        return p


def suggest(store, intel=None) -> list[dict]:
    """Draft proposal bodies from repeated failures (observe/evaluate/identify). They still need `propose()`."""
    from .failure import FailureIntel

    out = []
    for f in (intel or FailureIntel(store)).report(min_count=3):
        out.append(
            {
                "problem": f"Repeated {f['category']} ({f['count']} times, fingerprint {f['fingerprint']})",
                "evidence": f["experiences"],
                "components": [_component(f["category"])],
                "change": f["recommendation"],
                "expected_benefit": "fewer repeats of this failure (hypothesis; measure with an experiment)",
                "uncertainty": f"based on {f['count']} occurrences; root cause not confirmed",
                "security_impact": "none expected; no permission or policy is widened",
                "compatibility_impact": "none expected; existing commands unchanged",
                "effort": "small",
                "required_tests": ["targeted test reproducing the failure", "full regression"],
                "approvals": ["owner approval", "independent review", "final owner approval"],
                "rollback_plan": "retire the policy or revert the candidate commit",
            }
        )
    return out


def _component(category: str) -> str:
    return {
        "incorrect_model_selection": "routing",
        "insufficient_context": "retrieval",
        "excessive_context": "retrieval",
        "incorrect_retrieval": "retrieval",
        "stale_graph": "graph",
        "stale_memory": "memory",
        "workflow_failure": "workflow",
        "connector_failure": "connectors",
        "compaction_thrashing": "lifecycle",
        "permission_denial": "permissions",
        "security_policy_violation": "security_policy",
    }.get(category, "runtime")
