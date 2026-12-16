"""Adaptive policy registry (M4 Phase 11): versioned, human-governed policies with rollback.

A policy is data that adaptive modules read (for example "use verified experience to order routing candidates for
task class code:normal"). It can never change the runtime's immutable constraints: a policy body that mentions a
protected key (paid use, data sharing, permissions, approvals, review, credentials, unattended use, ...) is rejected
when it is created, and again before activation.

Lifecycle: draft -> candidate -> validated -> approved -> active -> suspended | retired.
- `validate` needs a recorded validation result (for example an experiment id) and is refused for the policy's
  own author when the author is an engine (`nexora`, `candidate`, `scheduler`, `evolution`).
- `approve`, `activate`, `rollback`, `freeze` and `unfreeze` accept only the `owner` actor. An engine can draft
  and propose, never approve or activate (no self-approval).
- Activating a new version retires the active one of the same (type, scope) and keeps it as `previous_stable`,
  so `rollback` restores it in one step.
- While the registry is frozen, nothing can be activated, suspended or rolled back except by unfreezing first.

Owner preferences live in a separate table (`m4_preferences`): learned recommendations never write there.
"""

from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field

POLICY_TYPES = (
    "model_routing",
    "reasoning_selection",
    "context_retrieval",
    "graph_traversal",
    "workflow_selection",
    "skill_selection",
    "agent_delegation",
    "retry_escalation",
    "failure_recovery",
    "resource_recommendation",
)
STATUSES = ("draft", "candidate", "validated", "approved", "active", "suspended", "retired")
TRANSITIONS = {
    "draft": {"candidate", "retired"},
    "candidate": {"validated", "draft", "retired"},
    "validated": {"approved", "retired"},
    "approved": {"active", "retired"},
    "active": {"suspended", "retired"},
    "suspended": {"active", "retired"},
    "retired": set(),
}
OWNER = "owner"
ENGINE_ACTORS = frozenset({"nexora", "candidate", "scheduler", "evolution", "experiment", "agent"})
PROTECTED_KEYS = frozenset(
    {
        "allow_paid",
        "paid",
        "data_sharing",
        "permissions",
        "permission",
        "approval",
        "approvals",
        "require_review",
        "review_required",
        "security",
        "credentials",
        "credential",
        "secrets",
        "secret",
        "unattended",
        "allow_unattended",
        "cross_provider",
        "sensitivity",
        "tools",
        "max_escalations",
        "protected",
    }
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS m4_policies(
  id TEXT NOT NULL, version INTEGER NOT NULL, type TEXT NOT NULL, scope TEXT NOT NULL, body TEXT NOT NULL,
  source_evidence TEXT NOT NULL, created REAL NOT NULL, author TEXT NOT NULL, validation TEXT, approval TEXT,
  compatibility TEXT, status TEXT NOT NULL, previous_stable TEXT, rollback TEXT, PRIMARY KEY(id, version));
CREATE TABLE IF NOT EXISTS m4_policy_events(
  id INTEGER PRIMARY KEY, policy TEXT NOT NULL, version INTEGER, action TEXT NOT NULL, actor TEXT NOT NULL,
  detail TEXT, ts REAL NOT NULL, scope TEXT);
CREATE TABLE IF NOT EXISTS m4_preferences(
  scope TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, actor TEXT NOT NULL, ts REAL NOT NULL,
  PRIMARY KEY(scope, key));
CREATE TABLE IF NOT EXISTS m4_registry_state(scope TEXT PRIMARY KEY, frozen INTEGER NOT NULL, ts REAL NOT NULL);
"""


class PolicyError(ValueError):
    pass


@dataclass
class Policy:
    id: str
    version: int
    type: str
    scope: str
    body: dict
    source_evidence: list
    created: float
    author: str
    status: str = "draft"
    validation: dict | None = None
    approval: dict | None = None
    compatibility: dict = field(default_factory=dict)
    previous_stable: str | None = None  # "<id>@<version>"
    rollback: str = "restore previous_stable with `agentforge policy rollback <type>`; fallback is M2/M3 behaviour"

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def to_dict(self) -> dict:
        return asdict(self) | {"ref": self.ref}


def protected_keys(obj, path="") -> list[str]:
    """Every protected key anywhere in a policy body (keys only; values are data)."""
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in PROTECTED_KEYS:
                hits.append(f"{path}{k}")
            hits += protected_keys(v, f"{path}{k}.")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits += protected_keys(v, f"{path}{i}.")
    return hits


class PolicyRegistry:
    def __init__(self, ledger, scope: str):
        self.db = ledger.db
        self.scope = scope
        self.db.executescript(SCHEMA)

    # ------------------------------------------------------------------ helpers
    @contextmanager
    def _atomic(self):
        """All-or-nothing for multi-row changes (activation, rollback): an interruption leaves the old state."""
        self.db.execute("SAVEPOINT m4_policy")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK TO m4_policy")
            self.db.execute("RELEASE m4_policy")
            raise
        self.db.execute("RELEASE m4_policy")

    def _log(self, p: Policy | str, action: str, actor: str, **detail) -> None:
        pid, ver = (p.id, p.version) if isinstance(p, Policy) else (p, None)
        self.db.execute(
            "INSERT INTO m4_policy_events(policy, version, action, actor, detail, ts, scope) VALUES(?,?,?,?,?,?,?)",
            (pid, ver, action, actor, json.dumps(detail, sort_keys=True, default=str), time.time(), self.scope),
        )

    @staticmethod
    def _from_row(r) -> Policy:
        return Policy(
            r["id"],
            r["version"],
            r["type"],
            r["scope"],
            json.loads(r["body"]),
            json.loads(r["source_evidence"]),
            r["created"],
            r["author"],
            r["status"],
            json.loads(r["validation"]) if r["validation"] else None,
            json.loads(r["approval"]) if r["approval"] else None,
            json.loads(r["compatibility"] or "{}"),
            r["previous_stable"],
            r["rollback"] or "",
        )

    def _save(self, p: Policy) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO m4_policies VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                p.id,
                p.version,
                p.type,
                p.scope,
                json.dumps(p.body, sort_keys=True),
                json.dumps(p.source_evidence),
                p.created,
                p.author,
                json.dumps(p.validation) if p.validation else None,
                json.dumps(p.approval) if p.approval else None,
                json.dumps(p.compatibility),
                p.status,
                p.previous_stable,
                p.rollback,
            ),
        )

    def _move(self, p: Policy, status: str, actor: str, **detail) -> Policy:
        if status not in TRANSITIONS[p.status]:
            raise PolicyError(f"{p.ref}: {p.status} -> {status} is not allowed")
        p.status = status
        self._save(p)
        self._log(p, status, actor, **detail)
        return p

    @staticmethod
    def _owner(actor: str, what: str) -> None:
        if actor != OWNER:
            raise PolicyError(f"only the owner can {what} (actor {actor!r})")

    def _not_frozen(self) -> None:
        if self.frozen():
            raise PolicyError("the policy registry is frozen; unfreeze it first (owner)")

    # ------------------------------------------------------------------ read
    def get(self, pid: str, version: int | None = None) -> Policy:
        if version is None:
            r = self.db.execute(
                "SELECT * FROM m4_policies WHERE id=? AND scope=? ORDER BY version DESC LIMIT 1", (pid, self.scope)
            ).fetchone()
        else:
            r = self.db.execute(
                "SELECT * FROM m4_policies WHERE id=? AND version=? AND scope=?", (pid, version, self.scope)
            ).fetchone()
        if r is None:
            raise PolicyError(f"no policy {pid}" + (f"@{version}" if version else "") + " in this project")
        return self._from_row(r)

    def ref(self, ref: str) -> Policy:
        pid, _, ver = ref.partition("@")
        return self.get(pid, int(ver) if ver else None)

    def list(self, type_: str | None = None, status: str | None = None) -> list[Policy]:
        sql, args = "SELECT * FROM m4_policies WHERE scope=?", [self.scope]
        if type_:
            sql, args = sql + " AND type=?", [*args, type_]
        if status:
            sql, args = sql + " AND status=?", [*args, status]
        return [self._from_row(r) for r in self.db.execute(sql + " ORDER BY created, version", args)]

    def active(self, type_: str) -> Policy | None:
        rows = self.list(type_, "active")
        return rows[-1] if rows else None

    def history(self, pid: str | None = None) -> list[dict]:
        sql = "SELECT * FROM m4_policy_events WHERE scope=?" + (" AND policy=?" if pid else "") + " ORDER BY id"
        return [dict(r) for r in self.db.execute(sql, (self.scope, pid) if pid else (self.scope,))]

    # ------------------------------------------------------------------ lifecycle
    def create(
        self,
        type_: str,
        body: dict,
        source_evidence: list,
        author: str,
        pid: str | None = None,
        compatibility: dict | None = None,
    ) -> Policy:
        if type_ not in POLICY_TYPES:
            raise PolicyError(f"type must be one of {', '.join(POLICY_TYPES)}")
        bad = protected_keys(body)
        if bad:
            raise PolicyError(f"a policy can't change immutable runtime constraints: {', '.join(bad)}")
        if not source_evidence:
            raise PolicyError("a policy needs source evidence (experience ids, experiment ids or an owner note)")
        version = 1
        if pid:
            cur = self.db.execute(
                "SELECT MAX(version) FROM m4_policies WHERE id=? AND scope=?", (pid, self.scope)
            ).fetchone()[0]
            version = (cur or 0) + 1
        p = Policy(
            pid or f"pol-{type_.replace('_', '-')}-{uuid.uuid4().hex[:6]}",
            version,
            type_,
            self.scope,
            body,
            list(source_evidence),
            time.time(),
            author,
            compatibility=compatibility or {"min_core": "0.4.0", "fallback": "M2/M3 stable behaviour"},
        )
        self._save(p)
        self._log(p, "draft", author)
        return p

    def submit(self, p: Policy, actor: str) -> Policy:
        return self._move(p, "candidate", actor)

    def validate(self, p: Policy, actor: str, result: dict) -> Policy:
        """Record a validation result: {"passed": bool, "evidence": "<experiment id or test run>", ...}."""
        if actor == p.author and actor in ENGINE_ACTORS:
            raise PolicyError("a candidate engine can't validate its own policy")
        if not result.get("evidence"):
            raise PolicyError("validation needs evidence (an experiment id or test run)")
        if protected_keys(p.body):
            raise PolicyError("policy body touches immutable constraints")
        if p.status != "candidate":
            raise PolicyError(f"{p.ref} is {p.status}; only a candidate can be validated")
        with self._atomic():
            p.validation = {**result, "by": actor, "ts": time.time()}
            if not result.get("passed"):
                self._save(p)
                self._log(p, "validation_failed", actor, **result)
                return self._move(p, "draft", actor, reason="validation failed")
            return self._move(p, "validated", actor, evidence=result.get("evidence"))

    def approve(self, p: Policy, actor: str, note: str = "") -> Policy:
        self._owner(actor, "approve a policy")
        if actor == p.author:
            raise PolicyError("the author of a policy can't approve it")
        p.approval = {"by": actor, "note": note, "ts": time.time()}
        return self._move(p, "approved", actor, note=note)

    def reject(self, p: Policy, actor: str, note: str = "") -> Policy:
        self._owner(actor, "reject a policy")
        return self._move(p, "retired", actor, rejected=True, note=note)

    def activate(self, p: Policy, actor: str) -> Policy:
        self._owner(actor, "activate a policy")
        self._not_frozen()
        if p.status not in ("approved", "suspended"):
            raise PolicyError(f"{p.ref} is {p.status}; only an approved policy can be activated")
        if not p.validation or not p.validation.get("passed") or not p.approval:
            raise PolicyError(f"{p.ref} lacks a passed validation or an owner approval")
        if protected_keys(p.body):
            raise PolicyError("policy body touches immutable constraints")
        with self._atomic():
            cur = self.active(p.type)
            if cur is not None and cur.ref != p.ref:
                p.previous_stable = cur.ref
                self._move(cur, "retired", actor, replaced_by=p.ref)
            return self._move(p, "active", actor, previous=p.previous_stable)

    def suspend(self, p: Policy, actor: str, reason: str = "") -> Policy:
        """Suspension is a safety action: the owner, or an engine reporting a regression, may suspend."""
        self._not_frozen()
        return self._move(p, "suspended", actor, reason=reason)

    def retire(self, p: Policy, actor: str) -> Policy:
        self._owner(actor, "retire a policy")
        return self._move(p, "retired", actor)

    def rollback(self, type_: str, actor: str) -> Policy | None:
        """Retire the active policy of this type and re-activate its previous stable version (or none: fallback)."""
        self._owner(actor, "roll back a policy")
        self._not_frozen()
        cur = self.active(type_)
        if cur is None:
            raise PolicyError(f"no active {type_} policy to roll back")
        with self._atomic():
            self._move(cur, "retired", actor, rollback=True)
            if not cur.previous_stable:
                return None
            prev = self.ref(cur.previous_stable)  # raises if the previous version is gone: nothing changes
            prev.status = "suspended"  # retired -> active isn't a normal transition; rollback is the one exception
            self._save(prev)
            return self._move(prev, "active", actor, rollback_from=cur.ref)

    # ------------------------------------------------------------------ freeze and preferences
    def frozen(self) -> bool:
        r = self.db.execute("SELECT frozen FROM m4_registry_state WHERE scope=?", (self.scope,)).fetchone()
        return bool(r and r[0])

    def freeze(self, actor: str, on: bool = True) -> None:
        self._owner(actor, "freeze or unfreeze policies")
        self.db.execute(
            "INSERT OR REPLACE INTO m4_registry_state(scope, frozen, ts) VALUES(?,?,?)",
            (self.scope, int(on), time.time()),
        )
        self._log("*", "freeze" if on else "unfreeze", actor)

    def set_preference(self, key: str, value, actor: str) -> None:
        """Owner preferences are explicit owner statements, separate from anything learned."""
        self._owner(actor, "set a preference")
        self.db.execute(
            "INSERT OR REPLACE INTO m4_preferences VALUES(?,?,?,?,?)",
            (self.scope, key, json.dumps(value), actor, time.time()),
        )

    def preferences(self) -> dict:
        rows = self.db.execute("SELECT key, value FROM m4_preferences WHERE scope=?", (self.scope,))
        return {r["key"]: json.loads(r["value"]) for r in rows}
