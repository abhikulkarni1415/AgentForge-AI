"""Local-first knowledge graph (M3 Phase 2). Standard library only: SQLite tables, no graph database.

Storage: `.agentforge/graph.sqlite3`, beside the M2 index. Like the index it is derived data: `graph rebuild`
recreates it from the index and git. Owner decisions and manual facts are the exception; `export` keeps them.

Model
- A node has a type (see NODE_TYPES; plugins may register more), a key unique within its namespace and type, a
  display name and JSON attributes. Its id is stable: sha1(namespace | type | key), so re-extraction finds the same
  node and edges keep pointing at it.
- An edge has a type (EDGE_TYPES; plugins may add more), a source node and a target node. Its id is
  sha1(namespace | type | src | dst | origin), where origin is the source file or document that asserted it.
- Namespace = "<project>/<repo>" for repository knowledge and "<project>" for project-level relations, so two
  repositories, two worktrees or two projects never mix (graph namespace isolation).
- Every node and edge carries provenance: `source` (file path, commit or document), `version` (blob hash or commit
  sha), `method` (how it was extracted), `status`, `confidence`, `sensitivity`, `created`, `updated` and, when it is
  no longer valid, `invalid` (the reason). Invalidation rule: everything whose `source` is a file is removed and
  re-extracted when that file's blob changes; everything is dropped when the extractor's parser or schema version
  changes.

Status keeps knowledge kinds apart (spec Phase 13):
- `verified`: a structural fact read from code, git or a tool (an `ast` definition, a resolved import, a commit).
- `inferred`: derived by a heuristic (name-based call resolution, an HTTP path match, a SQL table mention).
- `hypothesis`: proposed by a model or a person without evidence.
- `decision`: approved by the owner.
A write never lowers a `verified` or `decision` record to a weaker status (model output cannot overwrite verified
knowledge); it is stored as a separate `hypothesis` node instead (see `upsert_node`).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .sqlite_open import is_corruption, open_with_retry

GRAPH_SCHEMA_VERSION = 1

NODE_TYPES = {
    "project",
    "repository",
    "module",
    "file",
    "symbol",
    "function",
    "class",
    "interface",
    "api_endpoint",
    "db_table",
    "db_column",
    "migration",
    "configuration",
    "external_service",
    "business_rule",
    "requirement",
    "bug",
    "test",
    "commit",
    "architecture_decision",
    "agent",
    "skill",
    "workflow",
    "document",
    "domain_entity",
}
EDGE_TYPES = {
    "CONTAINS",
    "DEFINES",
    "IMPORTS",
    "CALLS",
    "REFERENCES",
    "DEPENDS_ON",
    "IMPLEMENTS",
    "EXTENDS",
    "EXPOSES",
    "QUERIES",
    "MODIFIES",
    "AFFECTS",
    "VALIDATES",
    "FIXES",
    "EXECUTES",
    "DOCUMENTS",
    "SUPERSEDES",
    "RELATED_TO",
}
STATUSES = ("verified", "inferred", "hypothesis", "decision")
_RANK = {"hypothesis": 0, "inferred": 1, "verified": 2, "decision": 3}
SENSITIVITY = ("public", "code", "secret")

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS nodes(
  id TEXT PRIMARY KEY, ns TEXT NOT NULL, type TEXT NOT NULL, key TEXT NOT NULL, name TEXT NOT NULL,
  source TEXT, version TEXT, method TEXT, status TEXT NOT NULL, confidence REAL, sensitivity TEXT NOT NULL,
  created REAL, updated REAL, invalid TEXT, attrs TEXT);
CREATE INDEX IF NOT EXISTS nodes_name ON nodes(ns, name);
CREATE INDEX IF NOT EXISTS nodes_type ON nodes(ns, type);
CREATE INDEX IF NOT EXISTS nodes_source ON nodes(ns, source);
CREATE TABLE IF NOT EXISTS edges(
  id TEXT PRIMARY KEY, ns TEXT NOT NULL, type TEXT NOT NULL, src TEXT NOT NULL, dst TEXT NOT NULL,
  source TEXT, version TEXT, method TEXT, status TEXT NOT NULL, confidence REAL, sensitivity TEXT NOT NULL,
  created REAL, updated REAL, invalid TEXT, attrs TEXT);
CREATE INDEX IF NOT EXISTS edges_src ON edges(src, type);
CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst, type);
CREATE INDEX IF NOT EXISTS edges_source ON edges(ns, source);
CREATE TABLE IF NOT EXISTS file_state(ns TEXT NOT NULL, path TEXT NOT NULL, blob TEXT, PRIMARY KEY(ns, path));
CREATE TABLE IF NOT EXISTS history(
  at REAL NOT NULL, ns TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, action TEXT NOT NULL, detail TEXT);
"""


