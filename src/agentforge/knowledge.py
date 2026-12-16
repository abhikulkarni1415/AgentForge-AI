"""Knowledge lifecycle and validation (M3 Phase 13). Works over the knowledge graph and M2 project memory.

Four kinds stay apart everywhere: `verified` facts (from code, git, tools or tests), `inferred` relationships
(heuristics), `hypothesis` (model or unverified claims) and `decision` (owner-approved). Model output never
overwrites verified knowledge (enforced in `KnowledgeGraph.upsert_node`); conflicts are reported, not resolved
silently.

Operations:
- freshness: graph files whose indexed content changed since extraction, and files changed on disk since indexing;
- provenance: nodes and edges whose source file is no longer known, or whose ends are missing;
- duplicates: same type and normalized name under different keys (requirements, rules, decisions, entities), and
  duplicate memory records;
- conflicts: hypotheses that claim something about a verified or decided node;
- versions: the graph history table (create, update, invalidate, delete, refused downgrades);
- expiration: nodes with `attrs.expires_at` in the past are invalidated;
- invalidation and re-verification: re-extract the sources of invalid nodes from the current files;
- export, deletion (a namespace, a source, or hypotheses older than a retention period) and recovery (rebuild from
  the index after corruption, then restore the decision backup).
Project isolation: every operation takes a namespace; namespaces of other projects are never touched.
"""

from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from pathlib import Path

from .graph import GRAPH_SCHEMA_VERSION, KnowledgeGraph
from .graph_extract import Extractor

SEMANTIC_TYPES = ("requirement", "business_rule", "architecture_decision", "domain_entity", "external_service", "bug")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


