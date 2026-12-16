"""Experience records (M4 Phase 2): structured, versioned learning evidence built from the existing ledger.

The M1/M2 ledger stays the accounting source of truth. An experience row stores references to ledger usage rows
(`usage_ids`), never copies of their token counts, so provider usage can't be counted twice. `usage()` sums the
referenced rows when a caller needs tokens. Unknown facts stay `None`.

Rows live in the same SQLite file as the ledger (tables prefixed `m4_`); there is no second learning database.
Each row carries its provenance (`ledger`, `manual`, `import`, `synthetic`) and a verification status. Only rows
with provenance `ledger` and status `verified` are eligible as learning evidence (`eligible()`), so a manually
added or imported record, however positive, can't steer recommendations (poisoning defence, Phase 16).

Feedback is kept in its own table and only from trusted actors (`owner`, `user`); tool or model output is never
accepted as feedback. A correction supersedes the earlier entry instead of rewriting it.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .sensitivity import classify
from .usage import Usage

SCHEMA_VERSION = 1
PROVENANCE = ("ledger", "manual", "import", "synthetic")
VERIFICATION = ("verified", "unverified", "disputed")
FEEDBACK_ACTORS = ("owner", "user")
FEEDBACK_VALUES = ("accepted", "rejected", "useful", "not_useful", "comment")
RETRIEVAL_STRATEGIES = ("lexical", "symbol", "graph", "memory", "hybrid", "none")

SCHEMA = """
CREATE TABLE IF NOT EXISTS m4_experiences(
  id TEXT PRIMARY KEY, schema_version INTEGER NOT NULL, project TEXT NOT NULL, repo TEXT, task_id TEXT,
  source_key TEXT NOT NULL, task_class TEXT, intent TEXT, complexity TEXT, risk TEXT, sensitivity TEXT,
  domain TEXT, runtime_version TEXT, repo_commit TEXT, provider TEXT, model TEXT, effort TEXT, mode TEXT,
  billing_mode TEXT, agent TEXT, skill TEXT, skill_version TEXT, workflow TEXT, workflow_version TEXT,
  retrieval_strategy TEXT, graph_strategy TEXT, context_chars INTEGER, duration_s REAL, retries INTEGER,
  escalations INTEGER, compactions INTEGER, checkpoints INTEGER, recoveries INTEGER, outcome TEXT,
  failure_category TEXT, failure_fingerprint TEXT, provenance TEXT NOT NULL, verification TEXT NOT NULL,
  body TEXT NOT NULL, created REAL NOT NULL, UNIQUE(project, source_key));
CREATE INDEX IF NOT EXISTS m4_exp_class ON m4_experiences(project, task_class);
CREATE INDEX IF NOT EXISTS m4_exp_fp ON m4_experiences(project, failure_fingerprint);
CREATE TABLE IF NOT EXISTS m4_feedback(
  id INTEGER PRIMARY KEY, experience_id TEXT NOT NULL, actor TEXT NOT NULL, value TEXT NOT NULL, note TEXT,
  supersedes INTEGER, created REAL NOT NULL);
"""

# Indexed columns; everything else in the record goes to the JSON body.
COLUMNS = (
    "task_class intent complexity risk sensitivity domain runtime_version repo_commit provider model effort mode "
    "billing_mode agent skill skill_version workflow workflow_version retrieval_strategy graph_strategy "
    "context_chars duration_s retries escalations compactions checkpoints recoveries outcome failure_category "
    "failure_fingerprint"
).split()


class ExperienceError(ValueError):
    pass


@dataclass
class Experience:
    """One task attempt as learning evidence. Fields that weren't observed stay None."""

    project: str
    source_key: str
    task_id: str | None = None
    repo: str | None = None
    task_class: str | None = None
    intent: str | None = None
    complexity: str | None = None
    risk: str | None = None
    sensitivity: str | None = None
    domain: str | None = None
    runtime_version: str | None = None
    repo_commit: str | None = None
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    mode: str | None = None
    billing_mode: str | None = None
    agent: str | None = None
    skill: str | None = None
    skill_version: str | None = None
    workflow: str | None = None
    workflow_version: str | None = None
    retrieval_strategy: str | None = None
    graph_strategy: str | None = None
    context_chars: int | None = None
    duration_s: float | None = None
    retries: int | None = None
    escalations: int | None = None
    compactions: int | None = None
    checkpoints: int | None = None
    recoveries: int | None = None
    outcome: str | None = None
    failure_category: str | None = None
    failure_fingerprint: str | None = None
    provenance: str = "ledger"
    verification: str = "unverified"
    # JSON body
    tools: list = field(default_factory=list)
    usage_ids: list = field(default_factory=list)
    tests: dict = field(default_factory=dict)  # {"passed": n, "failed": n, "gates": [...]} or {}
    review: dict = field(default_factory=dict)  # {"verdict": ..., "reviewer": ..., "findings": n}
    acceptance: str | None = None  # owner_accepted | owner_rejected | None (unknown)
    evidence: list = field(default_factory=list)  # references: "ledger:task/<id>", "evidence:<sha>", paths
    context_feedback: dict = field(default_factory=dict)  # {"irrelevant": [...], "missing": [...]}
    reasons: list = field(default_factory=list)  # outcome reasons
    id: str = ""
    created: float = 0.0
    schema_version: int = SCHEMA_VERSION

    def body(self) -> dict:
        keys = ("tools", "usage_ids", "tests", "review", "acceptance", "evidence", "context_feedback", "reasons")
        return {k: getattr(self, k) for k in keys}

    def to_dict(self) -> dict:
        return asdict(self)


