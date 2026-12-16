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
