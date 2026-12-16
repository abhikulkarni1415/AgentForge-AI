"""Context compaction and anti-thrashing controller (M2 spec 10A). Deterministic; standard library only.

One `Lifecycle` per session. It never runs a provider command itself: `observe()` returns an action for the caller.

State machine::

    normal -> pressure -> checkpoint -> compact -> validate -> normal
                 |                                    |
                 +--- rapid refill / failed validation +--> recovery -> (bounded) -> paused

Metrics carry provenance: `reported` (provider usage or native event), `estimated` (Nexora-composed context) or
`unknown`. Unknown utilization never triggers compaction by message count; the controller waits for a real signal.

Ownership: `nexora` context (composed prompts, API conversations) can be compacted by Nexora. `provider` context
(a CLI agent's own session) cannot: the controller then recommends a checkpoint plus a fresh session, which needs
owner approval; it never clears a provider session or switches provider by itself.

Checkpoints are atomic (one SQLite transaction in the existing ledger plus an atomic JSON copy), versioned and
hashed. A failed checkpoint write pauses the session; context is never discarded without a checkpoint.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

STATES = ("normal", "pressure", "checkpoint", "compact", "validate", "recovery", "paused")
CHECKPOINT_SCHEMA = 1


@dataclass
class Policy:
    high_water: float = 0.75
    target: float = 0.35
    hysteresis: float = 0.10
    cooldown_turns: int = 2
    max_attempts: int = 2  # compactions per pressure episode before recovery
    max_recovery: int = 2  # recovery attempts before pausing
    thrash_refill_turns: int = 3
    thrash_cycles: int = 3
    rapid_growth: float = 0.25  # utilization gained per turn that counts as rapid refill
    output_reserve: float = 0.10
    auto: bool = True

    @classmethod
    def from_config(cls, config, model_key: str | None = None) -> "Policy":
        table = config.table("context") if hasattr(config, "table") else {}
        per_model = table.get("models", {}).get(model_key, {}) if model_key else {}
        vals = {**{k: v for k, v in table.items() if k in cls.__dataclass_fields__}, **per_model}
        p = cls(**{k: v for k, v in vals.items() if k in cls.__dataclass_fields__})
        if not (0 < p.target < p.high_water < 1):
            raise ValueError("context thresholds need 0 < target < high_water < 1")
        return p


@dataclass
class Turn:
    n: int
    used: int | None
    limit: int | None
    provenance: str  # reported | estimated | unknown

    @property
    def utilization(self) -> float | None:
        if self.used is None or not self.limit:
            return None
        return self.used / self.limit


@dataclass
class Lifecycle:
    key: str
    ownership: str = "nexora"  # nexora | provider
    policy: Policy = field(default_factory=Policy)
    state: str = "normal"
    turns: list = field(default_factory=list)
    compactions: list = field(default_factory=list)  # {"turn", "source", "pre", "post", "provenance", "id"}
    cycles: list = field(default_factory=list)  # refill turns per compaction cycle
    attempts: int = 0
    recovery_attempts: int = 0
    batch_factor: float = 1.0
    context_cap: int | None = None  # Nexora-owned prompts are kept under this after a compaction
    allow_oversized_reads: bool = True
    last_compacted_hash: str | None = None
    last_checkpoint: dict | None = None
    last_event: dict | None = None
    seen_event_ids: list = field(default_factory=list)

    # --- observation ---

    def observe(self, n: int, used: int | None, limit: int | None, provenance: str, native: list | None = None) -> dict:
        """Record one turn; return the action the caller should take."""
        for ev in native or []:
            self._native(ev, n)
        t = Turn(n, used, limit, provenance if used is not None else "unknown")
        self.turns.append(asdict(t))
        self.turns = self.turns[-50:]
        u = t.utilization
        if self.state == "paused":
            return self._act("pause", "session is paused; resume from the checkpoint manually")
        if u is None:
            return self._act("none", "utilization unknown; no compaction by message count")
        if self._thrashing():
            return self._recover(
                n,
                "context refilled within "
                f"{self.policy.thrash_refill_turns} turns for {self.policy.thrash_cycles} cycles",
            )
        if self.state == "recovery":
            if u < self.policy.high_water - self.policy.hysteresis:
                self.state, self.attempts = "normal", 0
                return self._act("none", "recovered below the high-water mark")
            return self._recover(n, "still above the high-water mark in recovery")
        early = self._rapid_refill(n)
        if u >= self.policy.high_water or early:
            if self._in_cooldown(n):
                return self._act("none", "pressure, but a compaction happened within the cooldown")
            if self.attempts >= self.policy.max_attempts:
                return self._recover(n, f"{self.attempts} compactions did not relieve pressure")
            self.state = "pressure"
            why = (
                "rapid refill after the last compaction"
                if early and u < self.policy.high_water
                else (f"utilization {u:.0%} >= high water {self.policy.high_water:.0%} ({t.provenance})")
            )
            if not self.policy.auto:
                return self._act("warn", why + "; auto-compaction is off")
            if self.ownership == "provider":
                return self._act(
                    "recommend_fresh_session",
                    why + "; provider-owned context: checkpoint, then a fresh session needs owner approval",
                )
            return self._act("checkpoint_and_compact", why, target_tokens=int(self.policy.target * (limit or 0)))
        if u < self.policy.high_water - self.policy.hysteresis:
            self.state, self.attempts = "normal", 0  # pressure relieved
        return self._act("none", "within budget")

    def _native(self, ev: dict, n: int) -> None:
        eid = ev.get("id") or f"{ev.get('type')}:{ev.get('turn', n)}:{ev.get('pre_tokens')}"
        if eid in self.seen_event_ids:
            return  # duplicate event
        self.seen_event_ids = (self.seen_event_ids + [eid])[-100:]
        self._add_compaction(
            {
                "turn": n,
                "source": "native",
                "pre": ev.get("pre_tokens"),
                "post": None,
                "provenance": "reported",
                "id": eid,
            }
        )
        self.last_event = {"type": "native_compaction", "turn": n, "pre_tokens": ev.get("pre_tokens")}

    def _add_compaction(self, rec: dict) -> None:
        """A refill cycle is the number of turns between two consecutive compactions, native or Nexora."""
        if self.compactions:
            self.cycles.append(rec["turn"] - self.compactions[-1]["turn"])
            self.cycles = self.cycles[-20:]
        self.compactions.append(rec)
        self.compactions = self.compactions[-50:]

    def _thrashing(self) -> bool:
        k = self.policy.thrash_cycles
        recent = self.cycles[-k:]
        return len(recent) >= k and all(c <= self.policy.thrash_refill_turns for c in recent)

    def _rapid_refill(self, n: int) -> bool:
        if not self.compactions:
            return False
        since = self.compactions[-1]["turn"]
        pts = [t for t in self.turns if t["n"] > since and t["used"] is not None and t["limit"]]
        if len(pts) < 3:
            return False  # two consecutive growth steps are needed: one jump is not a reliable signal
        u = [p["used"] / p["limit"] for p in pts[-3:]]
        return u[2] - u[1] >= self.policy.rapid_growth and u[1] - u[0] >= self.policy.rapid_growth

    def _in_cooldown(self, n: int) -> bool:
        return bool(self.compactions) and n - self.compactions[-1]["turn"] < self.policy.cooldown_turns

    def _recover(self, n: int, why: str) -> dict:
        if self.recovery_attempts >= self.policy.max_recovery:
            self.state = "paused"
            return self._act(
                "pause",
                why + "; recovery limit reached. Next: review the checkpoint and resume in a "
                "fresh session (`agentforge context resume`)",
            )
        self.state = "recovery"
        self.recovery_attempts += 1
        self.batch_factor = max(0.125, self.batch_factor / 2)
        self.allow_oversized_reads = False
        self.cycles = []  # the recovery is a new start
        return self._act("recover", why, batch_factor=self.batch_factor)

    def _act(self, action: str, reason: str, **extra) -> dict:
        out = {"action": action, "reason": reason, "state": self.state, **extra}
        if action != "none":
            self.last_event = {"type": action, "reason": reason, "ts": time.time()}
        return out

    # --- compaction bookkeeping ---

    def should_compact(self, content: str) -> bool:
        """False when this exact content was already compacted: no repeated summarization of unchanged text."""
        return _sha(content) != self.last_compacted_hash

    def record_compaction(self, n: int, pre: int, post: int, content: str, provenance: str = "estimated") -> None:
        self.attempts += 1
        self.last_compacted_hash = _sha(content)
        self._add_compaction(
            {"turn": n, "source": "nexora", "pre": pre, "post": post, "provenance": provenance, "id": f"nx:{n}"}
        )
        self.state = "validate"

    def validated(self, ok: bool, n: int) -> dict:
        if ok:
            self.state = "normal"
            return self._act("resume", "compaction validated")
        return self._recover(n, "compaction failed validation")

    def status(self) -> dict:
        last = self.turns[-1] if self.turns else None
        return {
            "key": self.key,
            "ownership": self.ownership,
            "state": self.state,
            "auto": self.policy.auto,
            "utilization": (last["used"] / last["limit"])
            if last and last["used"] is not None and last["limit"]
            else None,
            "metric_provenance": last["provenance"] if last else "unknown",
            "compactions": len(self.compactions),
            "refill_cycles": list(self.cycles),
            "last_event": self.last_event,
            "checkpoint": self.last_checkpoint,
            "batch_factor": self.batch_factor,
            "context_cap": self.context_cap,
            "oversized_reads": self.allow_oversized_reads,
            "native_compaction": "observed" if any(c["source"] == "native" for c in self.compactions) else "not seen",
        }

    # --- persistence ---

    def save(self, state_dir: Path) -> None:
        path = Path(state_dir) / "context" / f"{_safe(self.key)}.json"
        _atomic_write(path, json.dumps(asdict(self), indent=2, sort_keys=True, default=str))

    @classmethod
    def load(cls, state_dir: Path, key: str, policy: Policy | None = None, ownership: str = "nexora") -> "Lifecycle":
        path = Path(state_dir) / "context" / f"{_safe(key)}.json"
        if not path.exists():
            return cls(key=key, ownership=ownership, policy=policy or Policy())
        data = json.loads(path.read_text(encoding="utf-8"))
        saved = data.pop("policy", {}) or {}
        pol = replace(policy) if policy is not None else Policy(**saved)
        if policy is not None and "auto" in saved:
            pol.auto = bool(saved["auto"])  # the session's own on/off switch wins over the config default
        known = set(cls.__dataclass_fields__)
        return cls(policy=pol, **{k: v for k, v in data.items() if k in known})


# --- checkpoints ---


class CheckpointError(RuntimeError):
    pass


CHECKPOINT_FIELDS = (
    "objective",
    "requirements",
    "approvals",
    "branch",
    "head",
    "worktree",
    "changed_files",
    "verified_facts",
    "hypotheses",
    "failed_attempts",
    "test_evidence",
    "completed_steps",
    "pending_tasks",
    "next_step",
)

_TABLE = """CREATE TABLE IF NOT EXISTS checkpoints(
  id INTEGER PRIMARY KEY, key TEXT NOT NULL, version INTEGER NOT NULL, sha256 TEXT NOT NULL, body TEXT NOT NULL,
  ts REAL, UNIQUE(key, version))"""


def make_checkpoint(key: str, **fields_) -> dict:
    bad = set(fields_) - set(CHECKPOINT_FIELDS)
    if bad:
        raise CheckpointError(f"unknown checkpoint fields: {sorted(bad)}")
    if not fields_.get("objective"):
        raise CheckpointError("a checkpoint needs the task objective")
    body = {f: fields_.get(f) for f in CHECKPOINT_FIELDS}
    for f in (
        "requirements",
        "approvals",
        "changed_files",
        "verified_facts",
        "hypotheses",
        "failed_attempts",
        "test_evidence",
        "completed_steps",
        "pending_tasks",
    ):
        body[f] = list(body[f] or [])
    body.update(schema=CHECKPOINT_SCHEMA, key=key, created=time.time())
    return body


def save_checkpoint(ledger, state_dir: Path, cp: dict, fail_after_db: bool = False) -> dict:
    """Store atomically: ledger row (transaction) and JSON copy (temp file + rename). Returns {version, sha256}."""
    canonical = json.dumps(cp, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    try:
        ledger.db.execute(_TABLE)
        ledger.db.execute("BEGIN IMMEDIATE")
        row = ledger.db.execute("SELECT MAX(version) FROM checkpoints WHERE key=?", (cp["key"],)).fetchone()
        version = (row[0] or 0) + 1
        ledger.db.execute(
            "INSERT INTO checkpoints(key,version,sha256,body,ts) VALUES(?,?,?,?,?)",
            (cp["key"], version, digest, canonical, time.time()),
        )
        path = Path(state_dir) / "checkpoints" / _safe(cp["key"]) / f"v{version}.json"
        if fail_after_db:
            raise OSError("simulated write failure")
        _atomic_write(
            path,
            json.dumps({"sha256": digest, "version": version, "checkpoint": cp}, indent=2, sort_keys=True, default=str),
        )
        ledger.db.execute("COMMIT")
    except Exception as exc:  # noqa: BLE001 - any failure aborts the checkpoint as a whole
        try:
            ledger.db.execute("ROLLBACK")
        except Exception:  # noqa: BLE001, S110 - no transaction open
            pass
        raise CheckpointError(f"checkpoint not saved: {exc}") from exc
    ledger.event(None, "context.checkpoint", key=cp["key"], version=version, sha256=digest)
    return {"version": version, "sha256": digest, "path": str(path)}


def load_checkpoint(ledger, key: str, version: int | None = None) -> tuple[dict, dict]:
    ledger.db.execute(_TABLE)
    q = "SELECT * FROM checkpoints WHERE key=? " + ("AND version=?" if version else "ORDER BY version DESC LIMIT 1")
    row = ledger.db.execute(q, (key, version) if version else (key,)).fetchone()
    if row is None:
        raise CheckpointError(f"no checkpoint for {key!r}")
    return json.loads(row["body"]), {"version": row["version"], "sha256": row["sha256"], "body": row["body"]}


def validate_checkpoint(
    cp: dict, meta: dict, repo_head: str | None = None, worktree_exists: bool = True, max_age_s: float | None = None
) -> list[str]:
    """Problems that block an automatic resume; an empty list means safe to resume."""
    issues = []
    if hashlib.sha256(meta["body"].encode("utf-8")).hexdigest() != meta["sha256"]:
        issues.append("integrity check failed (sha256 mismatch)")
    if cp.get("schema") != CHECKPOINT_SCHEMA:
        issues.append(f"unsupported checkpoint schema {cp.get('schema')!r}")
    if not cp.get("objective"):
        issues.append("objective missing")
    if repo_head is not None and cp.get("head") and cp["head"] != repo_head:
        issues.append(f"stale: repository HEAD is {repo_head[:10]}, checkpoint has {cp['head'][:10]}")
    if not worktree_exists:
        issues.append("worktree is missing")
    if max_age_s is not None and time.time() - float(cp.get("created") or 0) > max_age_s:
        issues.append("checkpoint is older than the allowed age")
    return issues


def resume_plan(ledger, cp: dict, meta: dict) -> dict:
    """Idempotent: the same checkpoint version is resumed once; later calls return `already_resumed`."""
    marker = f"{cp['key']}@v{meta['version']}"
    done = ledger.db.execute(
        "SELECT 1 FROM events WHERE type='context.resumed' AND data LIKE ?", (f'%"{marker}"%',)
    ).fetchone()
    if done:
        return {"status": "already_resumed", "marker": marker}
    ledger.event(None, "context.resumed", marker=marker)
    completed = set(cp.get("completed_steps") or [])
    return {
        "status": "resumed",
        "marker": marker,
        "pending": [t for t in cp.get("pending_tasks") or [] if t not in completed],
        "prompt": resume_prompt(cp),
    }


def resume_prompt(cp: dict) -> str:
    """A compact handoff for a fresh session. Verified facts and hypotheses stay separate."""

    def block(title, items):
        return f"{title}:\n" + "\n".join(f"- {i}" for i in items) if items else ""

    parts = [
        f"Objective: {cp['objective']}",
        block("Requirements (unchanged, all still apply)", cp.get("requirements")),
        block("Approvals already given", cp.get("approvals")),
        f"Repository: branch {cp.get('branch') or '?'}, HEAD {cp.get('head') or '?'}, "
        f"worktree {cp.get('worktree') or '?'}",
        block("Changed files", cp.get("changed_files")),
        block("Verified facts", cp.get("verified_facts")),
        block("Hypotheses (not verified)", cp.get("hypotheses")),
        block("Failed attempts (do not repeat)", cp.get("failed_attempts")),
        block("Test evidence", cp.get("test_evidence")),
        block("Completed steps (do not redo)", cp.get("completed_steps")),
        block("Pending", cp.get("pending_tasks")),
        f"Exact next step: {cp.get('next_step') or '?'}",
    ]
    return "\n\n".join(p for p in parts if p)


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _safe(key: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in key)[:80] or "default"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