class ExperienceStore:
    """Experience rows for one project scope. Another project's rows are never returned (project isolation)."""

    def __init__(self, ledger, project: str):
        if not project:
            raise ExperienceError("an experience store needs a project scope")
        self.ledger = ledger
        self.db = ledger.db
        self.project = project
        self.db.executescript(SCHEMA)

    @classmethod
    def for_config(cls, ledger, config) -> "ExperienceStore":
        return cls(ledger, project_scope(config))

    # ------------------------------------------------------------------ write
    def put(self, exp: Experience) -> str:
        """Insert or replace by (project, source_key): recording the same attempt twice keeps one row."""
        if exp.project != self.project:
            raise ExperienceError(f"experience for project {exp.project!r} can't go to {self.project!r}")
        if exp.provenance not in PROVENANCE or exp.verification not in VERIFICATION:
            raise ExperienceError("unknown provenance or verification status")
        if exp.provenance != "ledger" and exp.verification == "verified":
            exp.verification = "unverified"  # only ledger-derived evidence can be verified
        old = self.db.execute(
            "SELECT id, created FROM m4_experiences WHERE project=? AND source_key=?", (self.project, exp.source_key)
        ).fetchone()
        exp.id = old["id"] if old else "exp-" + uuid.uuid4().hex[:12]  # ids are never caller-chosen
        exp.created = old["created"] if old else (exp.created or time.time())
        cols = ["id", "schema_version", "project", "repo", "task_id", "source_key", *COLUMNS, "provenance"]
        cols += ["verification", "body", "created"]
        vals = [getattr(exp, c) for c in cols[:-2]] + [json.dumps(exp.body(), sort_keys=True), exp.created]
        self.db.execute(
            f"INSERT OR REPLACE INTO m4_experiences({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals
        )
        return exp.id

    def delete(self, exp_id: str) -> bool:
        n = self.db.execute("DELETE FROM m4_experiences WHERE id=? AND project=?", (exp_id, self.project)).rowcount
        if n:
            self.db.execute("DELETE FROM m4_feedback WHERE experience_id=?", (exp_id,))
        return bool(n)

    def set_verification(self, exp_id: str, status: str) -> None:
        if status not in VERIFICATION:
            raise ExperienceError(f"verification must be one of {', '.join(VERIFICATION)}")
        row = self._row(exp_id)
        if status == "verified" and row["provenance"] != "ledger":
            raise ExperienceError("only ledger-derived experiences can be verified")
        self.db.execute("UPDATE m4_experiences SET verification=? WHERE id=?", (status, exp_id))

    # ------------------------------------------------------------------ read
    def _row(self, exp_id: str):
        row = self.db.execute(
            "SELECT * FROM m4_experiences WHERE id=? AND project=?", (exp_id, self.project)
        ).fetchone()
        if row is None:
            raise ExperienceError(f"no experience {exp_id} in this project")
        return row

    @staticmethod
    def _from_row(row) -> Experience:
        data = {k: row[k] for k in row.keys() if k not in ("body",)}
        data.update(json.loads(row["body"]))
        return Experience(**{k: v for k, v in data.items() if k in Experience.__dataclass_fields__})

    def get(self, exp_id: str) -> Experience:
        return self._from_row(self._row(exp_id))

    def by_task(self, task_id: str) -> list[Experience]:
        rows = self.db.execute(
            "SELECT * FROM m4_experiences WHERE project=? AND task_id=? ORDER BY created", (self.project, task_id)
        )
        return [self._from_row(r) for r in rows]

    def list(self, *, task_class: str | None = None, eligible_only: bool = False, limit: int = 10_000):
        sql, args = "SELECT * FROM m4_experiences WHERE project=?", [self.project]
        if task_class:
            sql, args = sql + " AND task_class=?", [*args, task_class]
        if eligible_only:
            sql += " AND provenance='ledger' AND verification='verified'"
        rows = self.db.execute(sql + " ORDER BY created DESC LIMIT ?", (*args, int(limit)))
        return [self._from_row(r) for r in rows]

    def eligible(self, **kw) -> list[Experience]:
        """Learning evidence: ledger-derived, verified, and not disputed by owner feedback."""
        out = []
        for e in self.list(eligible_only=True, **kw):
            fb = self.feedback(e.id)
            if any(f["value"] == "rejected" for f in fb) and e.outcome not in ("owner_rejected",):
                e.outcome = "owner_rejected"  # owner feedback outranks automated evidence
            out.append(e)
        return out

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM m4_experiences WHERE project=?", (self.project,)).fetchone()[0]

    def usage(self, exp: Experience) -> Usage:
        """Token totals from the referenced ledger rows (the ledger is the source of truth)."""
        total = Usage()
        ids = [int(i) for i in exp.usage_ids if str(i).isdigit()]
        if not ids:
            return total
        rows = self.db.execute(f"SELECT * FROM usage WHERE id IN ({','.join('?' * len(ids))})", ids)
        for r in rows:
            total = total + Usage(
                r["input_tokens"],
                r["output_tokens"],
                r["cache_read_tokens"],
                r["cache_write_tokens"],
                r["reasoning_tokens"],
                r["cost_usd"],
            )
        return total

    def export(self, path: Path | None = None) -> dict:
        data = {
            "schema_version": SCHEMA_VERSION,
            "project": self.project,
            "experiences": [e.to_dict() for e in self.list()],
            "feedback": [dict(r) for r in self._all_feedback()],
        }
        if path is not None:
            Path(path).write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        return data

    # ------------------------------------------------------------------ feedback
    def add_feedback(self, exp_id: str, actor: str, value: str, note: str = "", supersedes: int | None = None) -> int:
        if actor not in FEEDBACK_ACTORS:
            raise ExperienceError(f"feedback is accepted only from {', '.join(FEEDBACK_ACTORS)}, not {actor!r}")
        if value not in FEEDBACK_VALUES:
            raise ExperienceError(f"feedback value must be one of {', '.join(FEEDBACK_VALUES)}")
        self._row(exp_id)
        cur = self.db.execute(
            "INSERT INTO m4_feedback(experience_id, actor, value, note, supersedes, created) VALUES(?,?,?,?,?,?)",
            (exp_id, actor, value, (note or "")[:1000], supersedes, time.time()),
        )
        return cur.lastrowid

    def correct_feedback(self, feedback_id: int, actor: str, value: str, note: str = "") -> int:
        row = self.db.execute("SELECT * FROM m4_feedback WHERE id=?", (feedback_id,)).fetchone()
        if row is None:
            raise ExperienceError(f"no feedback {feedback_id}")
        return self.add_feedback(row["experience_id"], actor, value, note, supersedes=feedback_id)

    def feedback(self, exp_id: str) -> list[dict]:
        """Current feedback: superseded entries are left out."""
        rows = [dict(r) for r in self.db.execute("SELECT * FROM m4_feedback WHERE experience_id=?", (exp_id,))]
        replaced = {r["supersedes"] for r in rows if r["supersedes"]}
        return [r for r in rows if r["id"] not in replaced]

    def _all_feedback(self):
        return self.db.execute(
            "SELECT f.* FROM m4_feedback f JOIN m4_experiences e ON e.id = f.experience_id WHERE e.project=?",
            (self.project,),
        )


