"""Append-only SQLite ledger: tasks, steps, usage, gates, events and handoffs."""

from __future__ import annotations

import fnmatch
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .usage import USAGE_VERSION, Usage, completeness, provenance

# Words that say nothing about what a handoff is about: common English, generic task verbs and the
# boilerplate that every handoff body contains (see handoff.build_handoff).
STOP_WORDS = frozenset(
    """
    the and for with from into onto this that these those then than there their them they its was were
    are has have had not but all any can could should would will must may might also only just more most
    very such each other some our your you yes when where which what who why how out use used using via
    per off new old now one two get set let make makes made add adds added adding fix fixes fixed fixing
    update updates updated change changes changed changing remove removed improve ensure need needs want
    task tasks objective files file gates gate review reviewer agent summary completed complete pass passed
    fail failed failing risk low medium high none run runs verified awaiting human merge coding research
    approve approved request requested
    """.split()
)
HANDOFF_CANDIDATES = 20  # FTS rows examined before the relevance rules
HANDOFF_RANK_RATIO = 0.5  # keep term-only matches scoring at least half the best match


def _tokens(text: str) -> list[str]:
    return "".join(c if c.isalnum() else " " for c in text.lower()).split()


def _meaningful(text: str) -> list[str]:
    seen: list[str] = []
    for t in _tokens(text):
        if len(t) > 2 and t not in STOP_WORDS and t not in seen:
            seen.append(t)
    return seen


def _fts_or(terms: list[str]) -> str:
    return " OR ".join(f'"{t}"' for t in terms[:20])


def _specific_scope(scope) -> list[str]:
    """Scope patterns that name something; catch-alls such as '**' say nothing about relevance."""
    return [p for p in scope if p.strip("/*. ")]


def _in_scope(files: str, patterns: list[str]) -> bool:
    for f in files.split():
        f = f.split(":", 1)[1] if ":" in f else f  # multirepo handoffs store 'repo:path'
        for pat in patterns:
            if fnmatch.fnmatch(f, pat) or f.startswith(pat.rstrip("/") + "/"):
                return True
    return False


SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, idem TEXT NOT NULL, spec TEXT NOT NULL, status TEXT NOT NULL,
  branch TEXT, worktree TEXT, base_commit TEXT, tags TEXT, created REAL, updated REAL);
CREATE INDEX IF NOT EXISTS tasks_idem ON tasks(idem);
CREATE TABLE IF NOT EXISTS steps(
  id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, name TEXT NOT NULL, attempt INTEGER NOT NULL,
  status TEXT NOT NULL, provider TEXT, session_id TEXT, commit_sha TEXT, detail TEXT,
  started REAL, ended REAL, session_context TEXT);
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, step_id INTEGER, provider TEXT, model TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
  cache_write_tokens INTEGER, reasoning_tokens INTEGER, cost_usd REAL, measured INTEGER,
  raw TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS gates(
  id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, step_id INTEGER, name TEXT, command TEXT,
  exit_code INTEGER, passed INTEGER, output_tail TEXT, seconds REAL, ts REAL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, task_id TEXT, type TEXT NOT NULL, data TEXT, ts REAL);
CREATE VIRTUAL TABLE IF NOT EXISTS handoffs USING fts5(
  task_id UNINDEXED, commit_sha UNINDEXED, files, body, ts UNINDEXED);
