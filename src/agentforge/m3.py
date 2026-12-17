"""Integrated M3 request flow (M3 Phase 14). Deterministic planning; execution stays with the M1/M2 kernel.

`plan_request()` runs spec steps 1-10 and reports 11-17 as the next action:
 1 receive the request; 2 resolve project, namespaces and data-sharing policy; 3 classify intent, complexity and
 sensitivity; 4 cache eligibility; 5 index and memory evidence; 6 graph relationships; 7 impact analysis when the
 request asks for a change; 8 skill and workflow; 9 agents; 10 bounded context. Execution (11), validation (12),
 independent review (13), owner approval (14), usage recording (15) and knowledge updates (16) happen in
 `agentforge ask` (read-only, M2 pipeline) or `agentforge run` (M1 isolated worktree, gates, review, never merges);
 the plan names which and lists the approvals required.

A greeting or other trivial text takes the light path: no index, no graph, no agents. Every subsystem can be
switched off under `[m3]` (`enabled`, `graph`, `impact`, `skills`, `workflows`, `agents`) and falls back to M2
behaviour.
"""

from __future__ import annotations

import re
from pathlib import Path

M3_STAGES = ("graph", "impact", "skills", "workflows", "agents")
CHANGE = re.compile(r"\b(change|modify|refactor|rename|remove|delete|fix|update|replace|migrate|add)\b", re.I)
SKILL_WORKFLOW = {
    "fix-bug": "bug-fix",
    "review-code": "code-review",
    "security-audit": "security-audit",
    "research": "research",
    "create-document": "documentation",
    "generate-tests": "feature",
}


def features3(config, explicit: bool = False) -> dict:
    """[m3] switches. `explicit` (a direct M3 command such as `agentforge plan`) turns M3 on unless the config
    disables it with `enabled = false`; the `ask` pipeline needs `enabled = true`."""
    t = config.table("m3") if hasattr(config, "table") else {}
    on = bool(t.get("enabled", explicit))
    return {"enabled": on, **{s: on and bool(t.get(s, True)) for s in M3_STAGES}}


def graph_evidence(
    config, root: Path, request: str, max_chars: int | None = None, *, index=None, indexed=None
) -> tuple[str, dict]:
    """Graph evidence for the M2 `ask` pipeline: incremental update, then bounded GraphRAG (no lexical duplicate)."""
    from .graph import KnowledgeGraph
    from .graph_extract import Extractor, namespace_for
    from .graphrag import HybridRetriever
    from .index import Index

    t = config.table("m3")
    max_chars = max_chars or int(t.get("graph_chars", 2500))
    g, ix = KnowledgeGraph.for_config(config), index or Index.for_config(config)
    try:
        ns = namespace_for(config, root)
        indexed = indexed if indexed is not None else ix.update(root)
        updated = Extractor(g, ix, root, ns, commits=int(t.get("graph_commits", 30))).update(head=indexed["head"])
        info = {"update": updated}
        res = HybridRetriever(g, [ns], config=config).retrieve(request, lexical=0)
        graph_items = [e for e in res.evidence if e.kind == "graph"]
        if res.fallback or not graph_items:
            return "", info | {"fallback": True, "unresolved": res.unresolved}
        res.evidence = graph_items
        return res.render(max_chars), info | {
            "items": len(graph_items),
            "intent": res.plan.intent,
            "stale": res.stale,
            "paths": sorted({e.path for e in graph_items if e.path}),
        }
    except Exception as exc:  # noqa: BLE001 - the graph is optional: any failure falls back to M2 retrieval
        return "", {"fallback": True, "error": type(exc).__name__}
    finally:
        g.close()
        if index is None:
            ix.close()


