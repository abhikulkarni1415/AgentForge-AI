"""Dependency and impact analysis (M3 Phase 5). Evidence-backed, bounded, deterministic.

`analyze()` walks *backwards* from the changed entity along the edges that mean "depends on it" (CALLS, IMPORTS,
DEPENDS_ON, QUERIES, EXTENDS, REFERENCES, VALIDATES, IMPLEMENTS, DOCUMENTS) and *forwards* along the edges that
carry a change outward (a handler EXPOSES an endpoint; a file DEFINES its symbols; a module CONTAINS its file).
Every affected entity comes with the edge path that connects it to the change, so each claim can be checked.

What the report never claims: that static analysis found every runtime dependency. Reflection, dynamic imports,
dependency injection, URLs built at runtime and configuration-driven wiring are invisible to it; files whose
analysis is `partial` or `none` are listed under unknowns. Recommended tests are a targeted first run; they never
replace the full regression gate.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import asdict, dataclass, field

from .graph import _RANK, KnowledgeGraph
from .graphrag import resolve

BACKWARD = (
    "CALLS",
    "IMPORTS",
    "DEPENDS_ON",
    "QUERIES",
    "EXTENDS",
    "REFERENCES",
    "VALIDATES",
    "IMPLEMENTS",
    "DOCUMENTS",
)
FORWARD = ("EXPOSES",)
UP = ("DEFINES", "CONTAINS")  # a symbol's file and a file's module are affected containers
SECURITY = re.compile(r"auth|secur|crypt|token|passw|permission|secret|login|session|acl|oauth|jwt|sanitiz", re.I)
DYNAMIC_NOTE = (
    "Static analysis cannot see reflection, dynamic imports, dependency injection, URLs built at runtime or "
    "configuration-driven wiring. Treat this list as a starting point, not a complete set."
)


@dataclass
class Affected:
    ref: str
    type: str
    ns: str
    depth: int
    path: str
    status: str
    category: str
    source: str | None = None


@dataclass
class ImpactReport:
    change: str
    targets: list[str] = field(default_factory=list)
    affected: list[Affected] = field(default_factory=list)
    files_to_inspect: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    repositories: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    approvals: list[str] = field(default_factory=list)
    truncated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    def to_markdown(self, max_items: int = 40) -> str:
        out = [f"# Impact report: {self.change}", "", "## Targets"]
        out += [f"- {t}" for t in self.targets] or ["- (no entity resolved)"]
        out += ["", "## Affected entities (evidence path)"]
        for a in self.affected[:max_items]:
            out.append(f"- [{a.category}; {a.status}; depth {a.depth}] {a.ref} ({a.ns})\n  - {a.path}")
        if len(self.affected) > max_items:
            out.append(f"- ... {len(self.affected) - max_items} more")
        for title, items in (
            ("Repositories", self.repositories),
            ("Files to inspect", self.files_to_inspect),
            ("Targeted tests (run first; the full regression gate is still required)", self.tests),
            ("Risks", self.risks),
            ("Unknown or incomplete dependencies", self.unknowns),
            ("Required approvals", self.approvals),
        ):
            out += ["", f"## {title}"] + ([f"- {x}" for x in items] or ["- none found"])
        if self.truncated:
            out += ["", "_Traversal stopped at its node limit; raise `max_nodes` for a wider search._"]
        return "\n".join(out) + "\n"


def _category(n) -> str:
    if n.type == "test" or (n.type == "file" and n.attrs.get("test")):
        return "test"
    if n.type == "api_endpoint":
        return "api"
    if n.type in ("db_table", "db_column", "migration"):
        return "database"
    if n.type == "configuration":
        return "configuration"
    if n.type == "external_service":
        return "external"
    if n.type in ("document", "architecture_decision"):
        return "documentation"
    if n.type in ("requirement", "business_rule"):
        return "requirement"
    if n.type == "repository":
        return "repository"
    return "code"


def analyze(
    graph: KnowledgeGraph,
    target: str,
    namespaces: list[str],
    *,
    change: str = "",
    max_depth: int = 4,
    max_nodes: int = 200,
    min_status: str = "inferred",
) -> ImpactReport:
    rep = ImpactReport(change or f"change to {target}")
    starts, missing = resolve(graph, [target], namespaces)
    if missing:
        rep.unknowns.append(f"'{target}' did not resolve to any entity in the authorized graph namespaces")
    rep.targets = [n.ref() for n in starts]
    allowed = set(namespaces)
    floor = _RANK.get(min_status, 1)
    seen = {n.id: (0, "") for n in starts}
    containers: set[str] = set()
    q = deque((n.id, 0) for n in starts)
    while q:
        nid, depth = q.popleft()
        if depth >= max_depth:
            continue
        steps = []
        if nid in containers:
            # reached only as the file or module around a changed symbol: follow importers, nothing else
            here = graph.node(nid)
            if here.type == "file":
                steps += [
                    (e, e.src) for e in graph.edges(nid, "in", ["CONTAINS"]) if graph.node(e.src).type == "module"
                ]
            else:
                steps += [(e, e.src) for e in graph.edges(nid, "in", ["IMPORTS"])]
            for e, nxt in steps:
                if nxt not in seen and len(seen) < max_nodes and graph.node(nxt).ns in allowed:
                    a, b = graph.node(e.src), graph.node(e.dst)
                    prev = seen[nid][1]
                    hop = f"{a.name} -{e.type}-> {b.name}"
                    seen[nxt] = (depth + 1, f"{prev} | {hop}" if prev else hop)
                    if graph.node(nxt).type in ("file", "module"):
                        containers.add(nxt)
                    q.append((nxt, depth + 1))
            continue
        for e in graph.edges(nid, "in", BACKWARD):
            steps.append((e, e.src))
        for e in graph.edges(nid, "out", FORWARD):
            steps.append((e, e.dst))
        here = graph.node(nid)
        if here is not None and here.type == "file":  # importers reach a file through its module
            steps += [(e, e.src) for e in graph.edges(nid, "in", ["CONTAINS"]) if graph.node(e.src).type == "module"]
        if depth == 0:  # a changed file changes its symbols; a changed symbol changes its file
            steps += [(e, e.dst) for e in graph.edges(nid, "out", ["DEFINES"])]
            for e in graph.edges(nid, "in", UP):
                steps.append((e, e.src))
                if here is not None and here.type != "file":
                    containers.add(e.src)
        for e, nxt in steps:
            if _RANK.get(e.status, 0) < floor or nxt in seen:
                continue
            n = graph.node(nxt)
            if n is None or n.ns not in allowed or n.invalid:
                continue
            if len(seen) >= max_nodes:
                rep.truncated = True
                break
            a, b = graph.node(e.src), graph.node(e.dst)
            hop = f"{a.name} -{e.type}{'?' if e.status == 'inferred' else ''}-> {b.name}"
            prev = seen[nid][1]
            seen[nxt] = (depth + 1, f"{prev} | {hop}" if prev else hop)
            q.append((nxt, depth + 1))
    start_ids = {n.id for n in starts}
    for nid, (depth, path) in seen.items():
        if nid in start_ids:
            continue
        n = graph.node(nid)
        weakest = "inferred" if "?-" in path else "verified"
        rep.affected.append(Affected(n.ref(), n.type, n.ns, depth, path, weakest, _category(n), n.source))
    rep.affected.sort(key=lambda a: (a.depth, a.category, a.ref))
    files, tests, partial = [], [], []
    for a in rep.affected + [Affected(n.ref(), n.type, n.ns, 0, "", n.status, _category(n), n.source) for n in starts]:
        if a.source and a.source != "git":
            key = f"{a.ns}:{a.source}" if len(allowed) > 1 else a.source
            files.append(key)
            fnode = graph.get(a.ns, "file", a.source)
            if fnode is not None and fnode.attrs.get("analysis") in ("partial", "none", "failed"):
                partial.append(f"{key} (symbol analysis {fnode.attrs.get('analysis')})")
        if a.category == "test" and a.depth > 0:
            tests.append(f"{a.ns}:{a.source}" if len(allowed) > 1 else (a.source or a.ref))
    rep.files_to_inspect = list(dict.fromkeys(files))
    rep.tests = list(dict.fromkeys(tests))
    rep.repositories = sorted({a.ns for a in rep.affected} | {n.ns for n in starts})
    cats = {a.category for a in rep.affected}
    if "api" in cats:
        rep.risks.append("An API endpoint is affected: its consumers (including other repositories) may break.")
    db = "database" in cats or any(n.type in ("db_table", "db_column", "migration") for n in starts)
    if db:
        rep.risks.append(
            "Database schema or queries are affected: a migration and data compatibility check are needed."
        )
    sec = [f for f in rep.files_to_inspect if SECURITY.search(f)]
    if sec:
        rep.risks.append(f"Security-sensitive components are affected: {', '.join(sec[:5])}")
    if len(rep.repositories) > 1:
        rep.risks.append(f"The change crosses {len(rep.repositories)} repositories or namespaces.")
    if not rep.tests:
        rep.risks.append("No test reaches the change through the graph: add or locate tests before changing it.")
    if any(a.status == "inferred" for a in rep.affected):
        rep.risks.append("Some dependency paths are inferred (marked '?'); confirm them by reading the code.")
    rep.unknowns += sorted(set(partial)) + [DYNAMIC_NOTE]
    rep.approvals.append(
        "Owner approval before merge; the full regression gate must pass (targeted tests do not replace it)."
    )
    if len(rep.repositories) > 1:
        rep.approvals.append("A separate write authorization for each affected repository.")
    if sec:
        rep.approvals.append("Independent security review of the affected security-sensitive components.")
    if db:
        rep.approvals.append("Owner approval for any schema migration.")
    return rep