"""


class Ledger:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        # Two processes (a background run and a status call) can open a new ledger at the same moment.
        # Switching to WAL needs a moment of exclusive access, which SQLite reports as "locked" without waiting.
        for attempt in range(50):
            try:
                self.db.executescript(SCHEMA)
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or attempt == 49:
                    raise
                time.sleep(0.1)
        self._migrate()

    def _migrate(self) -> None:
        """Add columns introduced after a ledger was created. Old rows keep NULL there."""
        self._add_columns("steps", (("session_context", "TEXT"),))
        self._add_columns(
            "usage",
            (
                ("usage_raw", "TEXT"),
                ("reported_cost_usd", "REAL"),
                ("usage_version", "INTEGER"),
                # USAGE_VERSION 3
                ("attempt_id", "TEXT"),
                ("auth_mode", "TEXT"),
                ("billing_mode", "TEXT"),
                ("provenance", "TEXT"),
                ("completeness", "TEXT"),
                # USAGE_VERSION 4 (M2): routing and context facts; NULL = unknown
                ("effort", "TEXT"),
                ("mode", "TEXT"),
                ("task_class", "TEXT"),
                ("ttfo_s", "REAL"),
                ("duration_s", "REAL"),
                ("context_window", "INTEGER"),
                ("num_turns", "INTEGER"),
                ("compactions", "INTEGER"),
                ("compact_pre_tokens", "INTEGER"),
            ),
        )

    def _add_columns(self, table, columns):
        have = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
        for col, kind in columns:
            if col not in have:
                try:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
                except sqlite3.OperationalError as exc:  # another process added it first
                    if "duplicate column" not in str(exc):
                        raise

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def event(self, task_id: str | None, type_: str, **data) -> None:
        self.db.execute(
            "INSERT INTO events(task_id,type,data,ts) VALUES(?,?,?,?)",
            (task_id, type_, json.dumps(data, default=str), time.time()),
        )

    # tasks
    def create_task(self, spec, status: str = "queued") -> None:
        now = time.time()
        with self.tx() as db:
            db.execute(
                "INSERT INTO tasks(id,idem,spec,status,tags,created,updated) VALUES(?,?,?,?,?,?,?)",
                (spec.id, spec.idempotency_key, spec.to_json(), status, json.dumps(spec.tags), now, now),
            )
            self.event(spec.id, "task.created", status=status)

    def task(self, task_id: str):
        return self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()

    def task_by_idem(self, idem: str):
        return self.db.execute("SELECT * FROM tasks WHERE idem=? ORDER BY created DESC LIMIT 1", (idem,)).fetchone()

    def tasks(self):
        return self.db.execute("SELECT * FROM tasks ORDER BY created").fetchall()

    def update_task(self, task_id: str, **cols) -> None:
        cols["updated"] = time.time()
        keys = ", ".join(f"{k}=?" for k in cols)
        self.db.execute(f"UPDATE tasks SET {keys} WHERE id=?", (*cols.values(), task_id))
        if "status" in cols:
            self.event(task_id, "task.status", status=cols["status"])

    # steps
    def start_step(self, task_id: str, name: str, attempt: int, provider: str | None = None) -> int:
        cur = self.db.execute(
            "INSERT INTO steps(task_id,name,attempt,status,provider,started) VALUES(?,?,?,?,?,?)",
            (task_id, name, attempt, "running", provider, time.time()),
        )
        self.event(task_id, "step.started", step=name, attempt=attempt, provider=provider)
        return cur.lastrowid

    def finish_step(self, step_id: int, status: str, **cols) -> None:
        cols.update(status=status, ended=time.time())
        keys = ", ".join(f"{k}=?" for k in cols)
        self.db.execute(f"UPDATE steps SET {keys} WHERE id=?", (*cols.values(), step_id))
        row = self.db.execute("SELECT task_id,name FROM steps WHERE id=?", (step_id,)).fetchone()
        self.event(row["task_id"], "step.finished", step=row["name"], status=status)

    def steps(self, task_id: str):
        return self.db.execute("SELECT * FROM steps WHERE task_id=? ORDER BY id", (task_id,)).fetchall()

    # usage and gates
    def record_usage(
        self,
        task_id,
        step_id,
        provider,
        usage: Usage,
        model=None,
        raw=None,
        usage_raw: dict | None = None,
        resumed_session: str | None = None,
        cumulative_cost: bool = False,
        attempt_id: str | None = None,
        auth_mode: str | None = None,
        billing_mode: str | None = None,
        facts: dict | None = None,
    ) -> float | None:
        """Record one provider call. Returns the cost stored for this call.

        A provider that reports a conversation's running cost on resume (Claude Code) has that figure kept as
        reported_cost_usd; cost_usd is this call's share: the difference to the previous call in the same session.
        Without that previous figure the share is unknown (None), never the cumulative total.

        Every row gets an attempt_id (a fresh one unless the caller passes its own). auth_mode and billing_mode
        are stored as given; None means unknown and stays NULL."""
        reported = usage.cost_usd
        cost = reported
        if cumulative_cost and resumed_session and reported is not None:
            prev = self.last_reported_cost(provider, resumed_session)
            cost = round(reported - prev, 10) if prev is not None and reported >= prev else None
        self.db.execute(
            "INSERT INTO usage(task_id,step_id,provider,model,input_tokens,output_tokens,"
            "cache_read_tokens,cache_write_tokens,reasoning_tokens,cost_usd,measured,raw,ts,"
            "usage_raw,reported_cost_usd,usage_version,attempt_id,auth_mode,billing_mode,provenance,completeness)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                task_id,
                step_id,
                provider,
                model,
                usage.input_tokens,
                usage.output_tokens,
                usage.cache_read_tokens,
                usage.cache_write_tokens,
                usage.reasoning_tokens,
                cost,
                int(usage.measured),
                raw,
                time.time(),
                json.dumps(usage_raw) if usage_raw else None,
                reported,
                USAGE_VERSION,
                attempt_id or uuid.uuid4().hex,
                auth_mode,
                billing_mode,
                provenance(usage),
                completeness(usage),
            ),
        )
        if facts:
            row_id = self.db.execute("SELECT last_insert_rowid()").fetchone()[0]
            self.set_usage_facts(row_id, **facts)
        return cost

    FACT_COLUMNS = (
        "effort",
        "mode",
        "task_class",
        "ttfo_s",
        "duration_s",
        "context_window",
        "num_turns",
        "compactions",
        "compact_pre_tokens",
    )

    def set_usage_facts(self, row_id: int, **facts) -> None:
        """Store v4 facts on a usage row. Unknown keys are rejected; None values stay NULL."""
        bad = set(facts) - set(self.FACT_COLUMNS)
        if bad:
            raise ValueError(f"unknown usage facts: {sorted(bad)}")
        cols = [k for k, v in facts.items() if v is not None]
        if cols:
            self.db.execute(
                f"UPDATE usage SET {', '.join(c + '=?' for c in cols)} WHERE id=?",
                (*[facts[c] for c in cols], row_id),
            )

    def last_reported_cost(self, provider: str, session_id: str) -> float | None:
        row = self.db.execute(
            "SELECT u.reported_cost_usd FROM usage u JOIN steps s ON s.id = u.step_id "
            "WHERE u.provider=? AND s.session_id=? AND u.reported_cost_usd IS NOT NULL ORDER BY u.id DESC LIMIT 1",
            (provider, session_id),
        ).fetchone()
        return row[0] if row else None

    def task_usage(self, task_id: str) -> Usage:
        total = Usage()
        for r in self.db.execute("SELECT * FROM usage WHERE task_id=?", (task_id,)):
            total = total + Usage(
                r["input_tokens"],
                r["output_tokens"],
                r["cache_read_tokens"],
                r["cache_write_tokens"],
                r["reasoning_tokens"],
                r["cost_usd"],
            )
        return total

    def unmeasured_runs(self, task_id: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM usage WHERE task_id=? AND measured=0", (task_id,)).fetchone()[0]

    def record_gate(self, task_id, step_id, name, command, exit_code, output, seconds) -> None:
        self.db.execute(
            "INSERT INTO gates(task_id,step_id,name,command,exit_code,passed,output_tail,seconds,ts)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (task_id, step_id, name, command, exit_code, int(exit_code == 0), output[-4000:], seconds, time.time()),
        )

    # handoffs
    def add_handoff(self, task_id: str, commit_sha: str | None, files: list[str], body: str) -> None:
        self.db.execute(
            "INSERT INTO handoffs(task_id,commit_sha,files,body,ts) VALUES(?,?,?,?,?)",
            (task_id, commit_sha, " ".join(files), body, time.time()),
        )

    def search_handoffs(self, query: str, limit: int = 3):
        """User-driven search: any meaningful word may match. Falls back to the raw words when every
        word is a stop word, so a person can still look up 'merge' or 'review'."""
        terms = _meaningful(query) or [t for t in _tokens(query) if len(t) > 2]
        if not terms:
            return []
        return self.db.execute(
            "SELECT task_id, commit_sha, files, body FROM handoffs WHERE handoffs MATCH ? ORDER BY rank LIMIT ?",
            (_fts_or(terms), limit),
        ).fetchall()

    def relevant_handoffs(self, objective: str, scope=(), limit: int = 3, exclude: str | None = None):
        """Handoffs worth putting in an author prompt. Deterministic, no AI call.

        A handoff qualifies when it changed a file inside a specific (non catch-all) scope pattern, or
        when it shares at least two meaningful words with the objective and its FTS rank is at least
        HANDOFF_RANK_RATIO of the best such match. Stop words never count."""
        terms = _meaningful(objective)
        patterns = _specific_scope(scope)
        query = terms + [t for p in patterns for t in _meaningful(p) if t not in terms]
        if not query:
            return []
        rows = self.db.execute(
            "SELECT task_id, commit_sha, files, body, rank FROM handoffs WHERE handoffs MATCH ? ORDER BY rank LIMIT ?",
            (_fts_or(query), HANDOFF_CANDIDATES),
        ).fetchall()
        by_scope, by_terms = [], []
        for r in rows:
            if exclude is not None and r["task_id"] == exclude:
                continue
            if patterns and _in_scope(r["files"], patterns):
                by_scope.append(r)
                continue
            words = set(_tokens(r["body"] + " " + r["files"]))
            if sum(t in words for t in terms) >= 2:
                by_terms.append(r)
        if by_terms:
            best = abs(by_terms[0]["rank"])  # bm25: more negative is better; rows are in rank order
            by_terms = [r for r in by_terms if abs(r["rank"]) >= HANDOFF_RANK_RATIO * best]
        return (by_scope + by_terms)[:limit]