def plan_request(config, ledger, request: str, root: Path | None = None) -> dict:
    from .agents import AgentRegistry
    from .graph import KnowledgeGraph
    from .graph_extract import Extractor, namespace_for
    from .graphrag import HybridRetriever
    from .impact import analyze
    from .index import Index
    from .memory import Memory
    from .routing_policy import signals
    from .sensitivity import classify, project_policy

    root = Path(root or config.root).resolve()
    f = features3(config, explicit=True)
    out: dict = {"request": request, "features": f, "steps": []}
    sig = signals(request)
    sens = classify(request).level
    out["classification"] = {"intent": sig.intent, "complexity": sig.complexity, "sensitivity": sens}
    out["steps"] += ["receive", "classify"]
    if sig.intent == "text" and sig.complexity == "trivial" and not CHANGE.search(request):
        out["path"] = "light"
        out["next"] = "answer directly (no repository indexing, graph traversal or agents)"
        return out
    out["path"] = "full"
    namespaces = [namespace_for(config, root)]
    if config.repos:
        namespaces = [namespace_for(config, p, n) for n, p in config.repos.items()]
    out["project"] = {"namespaces": namespaces, "data_sharing": project_policy(config)}
    out["steps"].append("resolve-project")
    code = sig.intent == "code" or bool(CHANGE.search(request))
    out["cache_eligible"] = code
    out["steps"].append("cache-check")
    g = ix = None
    try:
        ix = Index.for_config(config)
        g = KnowledgeGraph.for_config(config) if f["graph"] else None
        worktrees = dict(config.repos) or {root.name: root}
        for name, wt in worktrees.items():
            indexed = ix.update(Path(wt))
            if g is not None:
                Extractor(g, ix, Path(wt), namespace_for(config, Path(wt), name if config.repos else None)).update(
                    head=indexed["head"]
                )
        mem = Memory(ledger, root) if ledger is not None else None
        r = HybridRetriever(g, namespaces, index=ix, worktree=root, memory=mem, config=config)
        res = r.retrieve(request)
        out["evidence"] = [{"kind": e.kind, "status": e.status, "cite": e.cite()} for e in res.evidence]
        out["graph_fallback"] = res.fallback
        out["stale"] = res.stale
        out["steps"] += ["retrieve-index-memory"] + (["retrieve-graph"] if g is not None else [])
        if f["impact"] and g is not None and CHANGE.search(request) and res.plan.entities:
            reps = [x for x in (analyze(g, e, namespaces) for e in res.plan.entities[:6]) if x.targets][:2]
            if reps:
                out["impact"] = [x.to_dict() for x in reps]
                out["steps"].append("impact")
        out["context_chars"] = len(res.render(int(config.table("m3").get("graph_chars", 2500))))
    finally:
        if g is not None:
            g.close()
        if ix is not None:
            ix.close()
    from .plugins import active_plugins, project_skills

    plugins = active_plugins(config) if f["skills"] or f["agents"] else []
    skill = wf = chosen_skill = None
    if f["skills"]:
        chosen = project_skills(config, plugins).select(request)
        chosen_skill = chosen[0] if chosen else None
        skill = chosen_skill.name if chosen_skill else None
        out["skill"] = skill
        out["steps"].append("select-skill")
    if f["workflows"]:
        wf = SKILL_WORKFLOW.get(skill) if skill else None
        if wf is None and skill:
            wf = next((w.name for p in plugins for w in p.workflows if any(s.skill == skill for s in w.steps)), None)
        if wf is None and CHANGE.search(request):
            wf = "feature"
        out["workflow"] = wf
    if f["agents"]:
        caps = chosen_skill.capabilities if chosen_skill else (["coding"] if code else ["research"])
        agents = AgentRegistry.load(config.state_dir, extra=[a for p in plugins for a in p.agents])
        out["agents"] = [a.id for a in agents.select(caps)]
        out["steps"].append("select-agents")
    out["steps"].append("bound-context")
    writes = bool(CHANGE.search(request))
    out["next"] = (
        "agentforge run <task.toml> (isolated worktree, gates, independent review; merge stays with the owner)"
        if writes
        else "agentforge ask (read-only M2 pipeline; data sharing and budgets apply)"
    )
    out["approvals"] = (["owner approval before merge"] if writes else []) + (
        ["separate authorization per affected repository"] if len(namespaces) > 1 and writes else []
    )
    return out
