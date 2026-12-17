"""Knowledge extraction and incremental graph updates (M3 Phase 3). Deterministic, standard library only.

The extractor does not scan the repository itself: it reads the M2 index (`files` and `symbols` tables), which
already applies the exclusion, secret and symlink rules. Only files the index marked `ok` are read, and a file is
read only when its working-tree blob still equals the indexed blob (otherwise it is reported stale and skipped).

Two passes:
1. **File pass** (only for added or modified files): file, module, symbol, test, endpoint, table, migration,
   configuration, document, requirement and business-rule nodes plus the edges that one file proves by itself
   (CONTAINS, DEFINES, EXPOSES, MODIFIES for migrations). Raw facts that need other files (imports, calls, HTTP
   paths, SQL mentions, doc mentions, base classes) are stored on the file node as `attrs.facts`.
2. **Link pass** (changed files plus every file that had an edge into a changed file): resolves those raw facts
   against the current graph into IMPORTS, CALLS, EXTENDS, DEPENDS_ON, QUERIES, VALIDATES, DOCUMENTS and
   REFERENCES edges. This is the dependency-aware invalidation: when B changes, A's links into B are recomputed
   even though A did not change.

Status rules: definitions read by `ast` and resolved static imports are `verified`; line-pattern definitions,
name-based call resolution, HTTP path matches, SQL mentions, test-to-code links and doc mentions are `inferred`.
Dynamic imports, reflection and runtime wiring are not detected; files with `partial` analysis are listed as
unknowns by impact analysis.

Git: the newest `commits` commits become commit nodes with MODIFIES edges to files (verified from git) and FIXES
edges to bug references in the subject ("fix #12", "fixes ABC-7").
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import time
import tomllib
from pathlib import Path

from .graph import KnowledgeGraph
from .index import Index, blob_hash
from .workspace import GitError, git

PARSER_VERSION = 2

_DOC_EXT = (".md", ".rst", ".txt", ".adoc")
_CONFIG_EXT = (".toml", ".yaml", ".yml", ".json", ".ini", ".cfg", ".conf", ".properties")
_TEST_NAME = re.compile(r"^(?:test_\w+|Test\w+)$")
_ROUTE_PY = re.compile(
    r"""^\s*@\s*[\w.]*?(?:app|router|bp|blueprint|api)\w*\.(get|post|put|delete|patch|route|api_route)\(\s*['"]([^'"]+)['"]"""
    r"""(?:.*?methods\s*=\s*\[\s*['"](\w+)['"])?""",
    re.IGNORECASE,
)
_ROUTE_JS = re.compile(r"""\b(?:app|router|server|api)\.(get|post|put|delete|patch|all)\(\s*['"`]([^'"`]+)['"`]""")
_HTTP_CALL = re.compile(
    r"""(?:fetch|axios(?:\.(?:get|post|put|delete|patch))?|requests\.(?:get|post|put|delete|patch)|httpx\.\w+|"""
    r"""http\.(?:get|post|put|delete|patch)|client\.(?:get|post|put|delete|patch)|\$http\.\w+|dio\.\w+)"""
    r"""\(\s*[`'"]([^`'"]*?/[^`'"]*)[`'"]""",
)
_HTTP_VERB = re.compile(r"\.(get|post|put|delete|patch)\(", re.IGNORECASE)
_SQL_CREATE = re.compile(
    r"create\s+table\s+(?:if\s+not\s+exists\s+)?[`\"\[]?([\w.]+)[`\"\]]?\s*\((.*?)\)\s*;", re.I | re.S
)
_SQL_ALTER = re.compile(r"alter\s+table\s+[`\"\[]?([\w.]+)[`\"\]]?\s+add\s+(?:column\s+)?[`\"\[]?(\w+)", re.I)
_SQL_USE = re.compile(r"""\b(?:from|join|into|update)\s+[`"\[]?([A-Za-z_][\w]*)[`"\]]?""", re.I)
_SQL_HINT = re.compile(r"\b(select|insert|update|delete)\b", re.I)
_TABLENAME = re.compile(r"""__tablename__\s*=\s*['"](\w+)['"]""")
_REQ = re.compile(r"\b((?:REQ|FR|NFR|US)-\d+)\b")
_RULE = re.compile(r"\b(BR-\d+)\b")
_BUG = re.compile(r"(?:fix(?:es|ed)?|close[sd]?|resolve[sd]?)\s+(#\d+|[A-Z][A-Z0-9]+-\d+)", re.I)
_TICK = re.compile(r"`([A-Za-z_][\w./]*(?:\(\))?)`")
_ENV = re.compile(r"""(?:os\.environ(?:\.get)?\s*[\[(]\s*|getenv\(\s*|process\.env\.)['"]?([A-Z][A-Z0-9_]{2,})""")


def namespace_for(config, worktree: Path | None = None, repo: str | None = None) -> str:
    """`<project>/<repo>`; a task worktree that is not the repository root gets its own `@<hash>` namespace."""
    project = str(config.table("project").get("name") or Path(config.root).name or "project")
    project = re.sub(r"[^\w.-]", "-", project)
    name = repo or Path(config.root).name
    ns = project + "/" + re.sub(r"[^\w.-]", "-", name)
    homes = {Path(config.root).resolve()}
    if repo and repo in getattr(config, "repos", {}):
        homes.add(Path(config.repos[repo]).resolve())
    if worktree is not None and Path(worktree).resolve() not in homes:
        ns += "@" + hashlib.sha1(str(Path(worktree).resolve()).encode()).hexdigest()[:8]  # noqa: S324
    return ns


def is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{path}"
        or "/test/" in f"/{path}"
        or "/__tests__/" in f"/{path}"
        or name.startswith("test_")
        or name.endswith(("_test.py", "_test.go"))
        or ".test." in name
        or ".spec." in name
    )


def module_name(path: str) -> str | None:
    if not path.endswith(".py"):
        return None
    parts = path[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if parts and parts[0] in ("src", "lib"):
        parts = parts[1:]
    return ".".join(parts) or None


def norm_http_path(p: str) -> str:
    p = re.sub(r"^[a-z]+://[^/]+", "", p.strip())
    p = re.sub(r"\$\{[^}]*\}|\{[^}]*\}|<[^>]*>|:\w+", "{}", p)
    p = p.split("?")[0].rstrip("/") or "/"
    return p.lower()


# ---------------------------------------------------------------------- per-file facts
def _python_facts(text: str, syms_by_line) -> dict:
    facts = {"imports": [], "from": [], "calls": [], "bases": [], "env": []}
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return facts
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            facts["imports"] += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            facts["from"].append([node.module or "", node.level, [a.name for a in node.names]])
        elif isinstance(node, ast.ClassDef):
            for b in node.bases:
                name = b.id if isinstance(b, ast.Name) else (b.attr if isinstance(b, ast.Attribute) else None)
                if name:
                    facts["bases"].append([node.lineno, name])
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            callees = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    f = sub.func
                    if isinstance(f, ast.Name):
                        callees.add(f.id)
                    elif isinstance(f, ast.Attribute):
                        callees.add(f.attr)
            if callees:
                facts["calls"].append([node.lineno, sorted(callees)])
    return facts


def _js_import_targets(text: str) -> list[str]:
    return re.findall(r"""(?:import\s[^'"]*?from\s+|import\s+|require\()\s*['"]([^'"]+)['"]""", text)


class Extractor:
    def __init__(self, graph: KnowledgeGraph, index: Index, worktree: Path, ns: str, commits: int = 30):
        self.g, self.ix, self.wt, self.ns, self.commits = graph, index, Path(worktree).resolve(), ns, commits
        self.project_ns = ns.split("/", 1)[0]

    # ---------------------------------------------------------------- entry point
    def update(self, full: bool = False, *, head: str | None = None) -> dict:
        t0 = time.monotonic()
        g, ns = self.g, self.ns
        if full or g.meta(f"parser_version:{ns}") != str(PARSER_VERSION):
            g.clear(ns)
            full = True
        rows = {
            r["path"]: r
            for r in self.ix.db.execute(
                "SELECT id, path, blob, lang, analysis, status FROM files WHERE worktree=?", (str(self.wt),)
            )
        }
        ok = {p: r for p, r in rows.items() if r["status"] == "ok" and r["analysis"] != "metadata_only"}
        known = g.file_states(ns)
        changed = sorted(p for p, r in ok.items() if known.get(p) != r["blob"])
        removed = sorted(set(known) - set(ok))
        stats = {"changed": len(changed), "removed": len(removed), "unchanged": len(ok) - len(changed), "stale": 0}
        touched = set(changed) | set(removed)
        history_key = f"history_head:{ns}:{self.commits}"
        refresh_history = full or head is None or g.meta(history_key) != head
        if not touched and not refresh_history:
            return stats | {
                "relinked": 0,
                "commits": 0,
                "full": False,
                "seconds": round(time.monotonic() - t0, 3),
                "namespace": ns,
            }
        g.db.execute("BEGIN")
        try:
            self._ensure_roots()
            dependents = self._dependents(touched)
            added = [p for p in changed if p not in known]
            names = self._provided_names(added, ok) | self._provided_names(removed, None)
            for p in changed:
                if p in known:
                    names |= self._provided_names([p], ok) ^ self._provided_names([p], None)
            for p in removed + changed:
                g.remove_source(ns, p)
                g.set_file(ns, p, None)
            for p in changed:
                if self._extract_file(p, ok[p]):
                    g.set_file(ns, p, ok[p]["blob"])
                else:
                    stats["stale"] += 1
            # files whose unresolved references may now resolve (a new file) or must be dropped (a removed one)
            dependents |= self._mentioning(names) if names else set()
            relink = (set(changed) | dependents) - set(removed)
            for p in sorted(relink):
                self._link(p)
            stats["relinked"] = len(relink)
            stats["commits"] = self._git_commits() if refresh_history else 0
            if stats["commits"] is None:
                stats["commits"] = 0
            elif refresh_history and head is not None:
                g.set_meta(history_key, head)
            self._restore_commit_edges(changed)
            g.set_meta(f"parser_version:{ns}", PARSER_VERSION)
            g.set_meta(f"updated:{ns}", time.time())
            g.db.execute("COMMIT")
        except BaseException:
            g.db.execute("ROLLBACK")
            raise
        stats["full"] = full
        stats["seconds"] = round(time.monotonic() - t0, 3)
        stats["namespace"] = ns
        return stats

    def _ensure_roots(self) -> None:
        g = self.g
        pid = g.upsert_node(self.project_ns, "project", self.project_ns, method="config", sensitivity="public")
        rid = g.upsert_node(
            self.ns, "repository", self.ns, self.ns.split("/", 1)[1], method="config", attrs={"worktree": str(self.wt)}
        )
        g.upsert_edge(self.project_ns, "CONTAINS", pid, rid, method="config")

    def _provided_names(self, paths, rows) -> set[str]:
        """Module names, file stems and top-level symbol names that `paths` provide (or provided)."""
        out = set()
        for p in paths:
            mod = module_name(p)
            if mod:
                out |= {mod, mod.rsplit(".", 1)[-1]}
            out.add(Path(p).stem)
            if rows is not None and p in rows:
                q = "SELECT name FROM symbols WHERE file_id=? AND parent IS NULL"
                out |= {r[0] for r in self.ix.db.execute(q, (rows[p]["id"],))}
            else:
                f = self.g.get(self.ns, "file", p)
                if f is not None:
                    for edge in self.g.edges(f.id, "out", ["DEFINES"]):
                        node = self.g.node(edge.dst)
                        if node and node.attrs.get("qualname") == node.name:
                            out.add(node.name)
        return {n for n in out if n and n != "__init__"}

    def _mentioning(self, names) -> set[str]:
        out = set()
        for f in self.g.nodes(self.ns, "file"):
            facts = json.dumps(f.attrs.get("facts") or {})
            if any(f'"{n}"' in facts or f'/{n}"' in facts for n in names):
                out.add(f.key)
        return out

    def _restore_commit_edges(self, paths) -> None:
        """A re-extracted file lost its MODIFIES edges from known commits: add them back from the commit records."""
        if not paths:
            return
        wanted = set(paths)
        for c in self.g.nodes(self.ns, "commit"):
            for p in set(c.attrs.get("files", [])) & wanted:
                fnode = self.g.get(self.ns, "file", p)
                if fnode is not None:
                    self.g.upsert_edge(
                        self.ns, "MODIFIES", c.id, fnode.id, source="git", version=c.key, method="git:log"
                    )

    def _dependents(self, paths) -> set[str]:
        """Files that have a link edge into any node sourced at one of `paths`."""
        out = set()
        for p in paths:
            for r in self.g.db.execute(
                "SELECT DISTINCT e.source FROM edges e JOIN nodes n ON n.id=e.dst WHERE n.ns=? AND n.source=?"
                " AND e.ns=? AND e.method LIKE 'link:%'",
                (self.ns, p, self.ns),
            ):
                if r[0] and r[0] not in paths:
                    out.add(r[0])
        return out

    # ---------------------------------------------------------------- file pass
    def _read(self, path: str, blob: str) -> str | None:
        try:
            data = (self.wt / path).read_bytes()
        except OSError:
            return None
        if blob_hash(data) != blob:
            return None  # changed since indexing: never extract from content the index did not vet
        return data.decode("utf-8", errors="replace")

    def _extract_file(self, path: str, row) -> bool:
        text = self._read(path, row["blob"])
        if text is None:
            return False
        g, ns, ver = self.g, self.ns, row["blob"]
        lang = row["lang"]
        complete = row["analysis"] == "complete"
        common = {"source": path, "version": ver}
        test = is_test_path(path)
        facts: dict = {}
        fid = g.upsert_node(
            ns,
            "file",
            path,
            path,
            method="index",
            attrs={"lang": lang, "analysis": row["analysis"], "test": test},
            **common,
        )
        rid = g.get(ns, "repository", ns).id
        g.upsert_edge(ns, "CONTAINS", rid, fid, method="index", **common)
        mod = module_name(path)
        if mod:
            mid = g.upsert_node(ns, "module", mod, method="path", **common)
            g.upsert_edge(ns, "CONTAINS", mid, fid, method="path", **common)
        # symbols come from the index (same parser output the M2 retrieval uses)
        sym_ids = {}
        for s in self.ix.db.execute(
            "SELECT name, kind, parent, line_start, line_end FROM symbols WHERE file_id=? ORDER BY line_start",
            (row["id"],),
        ):
            kind = "class" if s["kind"] == "class" else "function"
            qual = f"{s['parent']}.{s['name']}" if s["parent"] else s["name"]
            ntype = "test" if test and _TEST_NAME.match(s["name"]) else kind
            sid = g.upsert_node(
                ns,
                ntype,
                f"{path}::{qual}",
                s["name"],
                method="index:ast" if complete else "index:pattern",
                status="verified" if complete else "inferred",
                confidence=None if complete else 0.8,
                attrs={"line": s["line_start"], "end": s["line_end"], "qualname": qual, "kind": s["kind"]},
                **common,
            )
            sym_ids[(s["line_start"], s["name"])] = sid
            g.upsert_edge(
                ns,
                "DEFINES",
                fid,
                sid,
                method="index",
                status="verified" if complete else "inferred",
                **common,
            )
        if lang == "python":
            facts.update(_python_facts(text, sym_ids))
        elif lang in ("javascript", "typescript"):
            facts["js_imports"] = _js_import_targets(text)
        lines = text.splitlines()
        self._endpoints(path, lines, fid, sym_ids, common)
        calls = []
        for m in _HTTP_CALL.finditer(text):
            verb = _HTTP_VERB.search(m.group(0))
            line = text.count("\n", 0, m.start()) + 1
            calls.append([(verb.group(1) if verb else "get").upper(), norm_http_path(m.group(1)), line])
        if calls:
            facts["http"] = calls
        if path.lower().endswith(".sql") or "/migrations/" in f"/{path}" or "/alembic/" in f"/{path}":
            self._sql(path, text, fid, common)
        elif _SQL_HINT.search(text):
            facts["sql"] = [
                [text.count("\n", 0, m.start()) + 1, m.group(1).lower()]
                for m in _SQL_USE.finditer(text)
                if m.group(1).lower() not in ("the", "a", "an")
            ]
        tn = _TABLENAME.findall(text)
        if tn:
            facts["tablename"] = tn
        env = sorted(set(_ENV.findall(text)))
        if env:
            facts["env"] = env
        if path.lower().endswith(_CONFIG_EXT) or path.rsplit("/", 1)[-1] in ("Dockerfile", ".env.example"):
            self._config(path, text, fid, common)
        if path.lower().endswith(_DOC_EXT):
            self._document(path, text, fid, common)
            facts["mentions"] = sorted(set(_TICK.findall(text)))[:200]
        reqs = sorted(set(_REQ.findall(text)))
        rules = sorted(set(_RULE.findall(text)))
        if reqs or rules:
            facts["reqs"], facts["rules"] = reqs, rules
            if path.lower().endswith(_DOC_EXT):
                for r in reqs:
                    g.upsert_node(ns, "requirement", r, method="doc:id", attrs={"doc": path}, **common)
                for r in rules:
                    g.upsert_node(ns, "business_rule", r, method="doc:id", attrs={"doc": path}, **common)
        node = g.node(fid)
        g.upsert_node(ns, "file", path, path, method="index", attrs={**node.attrs, "facts": facts}, **common)
        return True

    def _endpoints(self, path, lines, fid, sym_ids, common) -> None:
        g, ns = self.g, self.ns
        for i, line in enumerate(lines, 1):
            m = _ROUTE_PY.match(line)
            js = None if m else _ROUTE_JS.search(line)
            if not (m or js):
                continue
            if m:
                verb = (m.group(3) or ("GET" if m.group(1).lower() in ("route", "api_route") else m.group(1))).upper()
                route = m.group(2)
            else:
                verb, route = js.group(1).upper(), js.group(2)
            key = f"{verb} {norm_http_path(route)}"
            eid = g.upsert_node(
                ns, "api_endpoint", key, f"{verb} {route}", method="pattern:route", attrs={"line": i}, **common
            )
            g.upsert_edge(ns, "EXPOSES", fid, eid, method="pattern:route", **common)
            handler = min(((ln, sid) for (ln, _), sid in sym_ids.items() if ln > i), default=None)
            if handler and handler[0] - i <= 3:
                g.upsert_edge(ns, "EXPOSES", handler[1], eid, method="pattern:route", **common)

    def _sql(self, path, text, fid, common) -> None:
        g, ns = self.g, self.ns
        mig = None
        if "/migrations/" in f"/{path}" or "/alembic/" in f"/{path}" or re.match(r"^\d", path.rsplit("/", 1)[-1]):
            mig = g.upsert_node(ns, "migration", path, method="path", **common)
            g.upsert_edge(ns, "CONTAINS", fid, mig, method="path", **common)
        actor = mig or fid
        for name, body in _SQL_CREATE.findall(text):
            tid = g.upsert_node(ns, "db_table", name.lower(), name, method="sql:create", **common)
            g.upsert_edge(ns, "DEFINES" if not mig else "MODIFIES", actor, tid, method="sql:create", **common)
            for col in re.split(r",(?![^()]*\))", body):
                cm = re.match(r"\s*[`\"\[]?(\w+)[`\"\]]?\s+\w+", col)
                if cm and cm.group(1).lower() not in (
                    "primary",
                    "foreign",
                    "unique",
                    "constraint",
                    "check",
                    "key",
                    "index",
                ):
                    cid = g.upsert_node(
                        ns,
                        "db_column",
                        f"{name.lower()}.{cm.group(1).lower()}",
                        cm.group(1),
                        method="sql:create",
                        **common,
                    )
                    g.upsert_edge(ns, "CONTAINS", tid, cid, method="sql:create", **common)
        for name, col in _SQL_ALTER.findall(text):
            tid = g.upsert_node(ns, "db_table", name.lower(), name, method="sql:alter", **common)
            cid = g.upsert_node(ns, "db_column", f"{name.lower()}.{col.lower()}", col, method="sql:alter", **common)
            g.upsert_edge(ns, "CONTAINS", tid, cid, method="sql:alter", **common)
            g.upsert_edge(ns, "MODIFIES", actor, tid, method="sql:alter", **common)

    def _config(self, path, text, fid, common) -> None:
        keys: list[str] = []
        try:
            if path.endswith(".toml"):
                keys = list(tomllib.loads(text))
            elif path.endswith(".json"):
                data = json.loads(text)
                keys = list(data) if isinstance(data, dict) else []
            else:
                keys = re.findall(r"^\s*([A-Za-z_][\w.-]*)\s*[:=]", text, re.M)
        except (ValueError, tomllib.TOMLDecodeError):
            keys = []
        cid = self.g.upsert_node(
            self.ns, "configuration", path, method="config:keys", attrs={"keys": sorted(set(keys))[:80]}, **common
        )
        self.g.upsert_edge(self.ns, "CONTAINS", fid, cid, method="config:keys", **common)

    def _document(self, path, text, fid, common) -> None:
        low = path.lower()
        title = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.startswith("#")), path)
        is_adr = "/adr/" in f"/{low}" or "decision" in low or re.match(r"(?i)^adr[- ]?\d+", title)
        did = self.g.upsert_node(
            self.ns, "architecture_decision" if is_adr else "document", path, title[:120], method="doc", **common
        )
        self.g.upsert_edge(self.ns, "CONTAINS", fid, did, method="doc", **common)

    # ---------------------------------------------------------------- link pass
    def _link(self, path: str) -> None:
        g, ns = self.g, self.ns
        g.db.execute("DELETE FROM edges WHERE ns=? AND source=? AND method LIKE 'link:%'", (ns, path))
        f = g.get(ns, "file", path)
        if f is None:
            return
        facts = f.attrs.get("facts") or {}
        common = {"source": path, "version": f.version}
        imported_mods: list[str] = []
        imported_names: dict[str, str] = {}
        cur_mod = module_name(path) or ""
        pkg = cur_mod.rsplit(".", 1)[0] if "." in cur_mod else ""
        if path.endswith("__init__.py"):
            pkg = cur_mod
        for name in facts.get("imports", []):
            imported_mods.append(name)
        for mod, level, names in facts.get("from", []):
            base = mod
            if level:
                parts = pkg.split(".") if pkg else []
                parts = parts[: len(parts) - (level - 1)] if level > 1 else parts
                base = ".".join([*parts, mod] if mod else parts)
            for n in names:
                if g.get(ns, "module", f"{base}.{n}" if base else n):
                    imported_mods.append(f"{base}.{n}" if base else n)
                else:
                    imported_names[n] = base
            imported_mods.append(base)
        for mod in dict.fromkeys(m for m in imported_mods if m):
            target = self._resolve_module(mod)
            if target is not None:
                g.upsert_edge(ns, "IMPORTS", f.id, target, method="link:import", **common)
        for spec in facts.get("js_imports", []):
            if spec.startswith("."):
                tgt = self._resolve_relative(path, spec)
                if tgt is not None:
                    g.upsert_edge(ns, "IMPORTS", f.id, tgt, method="link:import", **common)
        # calls: caller function -> callee resolved by name in this file, then in imported modules
        local = {n.name: n.id for n in self._defined(path) if n.type in ("function", "test", "class")}
        callers = {n.attrs.get("line"): n for n in self._defined(path)}
        for line, callees in facts.get("calls", []):
            caller = callers.get(line)
            if caller is None:
                continue
            for name in callees:
                if name == caller.name:
                    continue
                tgt, conf = local.get(name), 0.9
                if tgt is None and name in imported_names:
                    tgt, conf = self._symbol_in_module(imported_names[name], name), 0.85
                if tgt is not None and tgt != caller.id:
                    g.upsert_edge(
                        ns,
                        "CALLS",
                        caller.id,
                        tgt,
                        method="link:call-name",
                        status="inferred",
                        confidence=conf,
                        **common,
                    )
                    if caller.type == "test":
                        g.upsert_edge(
                            ns,
                            "VALIDATES",
                            caller.id,
                            tgt,
                            method="link:test-call",
                            status="inferred",
                            confidence=conf,
                            **common,
                        )
        for line, base in facts.get("bases", []):
            sub = callers.get(line)
            tgt = local.get(base) or (
                self._symbol_in_module(imported_names[base], base) if base in imported_names else None
            )
            if sub is not None and tgt is not None:
                g.upsert_edge(
                    ns, "EXTENDS", sub.id, tgt, method="link:base-name", status="inferred", confidence=0.9, **common
                )
        if f.attrs.get("test"):
            for e in g.edges(f.id, "out", ["IMPORTS"]):
                g.upsert_edge(
                    ns, "VALIDATES", f.id, e.dst, method="link:test-import", status="inferred", confidence=0.7, **common
                )
        defined = [n for n in self._defined(path) if n.attrs.get("line")]

        def owner(line):
            """The innermost definition around a line, else the file itself."""
            inside = [n for n in defined if n.attrs["line"] <= line <= n.attrs.get("end", n.attrs["line"])]
            return max(inside, key=lambda n: n.attrs["line"]).id if inside else f.id

        for verb, p, *rest in facts.get("http", []):
            src = owner(rest[0]) if rest else f.id
            for ep in self._endpoints_matching(verb, p, [ns]):
                g.upsert_edge(
                    ns, "DEPENDS_ON", src, ep.id, method="link:http-path", status="inferred", confidence=0.8, **common
                )
        mentions = [(ln, t) for ln, t in facts.get("sql", [])] + [(0, x.lower()) for x in facts.get("tablename", [])]
        for ln, t in mentions:
            tbl = g.get(ns, "db_table", t)
            if tbl is not None:
                src = owner(ln) if ln else f.id
                g.upsert_edge(
                    ns, "QUERIES", src, tbl.id, method="link:sql-mention", status="inferred", confidence=0.7, **common
                )
        for key in facts.get("env", []):
            for cfg in g.find(key, namespaces=[ns], types=["configuration"], exact=False, limit=3):
                g.upsert_edge(
                    ns, "REFERENCES", f.id, cfg.id, method="link:env", status="inferred", confidence=0.5, **common
                )
        for kind, ntype in (("reqs", "requirement"), ("rules", "business_rule")):
            for rid in facts.get(kind, []):
                node = g.get(ns, ntype, rid)
                if node is None or node.source == path:
                    continue
                etype = "VALIDATES" if f.attrs.get("test") else "IMPLEMENTS"
                g.upsert_edge(
                    ns, etype, f.id, node.id, method="link:id-mention", status="inferred", confidence=0.8, **common
                )
        doc = g.get(ns, "document", path) or g.get(ns, "architecture_decision", path)
        if doc is not None:
            for m in facts.get("mentions", []):
                m = m.rstrip("()")
                hits = [g.get(ns, "file", m)] if "/" in m or "." in m else []
                hits += g.find(m, namespaces=[ns], types=["function", "class", "module"], limit=3)
                for h in [h for h in hits if h is not None][:3]:
                    g.upsert_edge(
                        ns,
                        "DOCUMENTS",
                        doc.id,
                        h.id,
                        method="link:doc-mention",
                        status="inferred",
                        confidence=0.6,
                        **common,
                    )

    def _defined(self, path):
        return [self.g.node(e.dst) for e in self.g.edges(self.g.get(self.ns, "file", path).id, "out", ["DEFINES"])]

    def _resolve_module(self, mod: str) -> str | None:
        while mod:
            n = self.g.get(self.ns, "module", mod)
            if n is not None:
                return n.id
            mod = mod.rsplit(".", 1)[0] if "." in mod else ""
        return None

    def _symbol_in_module(self, mod: str, name: str) -> str | None:
        m = self.g.get(self.ns, "module", mod)
        if m is None:
            return None
        for e in self.g.edges(m.id, "out", ["CONTAINS"]):
            for d in self.g.edges(e.dst, "out", ["DEFINES"]):
                n = self.g.node(d.dst)
                if n and n.name == name and not n.attrs.get("qualname", "").count("."):
                    return n.id
        return None

    def _resolve_relative(self, path: str, spec: str) -> str | None:
        base = Path(path).parent
        target = (base / spec).as_posix()
        parts = []
        for seg in target.split("/"):
            if seg == "..":
                if parts:
                    parts.pop()
            elif seg not in (".", ""):
                parts.append(seg)
        stem = "/".join(parts)
        for cand in (
            stem,
            *(stem + e for e in (".ts", ".tsx", ".js", ".jsx", ".mjs")),
            *(f"{stem}/index{e}" for e in (".ts", ".js")),
        ):
            n = self.g.get(self.ns, "file", cand)
            if n is not None:
                return n.id
        return None

    def _endpoints_matching(self, verb: str, path: str, namespaces):
        out = []
        for ep in self.g.nodes_in(namespaces, "api_endpoint"):
            ev, _, ep_path = ep.key.partition(" ")
            if ep_path == path and (ev == verb or ev in ("ROUTE", "ALL", "API_ROUTE")):
                out.append(ep)
        return out

    # ---------------------------------------------------------------- git
    def _git_commits(self) -> int | None:
        if self.commits <= 0:
            return 0
        try:
            out = git(self.wt, "log", f"-n{int(self.commits)}", "--name-only", "--format=%x1e%H%x1f%an%x1f%at%x1f%s")
        except GitError:
            return None
        g, ns, n = self.g, self.ns, 0
        for block in out.split("\x1e"):
            if not block.strip():
                continue
            head, _, files = block.partition("\n")
            sha, author, at, subject = (head.split("\x1f") + ["", "", "", ""])[:4]
            if g.get(ns, "commit", sha) is not None:
                continue
            cid = g.upsert_node(
                ns,
                "commit",
                sha,
                f"{sha[:8]} {subject[:80]}",
                source="git",
                version=sha,
                method="git:log",
                attrs={
                    "author": author,
                    "time": int(at or 0),
                    "subject": subject[:200],
                    "files": [x for x in files.splitlines() if x.strip()][:500],
                },
            )
            n += 1
            for p in [x for x in files.splitlines() if x.strip()]:
                fnode = g.get(ns, "file", p)
                if fnode is not None:
                    g.upsert_edge(ns, "MODIFIES", cid, fnode.id, source="git", version=sha, method="git:log")
            for ref in _BUG.findall(subject):
                bid = g.upsert_node(ns, "bug", ref, source="git", version=sha, method="git:subject")
                g.upsert_edge(ns, "FIXES", cid, bid, source="git", version=sha, method="git:subject")
        return n


def update_graph(
    config, worktree: Path | None = None, *, full: bool = False, repo: str | None = None, index=None, graph=None
) -> dict:
    """Index (incrementally) then extract (incrementally). Returns both sets of counts."""
    wt = Path(worktree or config.root).resolve()
    own_ix, own_g = index is None, graph is None
    index = index or Index.for_config(config)
    graph = graph or KnowledgeGraph.for_config(config)
    try:
        ix_stats = index.update(wt, full=full)
        commits = int(config.table("m3").get("graph_commits", 30))
        ns = namespace_for(config, wt, repo)
        g_stats = Extractor(graph, index, wt, ns, commits=commits).update(full=full, head=ix_stats["head"])
        return {"index": ix_stats, "graph": g_stats, "recovered": graph.recovered or index.recovered}
    finally:
        if own_ix:
            index.close()
        if own_g:
            graph.close()