class GraphError(ValueError):
    """A write that the graph refuses (unknown type, bad status, cross-namespace misuse)."""


def node_id(ns: str, type_: str, key: str) -> str:
    return hashlib.sha1(f"{ns}|{type_}|{key}".encode()).hexdigest()[:20]  # noqa: S324 - identity, not security


def edge_id(ns: str, type_: str, src: str, dst: str, origin: str | None) -> str:
    return hashlib.sha1(f"{ns}|{type_}|{src}|{dst}|{origin or ''}".encode()).hexdigest()[:20]  # noqa: S324


@dataclass
class Node:
    id: str
    ns: str
    type: str
    key: str
    name: str
    source: str | None = None
    version: str | None = None
    method: str | None = None
    status: str = "verified"
    confidence: float | None = None
    sensitivity: str = "code"
    created: float | None = None
    updated: float | None = None
    invalid: str | None = None
    attrs: dict = field(default_factory=dict)

    def ref(self) -> str:
        """A short citation: type, name and where it came from."""
        loc = self.source or "?"
        if self.attrs.get("line"):
            loc += f":{self.attrs['line']}"
        return f"{self.type} {self.name} [{loc}] ({self.status})"


@dataclass
class Edge:
    id: str
    ns: str
    type: str
    src: str
    dst: str
    source: str | None = None
    version: str | None = None
    method: str | None = None
    status: str = "verified"
    confidence: float | None = None
    sensitivity: str = "code"
    created: float | None = None
    updated: float | None = None
    invalid: str | None = None
    attrs: dict = field(default_factory=dict)


def _row(cls, r) -> Node | Edge:
    d = dict(r)
    d["attrs"] = json.loads(d.get("attrs") or "{}")
    return cls(**d)


