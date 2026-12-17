"""M3 commands: knowledge graph, impact, cross-repository plans, agents, skills, workflows, connectors, plugins,
knowledge lifecycle and request planning. Kept apart from cli.py and cli_m2.py so earlier command surfaces stay
unchanged. None of these commands calls a model provider."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .config import Config


def _root(args) -> Path:
    return Path(getattr(args, "project", None) or os.getcwd()).resolve()


def _out(obj, as_json: bool = True) -> None:
    if isinstance(obj, str) and not as_json:
        print(obj)
    else:
        print(json.dumps(obj, indent=2, sort_keys=True, default=str))


def _ns_all(cfg, root):
    from .graph_extract import namespace_for

    if cfg.repos:
        return [namespace_for(cfg, p, n) for n, p in cfg.repos.items()]
    return [namespace_for(cfg, root)]


def cmd_graph(args) -> int:
    from .graph import KnowledgeGraph
    from .graph_extract import namespace_for, update_graph
    from .graphrag import HybridRetriever
    from .index import Index

    root = _root(args)
    cfg = Config.load(root)
    if args.action in ("update", "rebuild"):
        if cfg.repos:
            from .crossrepo import CrossRepo

            x = CrossRepo(cfg)
            try:
                _out(x.update(full=args.action == "rebuild"))
            finally:
                x.close()
        else:
            _out(update_graph(cfg, root, full=args.action == "rebuild"))
        return 0
    g = KnowledgeGraph.for_config(cfg)
    try:
        if args.action == "status":
            _out(g.stats())
        elif args.action == "query":
            q = " ".join(args.query)
            if not q:
                sys.exit("error: graph query needs a question")
            ix = Index.for_config(cfg)
            try:
                res = HybridRetriever(g, _ns_all(cfg, root), index=ix, worktree=root, config=cfg).retrieve(q)
            finally:
                ix.close()
            if args.json:
                _out({"plan": res.plan.__dict__, "fallback": res.fallback, "stale": res.stale,
                      "evidence": [e.__dict__ for e in res.evidence]})  # fmt: skip
            else:
                print(res.render(args.max_chars) or "no evidence found (graph fallback: M2 retrieval found nothing)")
        elif args.action == "export":
            ns = args.namespace or namespace_for(cfg, root)
            _out(g.export(ns))
        elif args.action == "history":
            _out(g.history(args.limit))
    finally:
        g.close()
    return 0


def cmd_impact(args) -> int:
    from .graph import KnowledgeGraph
    from .impact import analyze

    root = _root(args)
    cfg = Config.load(root)
    g = KnowledgeGraph.for_config(cfg)
    try:
        rep = analyze(g, args.target, _ns_all(cfg, root), change=args.change or "", max_depth=args.depth)
    finally:
        g.close()
    _out(rep.to_dict()) if args.json else print(rep.to_markdown())
    return 0


def cmd_xrepo(args) -> int:
    from .crossrepo import CrossRepo

    cfg = Config.load(_root(args))
    try:
        x = CrossRepo(cfg)
    except ValueError as exc:
        sys.exit(f"error: {exc}")
    try:
        if args.action == "status":
            _out([i.__dict__ for i in x.identities()])
        elif args.action == "update":
            _out(x.update())
        elif args.action == "plan":
            if not (args.target and args.origin):
                sys.exit("error: xrepo plan needs a target and --origin")
            try:
                plan = x.plan(args.target, args.origin, args.change or "", repos=args.repo or None)
            except ValueError as exc:
                sys.exit(f"error: {exc}")
            _out(plan.to_dict()) if args.json else print(plan.to_markdown())
    finally:
        x.close()
    return 0


def cmd_agents(args) -> int:
    from .agents import AgentError, AgentRegistry
    from .plugins import active_plugins

    cfg = Config.load(_root(args))
    reg = AgentRegistry.load(cfg.state_dir, extra=[a for p in active_plugins(cfg) for a in p.agents])
    try:
        if args.action == "list":
            rows = reg.describe()
            if args.json:
                _out(rows)
            else:
                for a in rows:
                    print(f"{a['id']:<14} {a['status']:<10} {a['agt_id'] or '-':<8} {a['role']}")
        elif args.action == "show":
            _out(reg.describe() if not args.name else [a for a in reg.describe() if a["id"] == args.name])
        elif args.action == "validate":
            errs = reg.validate()
            _out({"ok": not errs, "errors": errs})
            return 1 if errs else 0
        elif args.action in ("enable", "disable"):
            reg.set_status(args.name, "active" if args.action == "enable" else "inactive")
            print(f"{args.name}: {reg.get(args.name).status}")
    except AgentError as exc:
        sys.exit(f"error: {exc}")
    return 0


def cmd_skills(args) -> int:
    from dataclasses import asdict

    from .plugins import active_plugins, project_skills
    from .skill_engine import SkillError, import_skill, scan_imports

    root = _root(args)
    cfg = Config.load(root)
    eng = project_skills(cfg, active_plugins(cfg))
    try:
        if args.action == "list":
            for s in sorted(eng.skills.values(), key=lambda s: s.name):
                print(f"{s.command:<20} v{s.version:<7} {s.status:<9} {s.origin:<9} {s.description}")
        elif args.action == "show":
            _out(asdict(eng.skills[args.name]) if args.name in eng.skills else {"error": "unknown skill"})
        elif args.action == "select":
            _out([s.name for s in eng.select(args.name or "")])
        elif args.action in ("enable", "disable"):
            eng.set_status(args.name, "active" if args.action == "enable" else "disabled")
            print(f"{args.name}: {eng.skills[args.name].status}")
        elif args.action == "scan-imports":
            _out([asdict(i) for i in scan_imports(root)])
        elif args.action == "import":
            src = (root / args.name).resolve()
            if not src.is_relative_to(root) or not src.is_file():
                sys.exit("error: import a file inside this project")
            sk = import_skill(cfg.state_dir, src)
            print(f"imported {sk.name} as disabled; review .agentforge/skills/{sk.name}/SKILL.md, then enable it")
    except SkillError as exc:
        sys.exit(f"error: {exc}")
    return 0


def _workflow(name: str, root: Path, plugins):
    from .workflow import BUILTIN, Workflow, builtin

    p = root / name
    if p.suffix in (".toml", ".json") and p.is_file():
        return Workflow.load(p)
    for pl in plugins:
        for w in pl.workflows:
            if w.name == name:
                return w
    return builtin(name) if name in {w.name for w in BUILTIN} else None


def cmd_workflow(args) -> int:
    from dataclasses import asdict

    from .agents import AgentRegistry
    from .connectors import ConnectorHub
    from .graph import KnowledgeGraph
    from .plugins import active_plugins, project_skills, research_tools
    from .workflow import BUILTIN, WorkflowEngine, validate

    root = _root(args)
    cfg = Config.load(root)
    plugins = active_plugins(cfg)
    agents = AgentRegistry.load(cfg.state_dir, extra=[a for p in plugins for a in p.agents])
    skills = project_skills(cfg, plugins)
    if args.action == "list":
        for w in BUILTIN + [w for p in plugins for w in p.workflows if w.domain != "software"]:
            print(f"{w.name:<20} v{w.version:<6} {w.domain:<9} {w.description}")
        return 0
    if args.action in ("status", "history", "cancel"):
        eng = WorkflowEngine(cfg.state_dir)
        if args.action == "cancel":
            eng.cancel(args.run_id)
            print(f"cancel requested for {args.run_id}")
        else:
            _out(asdict(eng.load(args.run_id)) if args.action == "status" else eng.history(args.run_id))
        return 0
    wf = _workflow(args.name or "", root, plugins)
    if wf is None:
        sys.exit(f"error: unknown workflow {args.name!r}")
    if args.action == "show":
        _out(asdict(wf))
        return 0
    errs = validate(wf, agents, skills)
    if args.action == "validate":
        _out({"ok": not errs, "errors": errs})
        return 1 if errs else 0
    if errs:
        sys.exit("error: invalid workflow: " + "; ".join(errs))
    has_agents = any(s.type == "agent" for s in wf.steps)
    if has_agents and not args.agents:
        sys.exit(
            "error: this workflow has agent steps, which call providers. Add --agents to run them (authored steps "
            "run as Tasks in their own worktrees, read-only steps as one provider call each; nothing is merged)."
        )
    hub = ConnectorHub.from_config(cfg)
    g = KnowledgeGraph.for_config(cfg, plugins=plugins)
    from .graph_extract import namespace_for
    from .workflow_exec import kernel_tools

    tools = kernel_tools(cfg, None)
    if any(p.id == "research" for p in plugins):
        tools.update(research_tools(hub, g, namespace_for(cfg, root, "research")))
    executor = None
    if has_agents:
        from .adapters import build_adapters
        from .ledger import Ledger
        from .workflow_exec import AgentExecutor

        led = Ledger(cfg.db_path)
        executor = AgentExecutor(cfg, led, build_adapters(cfg), agents, args.run_id, max_steps=args.max_agent_steps)
    eng = WorkflowEngine(cfg.state_dir, tools=tools, executor=executor, agents=agents, skills=skills)
    inputs = json.loads(args.inputs) if args.inputs else {}
    try:
        if args.action == "run":
            run = eng.start(wf, args.run_id, inputs)
        else:
            run = eng.resume(wf, args.run_id, approve=args.approve or [])
    except ValueError as exc:
        sys.exit(f"error: {exc}")
    finally:
        g.close()
    _out(asdict(run))
    return 0 if run.status in ("done", "awaiting_approval") else 1


def cmd_connectors(args) -> int:
    from .connectors import Approval, ConnectorHub

    cfg = Config.load(_root(args))
    hub = ConnectorHub.from_config(cfg)
    if args.action == "list":
        _out(hub.describe())
    elif args.action == "health":
        _out({n: hub.health(n) for n in ([args.name] if args.name else list(hub.reg))})
    elif args.action in ("enable", "disable"):
        try:
            hub.set_enabled(args.name, args.action == "enable")
        except ValueError as exc:
            sys.exit(f"error: {exc}")
        print(f"{args.name}: {'enabled' if args.action == 'enable' else 'disabled'}")
    elif args.action == "call":
        params = json.loads(args.params) if args.params else {}
        approval = Approval(args.name, args.capability) if args.approve_write else None
        env = hub.call(args.name, args.capability, params, approval)
        _out(env)
        return 0 if env["ok"] else 1
    elif args.action == "audit":
        _out(hub.audit())
    return 0


def cmd_plugins(args) -> int:
    from .connectors import ConnectorHub
    from .plugins import configure, health, installed_plugins, read_manifest, registrations, validate_plugin

    cfg = Config.load(_root(args))
    hub = ConnectorHub.from_config(cfg)
    act = args.action
    changing = act in ("register", "install", "enable", "disable", "rollback")
    if changing and (not args.yes or not (args.name or args.manifest)):
        sys.exit("error: name the plugin or supply a manifest and pass --yes to approve the registration change")
    try:
        if args.manifest:
            if act not in ("validate", "register", "install") or args.name:
                raise ValueError("pass --manifest by itself with validate, register or install")
            plugins = [read_manifest(cfg.root / args.manifest)]
        else:
            if act == "install":
                raise ValueError("install needs --manifest")
            plugins = [p for p in installed_plugins(cfg) if not args.name or p.id == args.name]
        if not plugins:
            raise ValueError(f"unknown plugin {args.name!r}")
        if changing:
            configure(cfg, plugins[0], hub, act)
            if act == "rollback":
                plugins = [p for p in installed_plugins(cfg) if p.id == args.name]
    except (OSError, ValueError) as exc:
        sys.exit(f"error: {exc}")
    state = registrations(cfg)
    rows = []
    for p in plugins:
        errs = health(cfg, p, hub) if args.action == "health" else validate_plugin(p, cfg.state_dir, hub)
        registered_version, enabled = state.get(p.id, (p.version, not args.manifest))
        rows.append(
            {
                "id": p.id,
                "name": p.name,
                "version": p.version,
                "registered_version": registered_version,
                "enabled": enabled and registered_version == p.version,
                "workflows": [w.name for w in p.workflows],
                "entity_types": p.entity_types,
                "connectors": p.connectors,
                "ok": not errs,
                "errors": errs,
            }
        )
    _out(rows)
    return 0 if all(r["ok"] for r in rows) or args.action == "list" else 1


def cmd_knowledge(args) -> int:
    from .graph import KnowledgeGraph
    from .graph_extract import namespace_for
    from .index import Index
    from .knowledge import KnowledgeLifecycle
    from .ledger import Ledger
    from .memory import Memory

    root = _root(args)
    cfg = Config.load(root)
    g, ix = KnowledgeGraph.for_config(cfg), Index.for_config(cfg)
    ledger = Ledger(cfg.db_path)
    kl = KnowledgeLifecycle(g, ix, Memory(ledger, root), cfg.state_dir)
    ns = args.namespace or namespace_for(cfg, root)
    try:
        if args.action == "report":
            _out(kl.report(ns, root))
        elif args.action == "expire":
            _out({"expired": kl.expire(ns)})
        elif args.action == "reverify":
            _out(kl.reverify(ns, root))
        elif args.action == "export":
            out = Path(args.output) if args.output else None
            data = kl.export(ns, out)
            _out({"nodes": len(data["nodes"]), "edges": len(data["edges"]), "file": str(out) if out else None})
        elif args.action == "backup":
            _out({"backup": str(kl.backup_decisions())})
        elif args.action == "recover":
            wts = {namespace_for(cfg, p, n): p for n, p in cfg.repos.items()} or {ns: root}
            _out(kl.recover(wts))
        elif args.action == "delete":
            if not args.yes:
                sys.exit("error: deleting knowledge needs --yes")
            _out({"deleted": kl.delete(ns, args.source)})
        elif args.action == "purge-hypotheses":
            _out({"purged": kl.purge_hypotheses(ns, args.days)})
    finally:
        g.close()
        ix.close()
        ledger.close()
    return 0


def cmd_plan(args) -> int:
    from .ledger import Ledger
    from .m3 import plan_request

    root = _root(args)
    cfg = Config.load(root)
    req = sys.stdin.read() if args.request == ["-"] else " ".join(args.request)
    ledger = Ledger(cfg.db_path)
    try:
        _out(plan_request(cfg, ledger, req, root))
    finally:
        ledger.close()
    return 0


def cmd_m3_eval(args) -> int:
    from .m3_eval import run_eval, to_markdown

    res = run_eval()
    if args.out:
        Path(args.out).write_text(to_markdown(res), encoding="utf-8")
    _out(res) if args.json else print(to_markdown(res))
    return 0


def register(sub) -> None:
    gr = sub.add_parser("graph", help="knowledge graph: update, rebuild, status, query, export, history")
    gr.add_argument("action", choices=["update", "rebuild", "status", "query", "export", "history"])
    gr.add_argument("query", nargs="*")
    gr.add_argument("--namespace")
    gr.add_argument("--max-chars", type=int, default=4000)
    gr.add_argument("--limit", type=int, default=50)
    gr.add_argument("--json", action="store_true")
    gr.set_defaults(fn=cmd_graph)
    im = sub.add_parser("impact", help="dependency and impact analysis for a symbol, file, endpoint or table")
    im.add_argument("target")
    im.add_argument("--change", help="describe the proposed change")
    im.add_argument("--depth", type=int, default=4)
    im.add_argument("--json", action="store_true")
    im.set_defaults(fn=cmd_impact)
    xr = sub.add_parser("xrepo", help="cross-repository intelligence: status, update, plan (never writes)")
    xr.add_argument("action", choices=["status", "update", "plan"])
    xr.add_argument("target", nargs="?")
    xr.add_argument("--origin")
    xr.add_argument("--change")
    xr.add_argument("--repo", action="append", help="limit to these repositories (repeatable)")
    xr.add_argument("--json", action="store_true")
    xr.set_defaults(fn=cmd_xrepo)
    ag = sub.add_parser("agents", help="agent registry: list, show, validate, enable, disable")
    ag.add_argument("action", choices=["list", "show", "validate", "enable", "disable"])
    ag.add_argument("name", nargs="?")
    ag.add_argument("--json", action="store_true")
    ag.set_defaults(fn=cmd_agents)
    sk = sub.add_parser("skills", help="skill engine: list, show, select, enable, disable, scan-imports, import")
    sk.add_argument("action", choices=["list", "show", "select", "enable", "disable", "scan-imports", "import"])
    sk.add_argument("name", nargs="?", help="skill name, request text (select) or file (import)")
    sk.set_defaults(fn=cmd_skills)
    wf = sub.add_parser("workflow", help="workflows: list, show, validate, run, resume, status, history, cancel")
    wf.add_argument("action", choices=["list", "show", "validate", "run", "resume", "status", "history", "cancel"])
    wf.add_argument("name", nargs="?", help="workflow name or .toml/.json file")
    wf.add_argument("--run-id", default="run-1")
    wf.add_argument("--inputs", help="JSON object of inputs")
    wf.add_argument("--approve", action="append", help="resume: approval step id granted by the owner")
    wf.add_argument("--agents", action="store_true", help="run agent steps (provider calls; Tasks never merge)")
    wf.add_argument("--max-agent-steps", type=int, default=8, help="stop starting agent steps after this many")
    wf.set_defaults(fn=cmd_workflow)
    co = sub.add_parser("connectors", help="connector hub: list, health, enable, disable, call, audit")
    co.add_argument("action", choices=["list", "health", "enable", "disable", "call", "audit"])
    co.add_argument("name", nargs="?")
    co.add_argument("capability", nargs="?")
    co.add_argument("--params", help="JSON object")
    co.add_argument("--approve-write", action="store_true", help="owner approval for this one write call")
    co.set_defaults(fn=cmd_connectors)
    pl = sub.add_parser("plugins", help="manage bundled and compatible declarative domain plugins")
    pl.add_argument(
        "action", choices=["list", "validate", "health", "register", "install", "enable", "disable", "rollback"]
    )
    pl.add_argument("name", nargs="?")
    pl.add_argument("--manifest", help="path to a Nexora domain plugin JSON manifest")
    pl.add_argument("--yes", action="store_true", help="approve the registration change")
    pl.set_defaults(fn=cmd_plugins)
    kn = sub.add_parser("knowledge", help="knowledge lifecycle: report, expire, reverify, export, backup, recover")
    kn.add_argument(
        "action", choices=["report", "expire", "reverify", "export", "backup", "recover", "delete", "purge-hypotheses"]
    )
    kn.add_argument("--namespace")
    kn.add_argument("--source", help="delete: only what this file asserted")
    kn.add_argument("--output")
    kn.add_argument("--days", type=float, default=30)
    kn.add_argument("--yes", action="store_true")
    kn.set_defaults(fn=cmd_knowledge)
    pn = sub.add_parser("plan", help="M3 request plan: evidence, impact, skill, workflow, agents (no model call)")
    pn.add_argument("request", nargs="+", help="the request text, or - for stdin")
    pn.set_defaults(fn=cmd_plan)
    ev = sub.add_parser("m3-eval", help="offline M3 functional evaluation on built-in fixtures (no model calls)")
    ev.add_argument("--json", action="store_true")
    ev.add_argument("--out", help="also write the Markdown report here")
    ev.set_defaults(fn=cmd_m3_eval)
