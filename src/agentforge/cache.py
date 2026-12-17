"""Analysis cache (M2 Phase 9). Separate from provider prompt caching (2A.5); standard library only.

Only read-only results are cacheable (`KINDS`). Side-effecting operations (edits, commits, pushes, deployments,
payments, deletions) are never stored, so they can never be replayed from the cache.

The key is a sha256 of every material input: project, intent, instructions, acceptance criteria, provider/model
settings, tool versions, index version, security policy, and the content hashes of the files the result depends on.
On every read the dependency files are hashed again; any change (or a missing file) is a miss and the entry is
removed. Entries can also expire (external information). Exact match only: semantic similarity is never treated as
equivalence (semantic caching is deferred).

Hits, misses, invalidations, estimated tokens saved and lookup overhead are recorded for the evaluation.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from .context import estimate_tokens
from .index import INDEX_VERSION, dependency_hash

KINDS = ("analysis", "retrieval", "summary", "review_notes", "plan_draft")
FORBIDDEN = ("edit", "commit", "push", "merge", "deploy", "payment", "delete", "publish", "run")

SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis_cache(
  key TEXT PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL, deps TEXT NOT NULL, value TEXT NOT NULL,
  created REAL, expires_at REAL, hits INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS cache_stats(
  project TEXT NOT NULL, kind TEXT NOT NULL, hits INTEGER DEFAULT 0, misses INTEGER DEFAULT 0,
  invalidations INTEGER DEFAULT 0, tokens_saved INTEGER DEFAULT 0, overhead_s REAL DEFAULT 0,
  PRIMARY KEY(project, kind));
"""


class CacheRefused(ValueError):
    pass


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


class AnalysisCache:
    def __init__(self, ledger, project_root: Path):
        self.db = ledger.db
        self.root = Path(project_root).resolve()
        self.project = str(self.root)
        self.db.executescript(SCHEMA)

    def _deps(self, paths) -> dict:
        return {rel: dependency_hash(self.root, rel) for rel in sorted(set(paths))}

    def key(self, kind: str, intent: str, deps: dict, **material) -> str:
        if kind not in KINDS:
            word = next((w for w in FORBIDDEN if w in kind.lower()), None)
            why = f"'{kind}' looks side-effecting ({word})" if word else f"'{kind}' is not a cacheable kind"
            raise CacheRefused(why + f"; cacheable kinds: {', '.join(KINDS)}")
        body = {
            "project": self.project,
            "kind": kind,
            "intent": intent,  # exact text: case or wording changes are different requests
            "deps": deps,
            "index_version": INDEX_VERSION,
            **{k: material.get(k) for k in sorted(material)},
        }
        return hashlib.sha256(_canon(body).encode("utf-8")).hexdigest()

    def get(self, kind: str, intent: str, paths, *, snapshot=None, **material):
        t0 = time.monotonic()
        deps = self._deps(paths) if snapshot is None else snapshot
        k = self.key(kind, intent, deps, **material)
        row = self.db.execute("SELECT * FROM analysis_cache WHERE key=?", (k,)).fetchone()
        value, outcome = None, "misses"
        if row is not None:
            expired = row["expires_at"] is not None and row["expires_at"] < time.time()
            if expired:
                self.db.execute("DELETE FROM analysis_cache WHERE key=?", (k,))
                outcome = "invalidations"
            else:
                value = json.loads(row["value"])
                outcome = "hits"
                self.db.execute("UPDATE analysis_cache SET hits=hits+1 WHERE key=?", (k,))
        saved = estimate_tokens(_canon(value)) if value is not None else 0
        self._stat(kind, outcome, saved, time.monotonic() - t0)
        return value

    def put(
        self, kind: str, intent: str, paths, value, ttl_s: float | None = None, *, snapshot=None, **material
    ) -> str | None:
        deps = self._deps(paths)
        if snapshot is not None and snapshot != deps:
            return None
        k = self.key(kind, intent, deps, **material)
        self.db.execute(
            "INSERT OR REPLACE INTO analysis_cache(key,project,kind,deps,value,created,expires_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (k, self.project, kind, _canon(deps), _canon(value), time.time(), time.time() + ttl_s if ttl_s else None),
        )
        return k

    def invalidate_paths(self, changed: list[str]) -> int:
        """Drop entries depending on any of these paths (for example after a commit or a branch switch)."""
        if not changed:
            return 0
        touched = set(changed)
        n = 0
        for row in self.db.execute(
            "SELECT key, kind, deps FROM analysis_cache WHERE project=?", (self.project,)
        ).fetchall():
            if touched.intersection(json.loads(row["deps"])):
                self.db.execute("DELETE FROM analysis_cache WHERE key=?", (row["key"],))
                self._stat(row["kind"], "invalidations", 0, 0)
                n += 1
        return n

    def clear(self) -> int:
        return self.db.execute("DELETE FROM analysis_cache WHERE project=?", (self.project,)).rowcount

    def _stat(self, kind, outcome, saved, overhead):
        self.db.execute("INSERT OR IGNORE INTO cache_stats(project,kind) VALUES(?,?)", (self.project, kind))
        self.db.execute(
            f"UPDATE cache_stats SET {outcome}={outcome}+1, tokens_saved=tokens_saved+?, overhead_s=overhead_s+? "
            "WHERE project=? AND kind=?",
            (saved, overhead, self.project, kind),
        )

    def stats(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM cache_stats WHERE project=?", (self.project,)).fetchall()
        return [dict(r) | {"tokens_saved_provenance": "estimated"} for r in rows]