class KnowledgeGraph:
    def __init__(self, path: Path, extra_node_types=(), extra_edge_types=()):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.node_types = set(NODE_TYPES) | set(extra_node_types)
        self.edge_types = set(EDGE_TYPES) | set(extra_edge_types)
        self.recovered = False
        try:
            open_with_retry(self._open, self._close_quietly)
        except sqlite3.DatabaseError as exc:
            if not is_corruption(exc):
                raise
            # Corrupted storage: keep the file for inspection and start empty; `graph rebuild` re-extracts.
            try:
                self.db.close()
            except Exception:  # noqa: BLE001 - the connection may not exist
                pass
            self.path.replace(self.path.with_name(self.path.name + f".corrupt-{int(time.time())}"))
            for extra in ("-wal", "-shm"):
                Path(str(self.path) + extra).unlink(missing_ok=True)
            open_with_retry(self._open, self._close_quietly)
            self.recovered = True
        ver = self.meta("schema_version")
        if ver is not None and int(ver) != GRAPH_SCHEMA_VERSION:
            self.clear()
        self.set_meta("schema_version", GRAPH_SCHEMA_VERSION)

    @classmethod
    def for_config(cls, config, plugins=None) -> "KnowledgeGraph":
        nt, et = set(), set()
        for p in plugins or ():
            nt |= set(p.entity_types)
            et |= set(p.relation_types)
        return cls(config.state_dir / "graph.sqlite3", nt, et)

    def _close_quietly(self) -> None:
        db = getattr(self, "db", None)
        if db is not None:
            db.close()

    def _open(self) -> None:
        self.db = sqlite3.connect(self.path, isolation_level=None, timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.execute("SELECT COUNT(*) FROM nodes").fetchone()

    def close(self) -> None:
        self.db.close()

    def meta(self, key: str) -> str | None:
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def set_meta(self, key: str, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, str(value)))

    def clear(self, ns: str | None = None) -> None:
        where, args = (" WHERE ns=?", (ns,)) if ns else ("", ())
        self.db.execute("BEGIN")
        for t in ("nodes", "edges", "file_state"):
            self.db.execute(f"DELETE FROM {t}{where}", args)  # noqa: S608 - fixed table names
        self.db.execute("COMMIT")

    # ------------------------------------------------------------------ writes
    def _log(self, ns, kind, ref, action, detail="") -> None:
        self.db.execute("INSERT INTO history VALUES(?,?,?,?,?,?)", (time.time(), ns, kind, ref, action, detail))

    def upsert_node(
        self,
        ns: str,
        type_: str,
        key: str,
        name: str | None = None,
        *,
        source: str | None = None,
        version: str | None = None,
        method: str = "manual",
        status: str = "verified",
        confidence: float | None = None,
        sensitivity: str = "code",
        attrs: dict | None = None,
    ) -> str:
        if type_ not in self.node_types:
            raise GraphError(f"unknown node type {type_!r}")
        if status not in STATUSES:
            raise GraphError(f"unknown status {status!r}")
        if sensitivity not in SENSITIVITY:
            raise GraphError(f"unknown sensitivity {sensitivity!r}")
        if not ns or not key:
            raise GraphError("a node needs a namespace and a key")
        nid = node_id(ns, type_, key)
        now = time.time()
        old = self.db.execute("SELECT status, created FROM nodes WHERE id=?", (nid,)).fetchone()
        if old is not None and _RANK[status] < _RANK[old["status"]] and old["status"] in ("verified", "decision"):
            # Never overwrite stronger knowledge with a weaker claim: keep the claim apart as a hypothesis.
            if status != "hypothesis":
                status = "hypothesis"
            hid = self.upsert_node(
                ns,
                type_,
                f"{key}#claim:{hashlib.sha1(json.dumps(attrs or {}, sort_keys=True).encode()).hexdigest()[:8]}",  # noqa: S324
                name or key,
                source=source,
                version=version,
                method=method,
                status="hypothesis",
                confidence=confidence,
                sensitivity=sensitivity,
                attrs={**(attrs or {}), "claims_about": nid},
            )
            self._log(ns, "node", nid, "refused_downgrade", f"stored as {hid}")
            return hid
        self.db.execute(
            "INSERT OR REPLACE INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                nid,
                ns,
                type_,
                key,
                name or key,
                source,
                version,
                method,
                status,
                confidence,
                sensitivity,
                old["created"] if old else now,
                now,
                None,
                json.dumps(attrs or {}, sort_keys=True),
            ),
        )
        if old is None or method in ("manual", "user"):
            self._log(ns, "node", nid, "create" if old is None else "update", f"{type_} {key} by {method}")
        return nid

    def upsert_edge(
        self,
        ns: str,
        type_: str,
        src: str,
        dst: str,
        *,
        source: str | None = None,
        version: str | None = None,
        method: str = "manual",
        status: str = "verified",
        confidence: float | None = None,
        sensitivity: str = "code",
        attrs: dict | None = None,
    ) -> str:
        if type_ not in self.edge_types:
            raise GraphError(f"unknown edge type {type_!r}")
        if status not in STATUSES:
            raise GraphError(f"unknown status {status!r}")
        ends = {r["id"]: r["ns"] for r in self.db.execute("SELECT id, ns FROM nodes WHERE id IN (?,?)", (src, dst))}
        if src not in ends or dst not in ends:
            raise GraphError("both ends of an edge must exist")
        project = ns.split("/", 1)[0]
        for end_ns in ends.values():
            # An edge in a repository namespace stays inside it; a project-level edge may join its repositories.
            if not (end_ns == ns or ("/" not in ns and end_ns.split("/", 1)[0] == project)):
                raise GraphError(f"edge in {ns!r} cannot reach a node in {end_ns!r}")
        eid = edge_id(ns, type_, src, dst, source)
        now = time.time()
        old = self.db.execute("SELECT created FROM edges WHERE id=?", (eid,)).fetchone()
        self.db.execute(
            "INSERT OR REPLACE INTO edges VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                eid,
                ns,
                type_,
                src,
                dst,
                source,
                version,
                method,
                status,
                confidence,
                sensitivity,
                old["created"] if old else now,
                now,
                None,
                json.dumps(attrs or {}, sort_keys=True),
            ),
        )
        return eid

    def remove_source(self, ns: str, source: str) -> int:
        """Drop everything one file or document asserted (invalidation before re-extraction)."""
        n = self.db.execute("DELETE FROM edges WHERE ns=? AND source=?", (ns, source)).rowcount
        ids = [r[0] for r in self.db.execute("SELECT id FROM nodes WHERE ns=? AND source=?", (ns, source))]
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            marks = ",".join("?" * len(chunk))
            n += self.db.execute(f"DELETE FROM edges WHERE src IN ({marks}) OR dst IN ({marks})", chunk * 2).rowcount  # noqa: S608
            n += self.db.execute(f"DELETE FROM nodes WHERE id IN ({marks})", chunk).rowcount  # noqa: S608
        return n

    def invalidate(self, ref_id: str, reason: str) -> bool:
        for t in ("nodes", "edges"):
            if self.db.execute(
                f"UPDATE {t} SET invalid=?, updated=? WHERE id=?", (reason, time.time(), ref_id)
            ).rowcount:  # noqa: S608
                self._log("", t[:-1], ref_id, "invalidate", reason)
                return True
        return False

    def delete_node(self, nid: str) -> None:
        self.db.execute("DELETE FROM edges WHERE src=? OR dst=?", (nid, nid))
        self.db.execute("DELETE FROM nodes WHERE id=?", (nid,))
        self._log("", "node", nid, "delete")

    # ------------------------------------------------------------------ reads
    def node(self, nid: str) -> Node | None:
        r = self.db.execute("SELECT * FROM nodes WHERE id=?", (nid,)).fetchone()
        return _row(Node, r) if r else None

    def get(self, ns: str, type_: str, key: str) -> Node | None:
        return self.node(node_id(ns, type_, key))

    def find(
        self,
        name: str,
        *,
        namespaces=None,
        types=None,
        limit: int = 20,
        include_invalid: bool = False,
        exact: bool = True,
    ) -> list[Node]:
        sql, args = "SELECT * FROM nodes WHERE ", []
        if exact:
            sql += "(name=? OR key=?)"
            args += [name, name]
        else:
            sql += "(name LIKE ? OR key LIKE ?)"
            args += [f"%{name}%", f"%{name}%"]
        if namespaces:
            sql += f" AND ns IN ({','.join('?' * len(namespaces))})"
            args += list(namespaces)
        if types:
            sql += f" AND type IN ({','.join('?' * len(types))})"
            args += list(types)
        if not include_invalid:
            sql += " AND invalid IS NULL"
        sql += " ORDER BY CASE status WHEN 'decision' THEN 0 WHEN 'verified' THEN 1 WHEN 'inferred' THEN 2 ELSE 3 END"
        sql += " LIMIT ?"
        args.append(int(limit))
        return [_row(Node, r) for r in self.db.execute(sql, args)]

    def nodes(self, ns: str | None = None, type_: str | None = None, limit: int = 10_000) -> list[Node]:
        sql, args = "SELECT * FROM nodes WHERE 1=1", []
        if ns:
            sql += " AND ns=?"
            args.append(ns)
        if type_:
            sql += " AND type=?"
            args.append(type_)
        return [_row(Node, r) for r in self.db.execute(sql + " LIMIT ?", (*args, limit))]

    def nodes_in(self, namespaces, type_: str, limit: int = 5000) -> list[Node]:
        marks = ",".join("?" * len(namespaces))
        sql = f"SELECT * FROM nodes WHERE ns IN ({marks}) AND type=? AND invalid IS NULL LIMIT ?"  # noqa: S608
        return [_row(Node, r) for r in self.db.execute(sql, (*namespaces, type_, limit))]

    def edges(self, nid: str, direction: str = "out", types=None, include_invalid: bool = False) -> list[Edge]:
        col = "src" if direction == "out" else "dst"
        sql, args = f"SELECT * FROM edges WHERE {col}=?", [nid]  # noqa: S608
        if types:
            sql += f" AND type IN ({','.join('?' * len(types))})"
            args += list(types)
        if not include_invalid:
            sql += " AND invalid IS NULL"
        return [_row(Edge, r) for r in self.db.execute(sql, args)]

    def traverse(
        self,
        start: list[str],
        *,
        direction: str = "out",
        types=None,
        max_depth: int = 2,
        max_nodes: int = 50,
        min_status: str = "inferred",
    ) -> list[tuple[str, int, list[Edge]]]:
        """Bounded breadth-first walk. Returns (node id, depth, path of edges from a start node).

        Stops at `max_depth` hops or `max_nodes` visited nodes, whichever comes first, so an ordinary request never
        walks the whole graph. Edges weaker than `min_status` are not followed.
        """
        floor = _RANK.get(min_status, 1)
        seen = {s: [] for s in start}
        out = [(s, 0, []) for s in start]
        q = deque((s, 0) for s in start)
        while q and len(seen) < max_nodes:
            nid, depth = q.popleft()
            if depth >= max_depth:
                continue
            dirs = ("out", "in") if direction == "both" else (direction,)
            for d in dirs:
                for e in self.edges(nid, d, types):
                    if _RANK.get(e.status, 0) < floor:
                        continue
                    nxt = e.dst if d == "out" else e.src
                    if nxt in seen:
                        continue
                    seen[nxt] = seen[nid] + [e]
                    out.append((nxt, depth + 1, seen[nxt]))
                    q.append((nxt, depth + 1))
                    if len(seen) >= max_nodes:
                        break
        return out

    # ------------------------------------------------------------------ files (incremental state)
    def file_blob(self, ns: str, path: str) -> str | None:
        r = self.db.execute("SELECT blob FROM file_state WHERE ns=? AND path=?", (ns, path)).fetchone()
        return r[0] if r else None

    def file_states(self, ns: str) -> dict[str, str | None]:
        return {r[0]: r[1] for r in self.db.execute("SELECT path, blob FROM file_state WHERE ns=?", (ns,))}

    def set_file(self, ns: str, path: str, blob: str | None) -> None:
        if blob is None:
            self.db.execute("DELETE FROM file_state WHERE ns=? AND path=?", (ns, path))
        else:
            self.db.execute("INSERT OR REPLACE INTO file_state VALUES(?,?,?)", (ns, path, blob))

    # ------------------------------------------------------------------ reporting
    def stats(self, ns: str | None = None) -> dict:
        where, args = (" WHERE ns=?", (ns,)) if ns else ("", ())
        by_type = dict(self.db.execute(f"SELECT type, COUNT(*) FROM nodes{where} GROUP BY type", args).fetchall())  # noqa: S608
        by_edge = dict(self.db.execute(f"SELECT type, COUNT(*) FROM edges{where} GROUP BY type", args).fetchall())  # noqa: S608
        by_status = dict(self.db.execute(f"SELECT status, COUNT(*) FROM edges{where} GROUP BY status", args).fetchall())  # noqa: S608
        return {
            "nodes": sum(by_type.values()),
            "edges": sum(by_edge.values()),
            "node_types": by_type,
            "edge_types": by_edge,
            "edge_status": by_status,
            "namespaces": [r[0] for r in self.db.execute("SELECT DISTINCT ns FROM nodes ORDER BY ns")],
            "schema_version": GRAPH_SCHEMA_VERSION,
            "parser_version": self.meta("parser_version"),
        }

    def export(self, ns: str | None = None, kinds=("decision", "verified", "inferred", "hypothesis")) -> dict:
        where, args = " WHERE status IN (%s)" % ",".join("?" * len(kinds)), list(kinds)
        if ns:
            where += " AND (ns=? OR ns LIKE ?)"
            args += [ns, f"{ns}/%"]
        return {
            "schema_version": GRAPH_SCHEMA_VERSION,
            "nodes": [asdict(_row(Node, r)) for r in self.db.execute(f"SELECT * FROM nodes{where}", args)],  # noqa: S608
            "edges": [asdict(_row(Edge, r)) for r in self.db.execute(f"SELECT * FROM edges{where}", args)],  # noqa: S608
        }

    def import_records(self, data: dict) -> int:
        """Restore exported records (for recovery of owner decisions and manual facts). Ids are preserved."""
        if data.get("schema_version") != GRAPH_SCHEMA_VERSION:
            raise GraphError("export has a different schema version")
        n = 0
        self.db.execute("BEGIN")
        try:
            for table, recs in (("nodes", data.get("nodes", [])), ("edges", data.get("edges", []))):
                for rec in recs:
                    allowed = set((Node if table == "nodes" else Edge).__dataclass_fields__)
                    rec = {k: v for k, v in dict(rec).items() if k in allowed}  # known columns only
                    rec["attrs"] = json.dumps(rec.get("attrs") or {}, sort_keys=True)
                    cols = list(rec)
                    self.db.execute(
                        f"INSERT OR REPLACE INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",  # noqa: S608
                        [rec[c] for c in cols],
                    )
                    n += 1
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return n

    def history(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM history ORDER BY at DESC LIMIT ?", (limit,))]
