"""Cross-repository intelligence (M3 Phase 6). Extends the M1 multi-repo workspace (`[repos.<name>]`).

- Each repository keeps its own index rows (keyed by worktree) and its own graph namespace `<project>/<repo>`.
- Project-level relations live in the `<project>` namespace: the project CONTAINS each repository, and contract links
  join repositories (a client's HTTP call to `/api/orders/{}` DEPENDS_ON the endpoint another repository EXPOSES;
  a Python import of a module that another repository defines). Contract links are `inferred` and cite the calling
  file.
- Repository identity: name, path, current branch and commit, and an optional `owner` and `write` flag from
  `[repos.<name>]`. Writes to a repository need its own authorization: `write = true` in the config is necessary
  but not sufficient; a change plan only proposes changes and lists the approvals it needs. Nothing here edits,
  commits or pushes anything.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .graph import KnowledgeGraph
from .graph_extract import namespace_for, update_graph
from .impact import analyze
from .index import Index
from .workspace import GitError, git


@dataclass
class RepoIdentity:
    name: str
    path: str
    namespace: str
    branch: str | None
    commit: str | None
    owner: str | None
    write_allowed: bool


@dataclass
class RepoChange:
    repo: str
    namespace: str
    evidence: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    proposal: str = ""
    approval: str = ""


@dataclass
class ChangePlan:
    change: str
    origin: str
    repos: list[RepoChange] = field(default_factory=list)
    unaffected: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    applied: bool = False  # always False: plans are proposals

    def to_dict(self) -> dict:
        return asdict(self)

    def to_markdown(self) -> str:
        out = [f"# Cross-repository change plan: {self.change}", f"Origin repository: {self.origin}", ""]
        for r in self.repos:
            out += [f"## {r.repo}", f"Proposal: {r.proposal}", f"Approval: {r.approval}", "Evidence:"]
            out += [f"- {e}" for e in r.evidence[:12]] or ["- none"]
            out += ["Files:"] + ([f"- {f}" for f in r.files[:20]] or ["- none"])
            out += ["Tests:"] + ([f"- {t}" for t in r.tests[:20]] or ["- none found (add tests)"]) + [""]
        out += ["## Not affected (no evidence found)"] + ([f"- {u}" for u in self.unaffected] or ["- none"])
        out += ["", "## Unknowns"] + [f"- {u}" for u in self.unknowns]
        out += ["", "_This plan changes nothing. Each repository needs its own write authorization._"]
        return "\n".join(out) + "\n"


class CrossRepo:
    def __init__(self, config, graph: KnowledgeGraph | None = None, index: Index | None = None):
        if not config.repos:
            raise ValueError("no repositories in this workspace: add [repos.<name>] entries")
        self.config = config
        self.g = graph or KnowledgeGraph.for_config(config)
        self.ix = index or Index.for_config(config)
        self.project = namespace_for(config, None, "x").split("/", 1)[0]

    def namespaces(self, repos=None) -> dict[str, str]:
        names = repos or list(self.config.repos)
        unknown = [r for r in names if r not in self.config.repos]
        if unknown:
            raise ValueError(f"not authorized for this workspace: {unknown}")
        return {r: namespace_for(self.config, self.config.repos[r], r) for r in names}

    def identities(self) -> list[RepoIdentity]:
        out = []
        raw = self.config.table("repos")
        for name, path in self.config.repos.items():
            try:
                branch = git(path, "rev-parse", "--abbrev-ref", "HEAD").strip()
                commit = git(path, "rev-parse", "HEAD").strip()
            except (GitError, OSError):
                branch = commit = None
            r = raw.get(name, {}) if isinstance(raw.get(name), dict) else {}
            out.append(
                RepoIdentity(
                    name,
                    str(path),
                    self.namespaces([name])[name],
                    branch,
                    commit,
                    r.get("owner"),
                    bool(r.get("write", False)),
                )
            )
        return out

    def update(self, full: bool = False) -> dict:
        out = {}
        for ident in self.identities():
            if ident.commit is None:
                out[ident.name] = {"error": "not a git repository"}
                continue
            st = update_graph(self.config, Path(ident.path), full=full, repo=ident.name, index=self.ix, graph=self.g)
            node = self.g.get(ident.namespace, "repository", ident.namespace)
            self.g.upsert_node(
                ident.namespace,
                "repository",
                ident.namespace,
                ident.name,
                method="config",
                version=ident.commit,
                attrs={
                    **node.attrs,
                    "branch": ident.branch,
                    "commit": ident.commit,
                    "owner": ident.owner,
                    "path": ident.path,
                },
            )
            self.g.upsert_node(self.project, "project", self.project, method="config", sensitivity="public")
            self.g.upsert_edge(
                self.project,
                "CONTAINS",
                self.g.get(self.project, "project", self.project).id,
                node.id,
                method="config",
            )
            out[ident.name] = st["graph"]
        out["links"] = self.link()
        return out

    def link(self) -> int:
        """Recompute project-level contract links between repositories."""
        g, nss = self.g, self.namespaces()
        g.db.execute("DELETE FROM edges WHERE ns=? AND method LIKE 'link:xrepo-%'", (self.project,))
        endpoints = {}
        modules = {}
        for repo, ns in nss.items():
            for ep in g.nodes_in([ns], "api_endpoint"):
                endpoints.setdefault(ep.key.split(" ", 1)[1], []).append((repo, ep))
            for m in g.nodes_in([ns], "module"):
                modules.setdefault(m.key, []).append((repo, m))
        n = 0
        for repo, ns in nss.items():
            for f in g.nodes_in([ns], "file"):
                facts = f.attrs.get("facts") or {}
                for verb, path, *_ in facts.get("http", []):
                    for other, ep in endpoints.get(path, []):
                        ev = ep.key.split(" ", 1)[0]
                        if other == repo or ev not in (verb, "ROUTE", "ALL", "API_ROUTE"):
                            continue
                        g.upsert_edge(
                            self.project,
                            "DEPENDS_ON",
                            f.id,
                            ep.id,
                            source=f"{repo}:{f.key}",
                            version=f.version,
                            method="link:xrepo-http",
                            status="inferred",
                            confidence=0.8,
                            attrs={"from": repo, "to": other},
                        )
                        n += 1
                mods = list(facts.get("imports", [])) + [m for m, _, _ in facts.get("from", [])]
                for mod in mods:
                    for other, m in modules.get(mod, []):
                        if other != repo and g.get(ns, "module", mod) is None:
                            g.upsert_edge(
                                self.project,
                                "DEPENDS_ON",
                                f.id,
                                m.id,
                                source=f"{repo}:{f.key}",
                                version=f.version,
                                method="link:xrepo-import",
                                status="inferred",
                                confidence=0.7,
                                attrs={"from": repo, "to": other},
                            )
                            n += 1
        return n

    def plan(self, target: str, origin: str, change: str = "", repos=None, max_depth: int = 4) -> ChangePlan:
        nss = self.namespaces(repos)
        if origin not in nss:
            raise ValueError(f"origin repository {origin!r} is not in the authorized set")
        rep = analyze(
            self.g, target, list(nss.values()), change=change or f"change {target} in {origin}", max_depth=max_depth
        )
        by_ns = {v: k for k, v in nss.items()}
        grouped: dict[str, list] = defaultdict(list)
        for a in rep.affected:
            grouped[by_ns.get(a.ns, a.ns)].append(a)
        plan = ChangePlan(rep.change, origin, unknowns=rep.unknowns)
        writable = {i.name: i.write_allowed for i in self.identities() if i.name in nss}
        for repo in nss:
            items = grouped.get(repo, [])
            if repo != origin and not items:
                plan.unaffected.append(repo)
                continue
            rc = RepoChange(repo, nss[repo])
            rc.evidence = [f"{a.ref}: {a.path}" for a in items]
            rc.files = list(dict.fromkeys(a.source for a in items if a.source and a.source != "git"))
            if repo == origin:
                rc.evidence = [f"target: {t}" for t in rep.targets] + rc.evidence
                origin_files = [s.split(":", 1)[1] for s in rep.files_to_inspect if s.startswith(nss[repo] + ":")]
                rc.files = list(dict.fromkeys(origin_files + rc.files))
            rc.tests = list(dict.fromkeys(a.source for a in items if a.category == "test" and a.source))
            if repo == origin:
                rc.proposal = f"Make the change to {target}; keep the contract compatible or version it."
            else:
                kinds = sorted({a.category for a in items})
                rc.proposal = f"Update the {', '.join(kinds)} that depend on {target} to the new contract."
            flag = "write allowed in config" if writable.get(repo) else "write not enabled in config"
            rc.approval = f"Separate owner authorization required to modify '{repo}' ({flag})."
            plan.repos.append(rc)
        return plan

    def close(self) -> None:
        self.g.close()
        self.ix.close()
