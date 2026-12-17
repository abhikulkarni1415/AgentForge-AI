"""M2 commands: model registry, routing explanation, context lifecycle, memory, cache and index.

Kept apart from cli.py so the M1 command surface stays unchanged.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .adapters import build_adapters
from .config import Config


def _root(args) -> Path:
    return Path(getattr(args, "project", None) or os.getcwd()).resolve()


def _print_json(obj) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True, default=str))


# --- models (Phase 2) ---


def cmd_models(args) -> int:
    from dataclasses import asdict

    from .registry import Registry, RegistryError

    root = _root(args)
    cfg = Config.load(root)
    adapters = build_adapters(cfg)
    try:
        reg = Registry.load(cfg.state_dir)
        action = args.action
        if action in ("enable", "disable", "deprecate", "add") and not (args.provider and args.model):
            sys.exit(f"error: `models {action}` needs a provider and a model id")
        if action == "refresh":
            only = [args.provider] if args.provider else None
            for w in reg.sync(cfg, adapters, discover=True, only=only):
                print(f"warning: {w}", file=sys.stderr)
            reg.save()
        elif action == "add":
            reasoning = [x.strip() for x in (args.reasoning or "").split(",") if x.strip()] or None
            rec = reg.add_manual(cfg, adapters, args.provider, args.model, args.display, reasoning)
            reg.save()
            print(f"added {rec.key} as a disabled candidate; enable it with `models enable`")
            return 0
        elif action in ("enable", "disable", "deprecate"):
            rec = reg.set_state(args.provider, args.model, action)
            reg.save()
            print(f"{rec.key}: {rec.lifecycle}, {'enabled' if rec.enabled else 'disabled'}")
            return 0
        else:
            reg.sync(cfg, adapters, discover=False)
    except RegistryError as exc:
        sys.exit(f"error: {exc}")
    recs = reg.list(args.provider)
    if args.json:
        _print_json([asdict(r) for r in recs])
        return 0
    if not recs:
        print("no models known; run `models refresh` or `models add`")
    for r in recs:
        levels = ",".join(r.reasoning_levels or []) or "-"
        state = "on " if r.enabled else "off"
        print(f"{state} {r.key:40} {r.lifecycle:10} {r.data_class:12} reasoning={levels} source={r.source}")
    return 0


# --- route (Phase 3) ---


def cmd_route(args) -> int:
    from dataclasses import asdict

    from .registry import Registry, RegistryError
    from .routing_policy import route

    root = _root(args)
    cfg = Config.load(root)
    adapters = build_adapters(cfg)
    prompt = sys.stdin.read() if args.prompt == "-" else args.prompt
    try:
        reg = Registry.load(cfg.state_dir)
        reg.sync(cfg, adapters)
    except RegistryError as exc:
        sys.exit(f"error: {exc}")
    from .benchmark import routing_history
    from .ledger import Ledger

    history = routing_history(Ledger(cfg.db_path), cfg) if cfg.db_path.exists() else None
    d = route(
        prompt,
        cfg,
        adapters,
        reg,
        role=args.role,
        mode=args.mode,
        provider=args.provider,
        model=args.model,
        allow_paid=args.allow_paid,
        from_repository=args.repo_content,
        history=history,
    )
    if args.json:
        _print_json(asdict(d))
    else:
        print(d.summary())
        for line in d.explanation:
            print(f"  - {line}")
    return 1 if d.refused else 0


# --- benchmark (Phase 4) ---


def cmd_benchmark(args) -> int:
    from .benchmark import dumps, load_scenarios, profiles, run_benchmark
    from .ledger import Ledger

    root = _root(args)
    cfg = Config.load(root)
    led = Ledger(cfg.db_path)
    if args.action == "run":
        if not args.scenarios or not args.provider:
            sys.exit("error: `benchmark run` needs a scenarios file and at least one --provider")
        try:
            scenarios = load_scenarios(Path(args.scenarios))
        except (OSError, ValueError, KeyError) as exc:
            sys.exit(f"error: {exc}")
        out = run_benchmark(
            led, cfg, build_adapters(cfg), scenarios, args.provider, args.runs, args.max_calls, named=args.named
        )
        for s in out["skipped"]:
            print(f"skipped: {s}", file=sys.stderr)
        print(f"benchmark {out['bench_id']}: {out['calls']} calls")
        return 0
    rows = profiles(led, cfg)
    if args.json:
        print(dumps(rows))
        return 0
    if not rows:
        print("no usage recorded yet")
    for p in rows:
        print(
            f"{p['adapter_kind']:3} {p['provider']}/{p['model'] or '-'} effort={p['effort'] or '-'} "
            f"class={p['task_class'] or '-'} runs={p['runs']} measured={p['measured_runs']} "
            f"success={p['success_rate']} in~{p['median_input_tokens']} out~{p['median_output_tokens']} "
            f"ttfo~{p['median_ttfo_s']}s total~{p['median_duration_s']}s"
        )
    return 0


# --- index and retrieval (Phases 5 and 6) ---


def cmd_index(args) -> int:
    from dataclasses import asdict

    from .index import Index, retrieve

    root = _root(args)
    cfg = Config.load(root)
    idx = Index.for_config(cfg)
    try:
        if args.action in ("update", "rebuild"):
            stats = idx.update(root, full=args.action == "rebuild")
            _print_json(stats) if args.json else print(", ".join(f"{k} {v}" for k, v in stats.items() if k != "head"))
            return 0
        if args.action == "status":
            out = {"summary": idx.summary(root), "stale": idx.stale(root)[:50]}
            _print_json(out)
            return 0
        if not args.query:
            sys.exit("error: `index search` needs a query")
        idx.update(root)
        hits = retrieve(idx, root, " ".join(args.query), limit=args.limit, max_lines=args.max_lines)
        if args.json:
            _print_json([asdict(h) for h in hits])
        else:
            for h in hits:
                print(f"--- {h.provenance()} [{h.kind}] blob {(h.blob or '-')[:10]}\n{h.text}")
        return 0
    except RuntimeError as exc:
        sys.exit(f"error: {exc}")
    finally:
        idx.close()


# --- context lifecycle (Phase 7 / 10A) ---


def cmd_context(args) -> int:
    from .ledger import Ledger
    from .lifecycle import (
        CheckpointError,
        Lifecycle,
        Policy,
        load_checkpoint,
        make_checkpoint,
        resume_plan,
        resume_prompt,
        save_checkpoint,
        validate_checkpoint,
    )
    from .workspace import GitError, git

    root = _root(args)
    cfg = Config.load(root)
    try:
        policy = Policy.from_config(cfg)
    except ValueError as exc:
        sys.exit(f"error: {exc}")
    lc = Lifecycle.load(cfg.state_dir, args.key, policy)
    if args.action == "status":
        _print_json(lc.status())
        return 0
    if args.action == "auto":
        if args.value not in ("on", "off"):
            sys.exit("error: `context auto` needs on or off")
        lc.policy.auto = args.value == "on"
        lc.save(cfg.state_dir)
        print(f"auto-compaction {args.value} for {args.key}")
        return 0
    if args.action == "simulate":
        if not args.value:
            sys.exit("error: `context simulate` needs a JSON file of turns")
        turns = json.loads(Path(args.value).read_text(encoding="utf-8"))
        sim = Lifecycle(key="simulation", ownership=args.ownership, policy=policy)
        for t in turns:
            act = sim.observe(
                t["turn"], t.get("used"), t.get("limit"), t.get("provenance", "reported"), t.get("native")
            )
            if act["action"] == "checkpoint_and_compact":
                sim.record_compaction(t["turn"], t.get("used") or 0, act["target_tokens"], f"turn-{t['turn']}")
                sim.validated(True, t["turn"])
            print(f"turn {t['turn']}: {act['action']} ({act['reason']})")
        print(f"final state: {sim.state}")
        return 0
    led = Ledger(cfg.db_path)
    try:
        head = git(root, "rev-parse", "HEAD").strip()
        branch = git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    except GitError:
        head = branch = None
    if args.action == "compact":
        if not args.objective:
            sys.exit("error: `context compact` needs --objective (and ideally --next)")
        try:
            files = [f for f in git(root, "diff", "--name-only", "-z", "HEAD").split("\0") if f] if head else []
        except GitError:
            files = []
        cp = make_checkpoint(
            args.key,
            objective=args.objective,
            requirements=args.requirement or [],
            approvals=args.approval or [],
            branch=branch,
            head=head,
            worktree=str(root),
            changed_files=files,
            verified_facts=args.fact or [],
            hypotheses=args.hypothesis or [],
            pending_tasks=args.pending or [],
            next_step=args.next,
        )
        try:
            info = save_checkpoint(led, cfg.state_dir, cp)
        except CheckpointError as exc:
            lc.state = "paused"
            lc.save(cfg.state_dir)
            sys.exit(f"error: {exc}; the session is paused and nothing was discarded")
        lc.last_checkpoint = {"version": info["version"], "sha256": info["sha256"][:16]}
        lc.record_compaction(len(lc.turns), 0, 0, json.dumps(cp, sort_keys=True, default=str), "estimated")
        lc.validated(True, len(lc.turns))
        lc.save(cfg.state_dir)
        print(f"checkpoint v{info['version']} saved ({info['path']})")
        if lc.ownership == "provider":
            print("provider-owned session: start a fresh session and paste `agentforge context resume` output")
        return 0
    if args.action == "resume":
        try:
            cp, meta = load_checkpoint(led, args.key, args.version)
        except CheckpointError as exc:
            sys.exit(f"error: {exc}")
        issues = validate_checkpoint(
            cp, meta, repo_head=head, worktree_exists=Path(cp.get("worktree") or root).exists()
        )
        if issues and not (args.accept_stale and all(i.startswith("stale") for i in issues)):
            for i in issues:
                print(f"blocked: {i}", file=sys.stderr)
            return 1
        plan = resume_plan(led, cp, meta)
        if plan["status"] == "already_resumed" and not args.force:
            print(f"{plan['marker']} was already resumed; use --force to print the prompt again")
            return 0
        print(plan.get("prompt") or resume_prompt(cp))
        lc.state = "normal"
        lc.save(cfg.state_dir)
        return 0
    sys.exit(f"error: unknown action {args.action}")


# --- memory and cache (Phases 8 and 9) ---


def cmd_memory(args) -> int:
    from .cache import AnalysisCache
    from .ledger import Ledger
    from .memory import Memory, MemoryStoreError, render

    root = _root(args)
    cfg = Config.load(root)
    led = Ledger(cfg.db_path)
    mem = Memory(led, root)
    try:
        a = args.action
        if a == "add":
            mid = mem.add(
                " ".join(args.text),
                args.kind,
                args.category,
                args.source,
                task_id=args.task,
                watch=args.watch,
                ttl_days=args.ttl_days,
            )
            print(f"memory #{mid} saved as {args.kind}")
        elif a == "promote":
            mem.promote(int(args.text[0]), args.source, " ".join(args.text[1:]))
            print(f"memory #{args.text[0]} is now a verified fact")
        elif a in ("invalidate", "delete"):
            mid = int(args.text[0])
            mem.invalidate(mid, " ".join(args.text[1:]) or "owner") if a == "invalidate" else mem.delete(mid)
            print(f"memory #{mid} {a}d")
        elif a == "purge":
            print(f"{mem.purge(args.older_than_days)} records deleted")
        elif a == "export":
            _print_json(mem.export())
        elif a == "cache-stats":
            _print_json(AnalysisCache(led, root).stats())
        elif a == "cache-clear":
            print(f"{AnalysisCache(led, root).clear()} cache entries removed")
        else:
            text = render(mem.recall(" ".join(args.text), data_class=args.data_class, config=cfg))
            print(text or "no relevant memory")
    except (MemoryStoreError, ValueError, IndexError) as exc:
        sys.exit(f"error: {exc}")
    return 0


# --- ask and runtime (Phases 11 and 12) ---


def cmd_ask(args) -> int:
    from dataclasses import asdict

    from .ledger import Ledger
    from .pipeline import Pipeline

    root = _root(args)
    cfg = Config.load(root)
    prompt = sys.stdin.read() if args.prompt == ["-"] else " ".join(args.prompt)
    pipe = Pipeline(cfg, build_adapters(cfg), Ledger(cfg.db_path), root)
    rep = pipe.ask(
        prompt,
        provider=args.provider,
        model=args.model,
        mode=args.mode,
        session=args.session,
        allow_paid=args.allow_paid,
    )
    if args.json:
        _print_json(asdict(rep))
    else:
        if rep.text:
            print(rep.text)
        if rep.error:
            print(f"error: {rep.error}", file=sys.stderr)
        print(f"[nexora] {rep.summary()}", file=sys.stderr)
        if args.explain:
            for line in rep.route:
                print(f"  - {line}", file=sys.stderr)
    return 0 if rep.ok else 1


def cmd_runtime(args) -> int:
    from .pipeline import features, runtime_info

    cfg = Config.load(_root(args))
    from .m3 import features3

    _print_json(runtime_info() | {"m2_features": features(cfg), "m3_features": features3(cfg)})
    return 0


# --- evaluation (Phases 13 and 14) ---


def cmd_eval(args) -> int:
    import time as _time

    from .benchmark import adapter_kind
    from .evaluation import live_eval, load_tasks, offline_eval, summarize
    from .ledger import Ledger
    from .pipeline import Pipeline

    root = _root(args)
    cfg = Config.load(root)
    out_dir = cfg.state_dir / "eval"
    if args.action == "report":
        results = []
        for f in sorted(out_dir.glob("live-*.json")):
            results += json.loads(f.read_text(encoding="utf-8"))["results"]
        _print_json(summarize(results, lambda p: adapter_kind(p, cfg)))
        return 0
    if not args.tasks:
        sys.exit(f"error: `eval {args.action}` needs a tasks file")
    try:
        tasks = load_tasks(Path(args.tasks))
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f"error: {exc}")
    led = Ledger(cfg.db_path)
    if args.action == "offline":
        tp = Path(args.tasks).resolve()
        excl = [tp.relative_to(root).as_posix()] if tp.is_relative_to(root) else []
        _print_json(offline_eval(root, tasks, cfg.state_dir, led, exclude=excl))
        return 0
    adapters = build_adapters(cfg)
    try:
        res = live_eval(
            lambda ov: Pipeline(cfg, adapters, led, root, overrides=ov),
            tasks,
            args.arm,
            args.max_calls,
            provider=args.provider,
            model=args.model,
            mode=args.mode,
        )
    except ValueError as exc:
        sys.exit(f"error: {exc}")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"live-{args.arm}-{_time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"{res['calls']} calls; results in {path}")
    return 0


def register(sub) -> None:
    m = sub.add_parser("models", help="model registry: list, refresh, add, enable, disable, deprecate")
    m.add_argument(
        "action", nargs="?", default="list", choices=["list", "refresh", "add", "enable", "disable", "deprecate"]
    )
    m.add_argument("provider", nargs="?")
    m.add_argument("model", nargs="?")
    m.add_argument("--display", help="add: display name")
    m.add_argument("--reasoning", help="add: comma-separated reasoning levels")
    m.add_argument("--json", action="store_true")
    m.set_defaults(fn=cmd_models)
    r = sub.add_parser("route", help="explain which provider, model and effort a request would use (no call)")
    r.add_argument("prompt", help="the request text, or - for stdin")
    r.add_argument("--mode", default="auto", choices=["auto", "eco", "fast", "balanced", "deep", "manual"])
    r.add_argument("--role", default="coding")
    r.add_argument("--provider")
    r.add_argument("--model")
    r.add_argument("--allow-paid", action="store_true")
    r.add_argument("--repo-content", action="store_true", help="the request carries repository content")
    r.add_argument("--json", action="store_true")
    r.set_defaults(fn=cmd_route)
    b = sub.add_parser("benchmark", help="model profiles from the ledger, or a capped read-only benchmark run")
    b.add_argument("action", nargs="?", default="profiles", choices=["profiles", "run"])
    b.add_argument("scenarios", nargs="?", help="run: TOML file with [[scenario]] entries")
    b.add_argument("--provider", action="append", help="run: provider to benchmark (repeatable)")
    b.add_argument("--runs", type=int, default=2)
    b.add_argument("--max-calls", type=int, default=10, help="hard cap on provider calls for this run")
    b.add_argument("--named", action="store_true", help="also run providers whose unattended use is unverified")
    b.add_argument("--json", action="store_true")
    b.set_defaults(fn=cmd_benchmark)
    ix = sub.add_parser("index", help="local repository index: update, rebuild, status, search")
    ix.add_argument("action", choices=["update", "rebuild", "status", "search"])
    ix.add_argument("query", nargs="*")
    ix.add_argument("--limit", type=int, default=8)
    ix.add_argument("--max-lines", type=int, default=60)
    ix.add_argument("--json", action="store_true")
    ix.set_defaults(fn=cmd_index)
    cx = sub.add_parser("context", help="context lifecycle: status, auto on|off, compact, resume, simulate")
    cx.add_argument("action", choices=["status", "auto", "compact", "resume", "simulate"])
    cx.add_argument("value", nargs="?", help="auto: on|off; simulate: JSON file of turns")
    cx.add_argument("--key", default="default", help="session key")
    cx.add_argument("--ownership", default="nexora", choices=["nexora", "provider"])
    cx.add_argument("--objective")
    cx.add_argument("--requirement", action="append")
    cx.add_argument("--approval", action="append")
    cx.add_argument("--fact", action="append")
    cx.add_argument("--hypothesis", action="append")
    cx.add_argument("--pending", action="append")
    cx.add_argument("--next")
    cx.add_argument("--version", type=int)
    cx.add_argument("--accept-stale", action="store_true")
    cx.add_argument("--force", action="store_true")
    cx.set_defaults(fn=cmd_context)
    me = sub.add_parser("memory", help="project memory: add, recall, promote, invalidate, delete, purge, export")
    me.add_argument(
        "action",
        choices=["add", "recall", "promote", "invalidate", "delete", "purge", "export", "cache-stats", "cache-clear"],
    )
    me.add_argument("text", nargs="*")
    me.add_argument("--kind", default="observation", choices=["fact", "observation", "hypothesis", "decision"])
    me.add_argument("--category", default="project")
    me.add_argument("--source", default="model", help="test | tool | user | model")
    me.add_argument("--task")
    me.add_argument("--watch", action="append", help="file whose change invalidates this record")
    me.add_argument("--ttl-days", type=float)
    me.add_argument("--older-than-days", type=float)
    me.add_argument("--data-class", default="subscription")
    me.set_defaults(fn=cmd_memory)
    a = sub.add_parser("ask", help="one read-only request through the M2 pipeline (routing, context, memory, cache)")
    a.add_argument("prompt", nargs="+", help="the request, or - for stdin")
    a.add_argument("--provider")
    a.add_argument("--model")
    a.add_argument("--mode", default="auto", choices=["auto", "eco", "fast", "balanced", "deep", "manual"])
    a.add_argument("--session", default="default")
    a.add_argument("--allow-paid", action="store_true")
    a.add_argument("--explain", action="store_true", help="print the routing reasons")
    a.add_argument("--json", action="store_true")
    a.set_defaults(fn=cmd_ask)
    rt = sub.add_parser("runtime", help="which Nexora runtime is running (version, commit, M2 stages)")
    rt.set_defaults(fn=cmd_runtime)
    ev = sub.add_parser("eval", help="offline context measurement and live direct-provider comparisons")
    ev.add_argument("action", choices=["offline", "live", "report"])
    ev.add_argument("tasks", nargs="?", help="TOML file with [[task]] entries")
    ev.add_argument("--arm", default="G", choices=list("ABCDEFG"))
    ev.add_argument("--max-calls", type=int, default=10)
    ev.add_argument("--provider", help="live: pin one provider (required for arm A)")
    ev.add_argument("--model", help="live: pin a model for a controlled comparison")
    ev.add_argument("--mode", choices=["auto", "manual"], default="auto", help="live: manual holds reasoning fixed")
    ev.set_defaults(fn=cmd_eval)