def project_scope(config) -> str:
    """The learning scope: the project name from `[project]` or the root folder name (same rule as M3 graph)."""
    name = str(config.table("project").get("name") or Path(config.root).name or "project")
    return name


def _first(vals):
    for v in vals:
        if v is not None:
            return v
    return None


def from_task(ledger, config, task_id: str, **context) -> Experience:
    """Build an experience from one ledger task: steps, gates, usage rows and events.

    `context` may add facts the ledger doesn't hold (agent, skill, workflow, retrieval strategy, ...), and
    `outcome_evidence` adds verification evidence (security_ok, regression, owner) for `outcome.evaluate`.
    The outcome and failure class are filled by `outcome.evaluate` and `failure.classify`.
    """
    from . import __version__
    from .failure import classify as classify_failure
    from .outcome import evaluate, evidence_from_ledger
    from .routing_policy import signals

    task = ledger.task(task_id)
    if task is None:
        raise ExperienceError(f"no task {task_id} in the ledger")
    spec = json.loads(task["spec"] or "{}")
    steps = [dict(s) for s in ledger.steps(task_id)]
    usage = [dict(r) for r in ledger.db.execute("SELECT * FROM usage WHERE task_id=? ORDER BY id", (task_id,))]
    sig = signals(spec.get("objective", ""), from_repository=True)
    sens = classify(spec.get("objective", "")).level
    authors = [s for s in steps if s["name"] in ("author", "fix", "text", "ask")] or steps
    attempts = max((s["attempt"] for s in authors), default=0)
    ev = evidence_from_ledger(ledger, task_id)
    ev.update(context.pop("outcome_evidence", None) or {})
    verdict = evaluate(ev)
    errors = " ".join(str(s.get("detail") or "") for s in steps if s["status"] not in ("done", "passed"))
    fail = classify_failure(errors, ev) if verdict.success is False else None  # only real failures are classified
    exp = Experience(
        project=project_scope(config),
        source_key=f"task:{task_id}",
        task_id=task_id,
        task_class=_first(r.get("task_class") for r in usage) or f"{sig.intent}:{sig.complexity}",
        intent=sig.intent,
        complexity=sig.complexity,
        risk=spec.get("risk") or sig.risk,
        sensitivity=sens,
        domain=context.pop("domain", "software"),
        runtime_version=__version__,
        repo_commit=task["base_commit"],
        provider=_first(r.get("provider") for r in reversed(usage)) or _first(s["provider"] for s in authors),
        model=_first(r.get("model") for r in reversed(usage)),
        effort=_first(r.get("effort") for r in reversed(usage)),
        mode=_first(r.get("mode") for r in reversed(usage)),
        billing_mode=_first(r.get("billing_mode") for r in reversed(usage)),
        duration_s=_sum([r.get("duration_s") for r in usage]),
        retries=max(attempts - 1, 0) if authors else None,
        compactions=_sum([r.get("compactions") for r in usage]),
        usage_ids=[r["id"] for r in usage],
        tests={"passed": ev.get("tests_passed"), "failed": ev.get("tests_failed")} if ev.get("gates") else {},
        review={"verdict": ev.get("review")} if ev.get("review") else {},
        acceptance={"accepted": "owner_accepted", "rejected": "owner_rejected"}.get(ev.get("owner") or ""),
        evidence=[f"ledger:task/{task_id}"],
        outcome=verdict.outcome,
        reasons=verdict.reasons,
        failure_category=fail.category if fail else None,
        failure_fingerprint=fail.fingerprint if fail else None,
        provenance="ledger",
        verification="verified" if verdict.verified else "unverified",
    )
    for k, v in context.items():
        if k in Experience.__dataclass_fields__ and k not in ("project", "provenance", "verification", "id"):
            setattr(exp, k, v)
    return exp


def _sum(vals):
    vals = [v for v in vals if v is not None]
    return round(sum(vals), 3) if vals else None


def sync(ledger, config, statuses=("completed", "awaiting_approval", "failed", "cancelled", "paused")) -> dict:
    """Record every finished ledger task that has no experience yet. Never touches the ledger's own rows."""
    store = ExperienceStore.for_config(ledger, config)
    have = {r[0] for r in ledger.db.execute("SELECT task_id FROM m4_experiences WHERE project=?", (store.project,))}
    added = []
    for t in ledger.tasks():
        if t["status"] in statuses and t["id"] not in have and not str(t["id"]).startswith("ask-"):
            added.append(store.put(from_task(ledger, config, t["id"])))
    return {"added": len(added), "total": store.count()}