class KnowledgeLifecycle:
    def __init__(self, graph: KnowledgeGraph, index=None, memory=None, state_dir: Path | None = None):
        self.g, self.ix, self.mem = graph, index, memory
        self.state_dir = Path(state_dir) if state_dir else graph.path.parent

    # ---------------------------------------------------------------- checks
    def freshness(self, ns: str, worktree: Path | None = None) -> dict:
        stale_graph, on_disk = [], []
        if self.ix is not None and worktree is not None:
            wt = str(Path(worktree).resolve())
            current = {
                r[0]: r[1]
                for r in self.ix.db.execute("SELECT path, blob FROM files WHERE worktree=? AND status='ok'", (wt,))
            }
            for path, blob in self.g.file_states(ns).items():
                if current.get(path) != blob:
                    stale_graph.append(path)
            on_disk = self.ix.stale(Path(worktree))
        updated = self.g.meta(f"updated:{ns}")
        return {
            "namespace": ns,
            "graph_behind_index": sorted(stale_graph),
            "changed_on_disk": sorted(on_disk),
            "last_update": float(updated) if updated else None,
            "fresh": not stale_graph and not on_disk,
        }

    def provenance(self, ns: str) -> dict:
        files = set(self.g.file_states(ns))
        orphans = [
            r["id"]
            for r in self.g.db.execute(
                "SELECT id, source, method FROM nodes WHERE ns=? AND source IS NOT NULL AND invalid IS NULL", (ns,)
            )
            if r["source"] not in files
            and r["source"] != "git"
            and not str(r["method"]).startswith(("manual", "user", "connector", "config"))
        ]
        dangling = [
            r[0]
            for r in self.g.db.execute(
                "SELECT e.id FROM edges e LEFT JOIN nodes a ON a.id=e.src LEFT JOIN nodes b ON b.id=e.dst"
                " WHERE e.ns=? AND (a.id IS NULL OR b.id IS NULL)",
                (ns,),
            )
        ]
        return {"orphan_nodes": orphans, "dangling_edges": dangling, "ok": not orphans and not dangling}

    def duplicates(self, ns: str) -> dict:
        groups = defaultdict(list)
        for t in SEMANTIC_TYPES:
            for n in self.g.nodes(ns, t):
                groups[(t, _norm(n.name))].append(n.id)
        graph_dups = [{"type": t, "name": name, "ids": ids} for (t, name), ids in groups.items() if len(ids) > 1]
        mem_dups = []
        if self.mem is not None:
            seen = defaultdict(list)
            for r in self.mem.db.execute(
                "SELECT id, kind, text FROM memory WHERE project=? AND invalidated IS NULL", (self.mem.project,)
            ):
                seen[(r["kind"], _norm(r["text"]))].append(r["id"])
            mem_dups = [{"kind": k, "ids": ids} for (k, _), ids in seen.items() if len(ids) > 1]
        return {"graph": graph_dups, "memory": mem_dups}

    def conflicts(self, ns: str) -> list[dict]:
        out = []
        for n in self.g.nodes(ns):
            target = n.attrs.get("claims_about")
            if n.status == "hypothesis" and target:
                t = self.g.node(target)
                if t is not None and t.status in ("verified", "decision"):
                    out.append(
                        {"claim": n.id, "about": t.id, "about_status": t.status, "name": t.name, "claim_attrs": n.attrs}
                    )
        return out

    def status_counts(self, ns: str) -> dict:
        rows = self.g.db.execute("SELECT status, COUNT(*) FROM nodes WHERE ns=? GROUP BY status", (ns,)).fetchall()
        return {r[0]: r[1] for r in rows}

    def report(self, ns: str, worktree: Path | None = None) -> dict:
        return {
            "kinds": self.status_counts(ns),
            "freshness": self.freshness(ns, worktree),
            "provenance": self.provenance(ns),
            "duplicates": self.duplicates(ns),
            "conflicts": self.conflicts(ns),
            "invalid": self.g.db.execute(
                "SELECT COUNT(*) FROM nodes WHERE ns=? AND invalid IS NOT NULL", (ns,)
            ).fetchone()[0],
        }

    # ---------------------------------------------------------------- changes
    def expire(self, ns: str, now: float | None = None) -> int:
        now = now or time.time()
        n = 0
        for node in self.g.nodes(ns):
            exp = node.attrs.get("expires_at")
            if exp and float(exp) < now and not node.invalid:
                self.g.invalidate(node.id, "expired")
                n += 1
        return n

    def reverify(self, ns: str, worktree: Path) -> dict:
        """Re-extract the source files of invalid or orphaned nodes from the current working tree."""
        paths = {
            r[0]
            for r in self.g.db.execute(
                "SELECT DISTINCT source FROM nodes WHERE ns=? AND invalid IS NOT NULL AND source IS NOT NULL", (ns,)
            )
        }
        for p in paths:
            self.g.set_file(ns, p, None)  # force re-extraction
        if self.ix is not None:
            self.ix.update(Path(worktree))
        stats = Extractor(self.g, self.ix, Path(worktree), ns).update()
        for p in paths:
            self.g.db.execute("DELETE FROM nodes WHERE ns=? AND source=? AND invalid IS NOT NULL", (ns, p))
        return {"sources": sorted(paths), **stats}

    def delete(self, ns: str, source: str | None = None) -> int:
        if source:
            n = self.g.remove_source(ns, source)
            self.g.set_file(ns, source, None)
            return n
        n = self.g.db.execute("SELECT COUNT(*) FROM nodes WHERE ns=?", (ns,)).fetchone()[0]
        self.g.clear(ns)
        return n

    def purge_hypotheses(self, ns: str, older_than_days: float) -> int:
        cutoff = time.time() - older_than_days * 86400
        ids = [
            r[0]
            for r in self.g.db.execute(
                "SELECT id FROM nodes WHERE ns=? AND status='hypothesis' AND updated<?", (ns, cutoff)
            )
        ]
        for i in ids:
            self.g.delete_node(i)
        return len(ids)

    def export(self, ns: str, path: Path | None = None) -> dict:
        data = self.g.export(ns)
        if path is not None:
            Path(path).write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        return data

    def backup_decisions(self) -> Path:
        """Owner decisions and manual facts cannot be re-extracted; keep them in a side file."""
        data = self.g.export(kinds=("decision",))
        manual = [
            n
            for n in self.g.export()["nodes"]
            if str(n.get("method")).startswith(("manual", "user")) and n["status"] != "decision"
        ]
        data["nodes"] += manual
        ids = {n["id"] for n in data["nodes"]}
        data["edges"] = [e for e in self.g.export()["edges"] if e["src"] in ids and e["dst"] in ids]
        p = self.state_dir / "graph-decisions.json"
        p.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        return p

    def recover(self, worktrees: dict[str, Path]) -> dict:
        """Rebuild every namespace from the index, then restore the decision backup."""
        out = {}
        for ns, wt in worktrees.items():
            if self.ix is not None:
                self.ix.update(Path(wt))
            out[ns] = Extractor(self.g, self.ix, Path(wt), ns).update(full=True)
        p = self.state_dir / "graph-decisions.json"
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if data.get("schema_version") == GRAPH_SCHEMA_VERSION:
                out["restored"] = self.g.import_records(data)
        return out
