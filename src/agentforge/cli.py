"""agentforge command line: enable, disable, run, resume, status, bench, handoff, doctor, workspace."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__
from .adapters import RunRequest, build_adapters
from .config import DEFAULT_TOML, STATE_DIR, Config
from .handoff import install_block, remove_block
from .ledger import Ledger
from .multirepo import MultiSpec, WorkspaceRunner
from .runner import Runner
from .spec import SpecError, TaskSpec
from .workspace import GitError, git


def _root(args) -> Path:
    start = Path(args.project or os.getcwd()).resolve()
    try:
        return Path(git(start, "rev-parse", "--show-toplevel"))
    except GitError:
        sys.exit(f"error: {start} is not inside a git repository")


def _enabled(root: Path) -> bool:
    return (root / STATE_DIR / "config.toml").exists()


def _guard(root: Path) -> None:
    if os.environ.get("AGENTFORGE_DISABLED") == "1":
        sys.exit("AgentForge is switched off for this session (AGENTFORGE_DISABLED=1).")
    if not _enabled(root):
        sys.exit("AgentForge is not enabled in this project. Run `agentforge enable` first.")


def _open(root: Path):
    cfg = Config.load(root)
    return cfg, Ledger(cfg.db_path)


def cmd_enable(args) -> int:
    root = _root(args)
    state_dir = root / STATE_DIR
    state_dir.mkdir(exist_ok=True)
    cfg_path = state_dir / "config.toml"
    if not cfg_path.exists():
        cfg_path.write_text(DEFAULT_TOML + "\n[m2]\nenabled = true\n\n[m3]\nenabled = true\n", encoding="utf-8")
    exclude = Path(git(root, "rev-parse", "--git-path", "info/exclude"))
    exclude = exclude if exclude.is_absolute() else root / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    lines = exclude.read_text().splitlines() if exclude.exists() else []
    if f"/{STATE_DIR}/" not in lines:
        with exclude.open("a") as fh:
            fh.write(("" if not lines or exclude.read_text().endswith("\n") else "\n") + f"/{STATE_DIR}/\n")
    state_path = state_dir / "enable-state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if args.instructions and not state.get("instructions"):
        state["instructions"] = install_block(root)
    state_path.write_text(json.dumps(state, indent=2))
    Ledger(Config.load(root).db_path).close()
    print(f"AgentForge enabled in {root}. Settings: {cfg_path.relative_to(root)}")
    if args.instructions:
        print("Added the managed AgentForge block to AGENTS.md, CLAUDE.md and GEMINI.md.")
    return 0


def cmd_disable(args) -> int:
    root = _root(args)
    state_path = root / STATE_DIR / "enable-state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text())
        if state.get("instructions"):
            remove_block(root, state["instructions"])
        state_path.unlink()
    cfg = root / STATE_DIR / "config.toml"
    if cfg.exists():
        cfg.rename(cfg.with_suffix(".toml.disabled"))
    print(
        "AgentForge disabled. Tracked files are back to their state before `enable`; "
        f"history stays in {STATE_DIR}/ (git-ignored) until you delete it."
    )
    return 0


def cmd_run(args) -> int:
    root = _root(args)
    _guard(root)
    try:
        spec = TaskSpec.load(args.task)
    except (SpecError, OSError, ValueError) as exc:
        sys.exit(f"invalid task file: {exc}")
    if args.tag:
        spec.tags = sorted(set(spec.tags) | set(args.tag))
    cfg, led = _open(root)
    out = Runner(cfg, led, build_adapters(cfg)).run(spec)
    _capture(cfg, led, out.task_id)
    _print_outcome(led, out)
    return 0 if out.status in ("awaiting_approval", "completed") else 2


def _capture(cfg, led, task_id) -> None:
    from .m4 import capture_experience

    capture_experience(cfg, led, task_id)


def cmd_resume(args) -> int:
    root = _root(args)
    _guard(root)
    cfg, led = _open(root)
    out = Runner(cfg, led, build_adapters(cfg)).resume(args.task_id)
    _capture(cfg, led, out.task_id)
    _print_outcome(led, out)
    return 0 if out.status in ("awaiting_approval", "completed") else 2


def cmd_cancel(args) -> int:
    from . import cancel
    from .runner import DONE_STATES

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,200}", args.task_id) or ".." in args.task_id:
        sys.exit(f"error: invalid task id {args.task_id!r}")
    root = _root(args)
    _guard(root)
    cfg, led = _open(root)
    try:
        print(cancel.request(cfg, led, args.task_id, DONE_STATES))
    except KeyError:
        sys.exit(f"error: no task {args.task_id}")
    except ValueError as exc:
        sys.exit(f"error: {exc}")
    return 0


def cmd_mcp_client(args) -> int:
    from . import mcp_client as M

    cfg, _led = _open(_root(args))
    try:
        if args.action == "servers":
            data = {
                n: {k: s[k] for k in ("enabled", "env", "allow_tools", "timeout_s")}
                | {"transport": "http" if "url" in s else "stdio", "oauth": bool(s.get("oauth"))}
                for n, s in M.servers(cfg).items()
            }
            text = "\n".join(f"  {n:<16} {'enabled' if d['enabled'] else 'disabled'}" for n, d in data.items())
        elif args.action in ("register", "enable", "disable", "rollback"):
            if not args.yes or not args.server:
                raise M.MCPError("name the server and pass --yes to approve the registration change")
            entry = json.loads(args.args) if args.args else None
            M.configure(cfg, args.action, args.server, entry, interactive=args.oauth)
            data = {"ok": True, "server": args.server, "action": args.action}
            text = f"{args.server}: {args.action} succeeded"
        elif args.action == "health":
            data = M.health(cfg, args.server, interactive=args.oauth)
            text = f"{args.server}: MCP {data['protocol']}, {data['tools']} tools"
        elif args.action == "tools":
            if not args.server:
                sys.exit("error: name the server")
            data = M.list_tools(cfg, args.server, interactive=args.oauth)
            text = "\n".join(
                f"  {t['name']:<28} {'read-only' if t['read_only'] else 'may change'}"
                f"{'' if t['allowed'] else ' (not allowed)'}  {t['description'][:60]}"
                for t in data
            )
        else:
            if not (args.server and args.tool):
                sys.exit("error: name the server and the tool")
            arguments = json.loads(args.args) if args.args else {}
            if not isinstance(arguments, dict):
                sys.exit("error: --args must be a JSON object")
            data = M.call_tool(cfg, args.server, args.tool, arguments, approve=args.yes, interactive=args.oauth)
            text = f"[{data['data_notice']}]\n{data['text']}"
    except (M.MCPError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    _emit(data, args.json, text)
    return 0 if not isinstance(data, dict) or data.get("ok", True) else 2


def cmd_permissions(args) -> int:
    from . import capabilities
    from . import permissions as P

    cfg, _led = _open(_root(args))
    try:
        rules = P.policy(cfg)
    except P.PermissionError_ as exc:
        sys.exit(f"error: {exc}")
    adapters = build_adapters(cfg)
    rows = []
    for name, ad in adapters.items():
        if not cfg.providers[name].enabled:
            continue
        caps = capabilities.provider_capabilities(ad)
        lack_edit = capabilities.missing(ad, P.requires(rules, read_only=False), cfg)
        lack_read = capabilities.missing(ad, P.requires(rules, read_only=True), cfg)
        rows.append(
            {
                "name": name,
                "support": {i: caps.get(i, {}).get("status", "unsupported") for i in P.IDS},
                "edit_runs": not lack_edit,
                "read_only_runs": not lack_read,
                "lacks": lack_edit,
            }
        )
    if args.json:
        print(json.dumps({"rules": rules, "providers": rows}, indent=2))
        return 0
    print("Rules ([permissions] in .agentforge/config.toml): " + P.describe(rules))
    for r in rows:
        ok = "all runs" if r["edit_runs"] else ("read-only runs only" if r["read_only_runs"] else "not usable")
        sup = ", ".join(f"{k}={v}" for k, v in r["support"].items())
        print(f"  {r['name']:<11} {ok:<20} {sup}")
    return 0


def _fmt(v) -> str:
    return "unknown" if v is None else (f"{v:,}" if isinstance(v, int) else f"{v:.4f}")


def _print_outcome(led, out) -> None:
    u = led.task_usage(out.task_id)
    print(f"{out.task_id}: {out.status}. {out.detail}")
    print(
        f"  tokens in {_fmt(u.input_tokens)}, out {_fmt(u.output_tokens)}, cache read "
        f"{_fmt(u.cache_read_tokens)}, cache write {_fmt(u.cache_write_tokens)}, "
        f"API-equivalent cost {_fmt(u.cost_usd)} USD"
    )
    missing = led.unmeasured_runs(out.task_id)
    if missing:
        print(f"  warning: {missing} run(s) reported no usage; they are recorded as unknown, not zero")


def cmd_apply(args) -> int:
    from .apply import ApplyError, apply_mode, apply_task

    root = _root(args)
    _guard(root)
    if not args.yes:
        print(
            "applying writes the task's changes into your folder (uncommitted; --commit makes a merge commit): "
            "re-run with --yes",
            file=sys.stderr,
        )
        return 2
    cfg, led = _open(root)
    try:
        mode = args.apply_mode or apply_mode(cfg)
        done = apply_task(root, led, args.task_id, "owner", files=args.files, mode=mode, state_dir=root / STATE_DIR)
    except ApplyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(done.summary())
    from . import hooks

    try:
        ok, report = hooks.run(cfg, led, "post_apply", args.task_id, root)
    except hooks.HookError as exc:
        ok, report = False, str(exc)
    if report:
        print(("post_apply hook: " if ok else "post_apply hook FAILED (the apply stays):\n") + report)
    return 0


def cmd_unapply(args) -> int:
    from .apply import ApplyError, unapply_task

    root = _root(args)
    _guard(root)
    if not args.yes:
        print("undoing an apply changes your checked-out branch: re-run with --yes", file=sys.stderr)
        return 2
    _cfg, led = _open(root)
    try:
        print(unapply_task(root, led, args.task_id, "owner").summary())
    except ApplyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_changes(args) -> int:
    from .apply import ApplyError, changes

    root = _root(args)
    _cfg, led = _open(root)
    try:
        rows = changes(root, led, args.task_id)
    except (ApplyError, GitError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    for r in rows:
        counts = "binary" if r["added"] is None else f"+{r['added']} -{r['deleted']}"
        print(f"  {counts:<14} {r['path']}")
    print(f"{len(rows)} file(s). Accept some: agentforge apply {args.task_id} --yes --files <path> ...")
    return 0


def cmd_checkpoints(args) -> int:
    root = _root(args)
    _cfg, led = _open(root)
    if led.task(args.task_id) is None:
        sys.exit(f"error: no task {args.task_id}")
    rows = [
        {
            "attempt": s["attempt"],
            "step": s["name"],
            "status": s["status"],
            "provider": s["provider"],
            "commit": s["commit_sha"],
        }
        for s in led.steps(args.task_id)
        if s["commit_sha"]
    ]
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print(f"{args.task_id}: no checkpoints yet")
    for r in rows:
        print(
            f"  attempt {r['attempt']:<3} {r['step']:<8} {r['status']:<10} {r['provider'] or '':<10} {r['commit'][:10]}"
        )
    return 0


def cmd_status(args) -> int:
    root = _root(args)
    cfg, led = _open(root)
    return _print_status(led, args.task_id, args.json)


def _print_status(led, task_id, as_json: bool = False) -> int:
    rows = [led.task(task_id)] if task_id else led.tasks()
    if task_id:
        rows += [r for r in led.tasks() if r["id"].startswith(f"{task_id}--")]
    if as_json:
        items = []
        for r in filter(None, rows):
            u = led.task_usage(r["id"])
            item = {
                "id": r["id"],
                "status": r["status"],
                "branch": r["branch"],
                "worktree": r["worktree"],
                "tags": json.loads(r["tags"] or "[]"),
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "updated": r["updated"],
            }
            if task_id:
                item["steps"] = [
                    {k: s[k] for k in ("name", "attempt", "status", "provider", "detail")} for s in led.steps(r["id"])
                ]
            items.append(item)
        print(json.dumps(items, indent=1))
        return 0
    for r in filter(None, rows):
        u = led.task_usage(r["id"])
        tokens = f"in {_fmt(u.input_tokens):>10} out {_fmt(u.output_tokens):>9}"
        print(f"{r['id']:<32} {r['status']:<18} {tokens}  {r['branch'] or ''}")
        if task_id:
            for s in led.steps(r["id"]):
                head = f"  {s['name']:<8} #{s['attempt']} {s['status']:<11} {s['provider'] or '':<10}"
                print(f"{head} {(s['detail'] or '')[:90]}")
    return 0


def cmd_bench(args) -> int:
    root = _root(args)
    cfg, led = _open(root)
    arms: dict[str, dict] = {}
    for r in led.tasks():
        tags = json.loads(r["tags"] or "[]")
        arm = next((t.split(":", 1)[1] for t in tags if t.startswith("arm:")), "untagged")
        a = arms.setdefault(arm, {"tasks": 0, "verified": 0, "in": 0, "out": 0, "cost": 0.0, "unknown": 0})
        u = led.task_usage(r["id"])
        a["tasks"] += 1
        a["verified"] += r["status"] in ("awaiting_approval", "completed")
        a["in"] += u.input_tokens or 0
        a["out"] += u.output_tokens or 0
        a["cost"] += u.cost_usd or 0.0
        a["unknown"] += led.unmeasured_runs(r["id"])
    print(f"{'arm':<14}{'tasks':>6}{'verified':>9}{'tokens/verified':>17}{'cost/verified':>15}{'unmeasured':>11}")
    for arm, a in sorted(arms.items()):
        v = a["verified"]
        tpv = f"{(a['in'] + a['out']) / v:,.0f}" if v else "n/a"
        cpv = f"{a['cost'] / v:.4f}" if v and a["cost"] else "unknown"
        print(f"{arm:<14}{a['tasks']:>6}{v:>9}{tpv:>17}{cpv:>15}{a['unknown']:>11}")
    return 0


def cmd_handoff(args) -> int:
    root = _root(args)
    cfg, led = _open(root)
    for r in led.search_handoffs(" ".join(args.query), limit=args.limit):
        print(f"--- {r['task_id']} @ {r['commit_sha'] or '-'}\n{r['body']}\n")
    return 0


def cmd_doctor(args) -> int:
    root = _ws_root(args)
    cfg = Config.load(root)
    print(f"agentforge {__version__}; project {'enabled' if _enabled(root) else 'NOT enabled'}: {root}")
    adapters = build_adapters(cfg)
    for name, ad in adapters.items():
        pc = cfg.providers[name]
        state = "available" if ad.available() else "missing"
        if name == "agy" and ad.available():
            try:
                agy = shutil.which("agy") or "agy"
                rc = subprocess.run([agy, "login", "--status"], capture_output=True, timeout=20).returncode
                state += ", signed in" if rc == 0 else ", NOT signed in (run `agy login`)"
            except (OSError, subprocess.TimeoutExpired):
                state += ", sign-in status unknown"
        print(f"  {name:<11} {'on ' if pc.enabled else 'off'} role={pc.role:<9} {state}")
        if args.live and pc.enabled and ad.available():
            with tempfile.TemporaryDirectory() as tmp:
                res = ad.run(RunRequest("Reply with OK", Path(tmp), read_only=True, max_turns=1, timeout_s=180))
            u = res.usage
            print(
                f"      live test: {'pass' if res.ok and u.measured else 'FAIL'}; tokens in "
                f"{_fmt(u.input_tokens)} out {_fmt(u.output_tokens)}" + ("" if res.ok else f"; {res.error}")
            )
    if not shutil.which("git"):
        print("  git: missing")
    return 0


# ---------------------------------------------------------------- multi-repo workspace
def _ws_root(args) -> Path:
    return Path(args.project or os.getcwd()).resolve()


def _ws_open(args):
    root = _ws_root(args)
    _guard(root)
    cfg, led = _open(root)
    if not cfg.repos:
        sys.exit(f"{root} is not a multi-repo workspace. Run `agentforge workspace init <repo> <repo> ...` first.")
    return cfg, led


def _repo_name(path: Path) -> str:
    name = re.sub(r"[^a-z0-9-]+", "-", path.name.lower()).strip("-")[:40].strip("-")
    return name or "repo"


def _add_repos(root: Path, paths: list[str], names: list[str] | None) -> list[tuple[str, Path]]:
    cfg_path = root / STATE_DIR / "config.toml"
    existing = Config.load(root).repos
    added = []
    for i, raw in enumerate(paths):
        path = (root / raw).resolve() if not Path(raw).is_absolute() else Path(raw).resolve()
        try:
            top = Path(git(path, "rev-parse", "--show-toplevel")).resolve()
        except (GitError, OSError):
            sys.exit(f"error: {path} is not a git repository")
        name = names[i] if names and i < len(names) else _repo_name(top)
        if not re.match(r"^[a-z0-9][a-z0-9-]{0,39}$", name):
            sys.exit(f"error: repo name '{name}' must be 1-40 chars of lowercase letters, digits and hyphens")
        if any(Path(p).resolve() == top for p in existing.values()) or top in dict(added).values():
            print(f"skipped {top}: already in this workspace")
            continue
        if name in existing or name in dict(added):
            sys.exit(f"error: a different repository named '{name}' is already in this workspace; use --name")
        added.append((name, top))
    if not added:
        return added
    with cfg_path.open("a") as fh:
        for name, top in added:
            fh.write(f"\n[repos.{name}]\npath = '{top.as_posix()}'\n")
    return added


def cmd_ws_init(args) -> int:
    root = _ws_root(args)
    state_dir = root / STATE_DIR
    state_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = state_dir / "config.toml"
    if not cfg_path.exists():
        cfg_path.write_text(DEFAULT_TOML)
    try:  # if the workspace folder is itself a git repository, keep the state out of it
        top = Path(git(root, "rev-parse", "--show-toplevel")).resolve()
        if top == root:
            exclude = Path(git(root, "rev-parse", "--git-path", "info/exclude"))
            exclude = exclude if exclude.is_absolute() else root / exclude
            exclude.parent.mkdir(parents=True, exist_ok=True)
            text = exclude.read_text() if exclude.exists() else ""
            if f"/{STATE_DIR}/" not in text.splitlines():
                exclude.write_text(text + ("" if not text or text.endswith("\n") else "\n") + f"/{STATE_DIR}/\n")
    except GitError:
        pass
    added = _add_repos(root, args.repos, args.name)
    Ledger(Config.load(root).db_path).close()
    print(f"Multi-repo workspace ready in {root}")
    for name, top in added:
        print(f"  {name:<21} {top}")
    print("Nothing inside the repositories was changed. Worktrees will be created under .agentforge/worktrees/.")
    return 0


def cmd_ws_add(args) -> int:
    root = _ws_root(args)
    _guard(root)
    for name, top in _add_repos(root, args.repos, args.name):
        print(f"added {name}: {top}")
    return 0


def cmd_ws_list(args) -> int:
    cfg, _ = _ws_open(args)
    for name, path in cfg.repos.items():
        print(f"{name:<21} {path}  ({'ok' if (path / '.git').exists() else 'MISSING'})")
    return 0


def cmd_ws_run(args) -> int:
    cfg, led = _ws_open(args)
    try:
        spec = MultiSpec.load(args.task)
    except (SpecError, OSError, ValueError) as exc:
        sys.exit(f"invalid task file: {exc}")
    if args.tag:
        spec.tags = sorted(set(spec.tags) | set(args.tag))
    try:
        out = WorkspaceRunner(cfg, led, build_adapters(cfg)).run(spec)
    except SpecError as exc:
        sys.exit(f"error: {exc}")
    _print_ws_outcome(led, spec.id, out)
    return 0 if out.status in ("awaiting_approval", "completed") else 2


def cmd_ws_resume(args) -> int:
    cfg, led = _ws_open(args)
    out = WorkspaceRunner(cfg, led, build_adapters(cfg)).resume(args.task_id)
    _print_ws_outcome(led, args.task_id, out)
    return 0 if out.status in ("awaiting_approval", "completed") else 2


def cmd_ws_status(args) -> int:
    cfg, led = _ws_open(args)
    return _print_status(led, args.task_id, args.json)


def cmd_ws_ask(args) -> int:
    from .planner import PlanError, make_plan

    cfg, led = _ws_open(args)
    request = " ".join(args.request)
    try:
        spec, path = make_plan(cfg, led, build_adapters(cfg), request)
    except PlanError as exc:
        sys.exit(f"planning failed: {exc}")
    print(f"Plan written to {path}\n")
    print(path.read_text(encoding="utf-8"))
    if not args.yes:
        print(f"Nothing has run yet. Check the plan, edit it if needed, then run:\n  agentforge workspace run {path}")
        return 0
    out = WorkspaceRunner(cfg, led, build_adapters(cfg)).run(spec)
    _print_ws_outcome(led, spec.id, out)
    return 0 if out.status in ("awaiting_approval", "completed") else 2


# ---------------------------------------------------------------- panel back end: chat, providers, usage
def _console_open(args):
    root = _ws_root(args)
    _guard(root)
    return _open(root)


def _emit(data, as_json: bool, text: str) -> None:
    print(json.dumps(data, indent=1) if as_json else text)


def _interrupt(*_):
    raise KeyboardInterrupt


def cmd_artifact(args) -> int:
    """Fast path for one new text-based file: `write` (user content, no provider call) or `generate` (one
    tool-less provider call). The file lands on its own task branch; `agentforge apply <id> --yes` merges it."""
    from . import artifact as A
    from .workspace import GitError

    if args.action == "formats":
        levels = {ext: A.validation_level(fmt) for ext, fmt in A.FORMATS.items()}
        _emit(
            {"formats": A.FORMATS, "validation": levels},
            args.json,
            ", ".join(f"{e} ({levels[e]})" if levels[e] != "full" else e for e in sorted(A.FORMATS)),
        )
        return 0
    if args.action == "list":
        cfg, led = _console_open(args)
        rows = A.registry(led)
        lines = [
            f"  {r['path']:<40} v{r['version']:<3} {r['format']:<8} {r['status'] or '?':<18} {r['task_id']}"
            for r in rows
        ]
        _emit(rows, args.json, "\n".join(lines) or "no artifacts yet")
        return 0
    if not args.path:
        sys.exit("give the new file's path")
    cfg, led = _console_open(args)
    try:
        if args.action == "write":
            src = args.source
            content = sys.stdin.read() if src in (None, "-") else Path(src).read_text(encoding="utf-8")
            res = A.write(cfg, led, args.path, content, args.objective or "", replace=args.replace)
        elif args.action == "build":
            fmt = A.format_for(args.path)
            if fmt not in A.OFFICE:
                sys.exit("error: build makes docx, xlsx, pptx or pdf files from a JSON spec")
            src = args.source
            spec = sys.stdin.read() if src in (None, "-") else Path(src).read_text(encoding="utf-8")
            data, cells = A.build_office(fmt, spec)
            res = A.write(cfg, led, args.path, data, args.objective or "", replace=args.replace, neutralized=cells)
        elif args.action == "zip":
            data, members = A.build_zip(Path(cfg.root), args.text)
            objective = args.objective or f"Zip of {len(members)} file(s): " + ", ".join(members[:10])
            res = A.write(cfg, led, args.path, data, objective, replace=args.replace)
        else:
            text = " ".join(args.text) if args.text and args.text != ["-"] else sys.stdin.read()
            res = A.generate(cfg, led, build_adapters(cfg), args.path, text, args.provider, replace=args.replace)
        out = res.as_dict()
    except (A.ArtifactError, GitError, OSError, UnicodeDecodeError) as exc:
        out = {"ok": False, "error": str(exc)}
    if out["ok"]:
        what = f"version {out['version']} of" if out.get("version", 1) > 1 else "created"
        msg = (
            f"{what} {out['path']} ({out['format']}, {out['bytes']} bytes, validation {out.get('validation')}) "
            f"on branch {out['branch']}; apply it with: agentforge apply {out['task_id']} --yes"
        )
        if out.get("csv_cells_neutralized"):
            msg += f"\n  note: {out['csv_cells_neutralized']} cell(s) that would run as formulas were prefixed with '"
    else:
        msg = f"error: {out['error']}"
    _emit(out, args.json, msg)
    return 0 if out["ok"] else 2


def _chat_features(args) -> dict:
    schema = None
    if args.json_schema:
        path = Path(args.json_schema)
        if not path.is_absolute() and not path.is_file():
            path = _root(args) / path
        schema = path.read_text(encoding="utf-8") if path.is_file() else args.json_schema
    return {
        "images": args.image or (),
        "json_schema": schema,
        "fork_session": args.fork,
        "max_budget_usd": args.max_budget_usd,
        "web_search": args.search,
    }


def cmd_chat(args) -> int:
    from .console import ConsoleError, chat

    cfg, led = _console_open(args)
    prompt = " ".join(args.prompt) if args.prompt and args.prompt != ["-"] else sys.stdin.read()

    def emit(ev: dict) -> None:  # one JSON object per line, flushed so the panel can show it at once
        sys.stdout.write(json.dumps(ev) + "\n")
        sys.stdout.flush()

    previous = None
    if args.stream and os.name != "nt":
        # The panel's Stop sends SIGTERM; turn it into KeyboardInterrupt so the provider CLI is stopped too.
        previous = signal.signal(signal.SIGTERM, _interrupt)
    try:
        res = chat(
            cfg,
            led,
            build_adapters(cfg),
            prompt,
            args.provider,
            args.session,
            args.resume,
            on_event=emit if args.stream else None,
            model=args.model,
            effort=args.effort,
            features=_chat_features(args),
        )
    except ConsoleError as exc:
        res = {"ok": False, "error": str(exc), "error_kind": "config", "text": "", "usage": {}}
    except KeyboardInterrupt:
        return 130
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)
    if args.stream:
        emit({"type": "done", **res})
        return 0 if res["ok"] else 2
    u = res.get("usage") or {}
    _emit(
        res,
        args.json,
        (res["text"] if res["ok"] else f"error: {res['error']}")
        + f"\n[{res.get('provider', '-')}] tokens in {_fmt(u.get('input_tokens'))} out {_fmt(u.get('output_tokens'))}",
    )
    return 0 if res["ok"] else 2


def _capability_text(c: dict) -> str:
    head = f"{c['name']} ({c['type']})" + (f" {c['version']}" if c.get("version") else "")
    lines = [head]
    for field, cap in c["capabilities"].items():
        lines.append(f"  {field:<16} {cap['status']:<12} {cap.get('note', '')}".rstrip())
    if c.get("models"):
        lines.append("  models: " + ", ".join(m["id"] for m in c["models"]))
    lines += [f"  warning: {w}" for w in c.get("warnings", [])]
    return "\n".join(lines)


def cmd_providers(args) -> int:
    from .console import (
        ConsoleError,
        add_provider,
        hint,
        provider_rows,
        set_chat_speed,
        set_enabled,
        set_endpoint,
    )

    root = _ws_root(args)
    action = args.action or "list"
    if action not in ("list", "capabilities", "registry") and not args.name:
        sys.exit(f"error: `providers {action}` needs a provider name")
    if action == "add" and not (args.base_url and args.key_env):
        sys.exit("error: `providers add` needs --base-url and --key-env")
    try:
        if action == "add":
            add_provider(root, args.name, args.base_url, args.model, args.key_env, args.role)
            print(f"added provider {args.name}; put its key in the environment variable {args.key_env}")
            return 0
        if action == "set":
            if not (args.base_url or args.model_given):
                sys.exit("error: `providers set` needs --base-url and/or --model")
            set_endpoint(root, args.name, args.base_url, args.model if args.model_given else None)
            print(f"updated {args.name}")
            return 0
        if action == "speed":
            if not (args.model_given or args.turns or args.effort or args.fast_start or args.tools is not None):
                sys.exit("error: `providers speed` needs --model, --turns, --effort, --fast-start and/or --tools")
            set_chat_speed(
                root,
                args.name,
                model=args.model if args.model_given else None,
                max_turns=args.turns,
                effort=args.effort,
                fast_start=None if args.fast_start is None else args.fast_start == "on",
                tools=args.tools,
            )
            print(f"updated chat speed for {args.name}")
            return 0
        if action in ("enable", "disable"):
            set_enabled(root, args.name, action == "enable")
            print(f"{args.name} {action}d")
            return 0
    except ConsoleError as exc:
        sys.exit(f"error: {exc}")
    cfg = Config.load(root)
    adapters = build_adapters(cfg)
    if action == "registry":
        from . import capabilities as CAPS

        rows = CAPS.registry(cfg, adapters)
        if args.name:
            rows = [r for r in rows if r["name"] == args.name]
        _emit(rows, args.json, CAPS.text(rows))
        return 0
    if action == "capabilities":
        if args.name and args.name not in adapters:
            sys.exit(f"error: unknown provider '{args.name}'")
        names = [args.name] if args.name else list(adapters)
        contracts = [adapters[n].contract(probe=True, discover=args.discover).to_dict() for n in names]
        _emit(contracts, args.json, "\n\n".join(_capability_text(c) for c in contracts))
        return 0
    if action == "test":
        if args.name not in adapters:
            sys.exit(f"error: unknown provider '{args.name}'")
        with tempfile.TemporaryDirectory() as tmp:
            res = adapters[args.name].run(
                RunRequest("Reply with OK", Path(tmp), read_only=True, max_turns=1, timeout_s=180)
            )
        data = {
            "name": args.name,
            "ok": res.ok,
            "measured": res.usage.measured,
            "input_tokens": res.usage.input_tokens,
            "output_tokens": res.usage.output_tokens,
            "error": hint(args.name, res.error),
            "error_kind": res.error_kind,
        }
        _emit(data, args.json, f"{args.name}: {'pass' if res.ok else 'FAIL'} {res.error or ''}".strip())
        return 0 if res.ok else 2
    rows = provider_rows(cfg, adapters)
    lines = [
        f"{r['name']:<12} {'on ' if r['enabled'] else 'off'} {r['type']:<10} role={r['role']:<9} "
        + (
            "key set"
            if r["key_set"]
            else "key missing"
            if r["kind"] == "http"
            else "installed"
            if r["installed"]
            else "not installed"
        )
        for r in rows
    ]
    _emit(rows, args.json, "\n".join(lines))
    return 0


def cmd_usage(args) -> int:
    from .console import usage_summary

    cfg, led = _console_open(args)
    data = usage_summary(led)
    lines = [f"{'provider':<12}{'runs':>6}{'in':>14}{'out':>12}{'cache read':>14}{'cache write':>14}{'unmeasured':>12}"]
    for p in data["providers"]:
        lines.append(
            f"{p['provider'] or '-':<12}{p['runs']:>6}{_fmt(p['input_tokens']):>14}{_fmt(p['output_tokens']):>12}"
            f"{_fmt(p['cache_read_tokens']):>14}{_fmt(p['cache_write_tokens']):>14}{p['unmeasured_runs']:>12}"
        )
    _emit(data, args.json, "\n".join(lines))
    return 0


# ---------------------------------------------------------------- MCP server
def cmd_mcp_serve(args) -> int:
    from .mcp_server import Server

    for stream in (sys.stdin, sys.stdout):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8")
    return Server(_ws_root(args)).serve()


def cmd_mcp_config(args) -> int:
    from .mcp_server import client_config

    root = _ws_root(args)
    entry = client_config(root)
    claude = {"mcpServers": {"agentforge": entry}}
    print("Claude Code (.mcp.json in the project folder, or `claude mcp add`):")
    print(json.dumps(claude, indent=2))
    print("\nCodex (~/.codex/config.toml; shared by the Codex CLI and IDE extension):")
    print("[mcp_servers.agentforge]")
    print(f"command = {json.dumps(entry['command'])}")
    print("args = [" + ", ".join(json.dumps(a) for a in entry["args"]) + "]")
    print("tool_timeout_sec = 900  # planning makes one model call")
    if args.write:
        path = root / ".mcp.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        data.setdefault("mcpServers", {})["agentforge"] = entry
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"\nWrote {path}. Claude Code asks you to approve project MCP servers the first time.")
    return 0


def _print_ws_outcome(led, task_id, out) -> None:
    print(f"{out.task_id}: {out.status}. {out.detail}")
    total, unknown = None, 0
    for r in led.tasks():
        if r["id"] == task_id or r["id"].startswith(f"{task_id}--"):
            u = led.task_usage(r["id"])
            total = u if total is None else total + u
            unknown += led.unmeasured_runs(r["id"])
            print(f"  {r['id']:<40} {r['status']:<18} {r['branch'] or ''}")
    if total is not None:
        print(f"  tokens in {_fmt(total.input_tokens)}, out {_fmt(total.output_tokens)} (all repositories)")
    if unknown:
        print(f"  warning: {unknown} run(s) reported no usage; they are recorded as unknown, not zero")


_SLASH = {
    "/mcp": ("mcp-client", "servers"),
    "/plugins": ("plugins", "list"),
    "/skills": ("skills", "list"),
    "/agents": ("agents", "list"),
    "/models": ("models", "list"),
    "/context": ("context", "status"),
    "/memory": ("memory", "recall"),
    "/knowledge": ("knowledge", "report"),
    "/usage": ("usage",),
    "/compact": ("context", "compact"),
    "/resume": ("context", "resume"),
    "/diagnostics": ("runtime",),
}


def _slash_args(words):
    command, *rest = words or [""]
    target = _SLASH.get(command)
    if target is None:
        raise ValueError("unknown local slash command; available commands: " + ", ".join(_SLASH))
    if command in ("/compact", "/resume"):
        return [*target, *rest]
    return [target[0], *rest] if rest else list(target)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="agentforge", description="AgentForge Kernel")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-C", "--project", help="project directory (default: current)")
    sub = p.add_subparsers(dest="cmd", required=True)
    slash = sub.add_parser("slash", help="run a local slash command; pass - to read one command from stdin")
    slash.add_argument("line", help="quoted slash command or -")
    e = sub.add_parser("enable", help="switch the Kernel on for this project")
    e.add_argument(
        "--instructions", action="store_true", help="also add a managed block to AGENTS.md/CLAUDE.md/GEMINI.md"
    )
    e.set_defaults(fn=cmd_enable)
    sub.add_parser("disable", help="switch the Kernel off and restore tracked files").set_defaults(fn=cmd_disable)
    r = sub.add_parser("run", help="run a task file (TOML)")
    r.add_argument("task")
    r.add_argument("--tag", action="append", help="tag such as arm:kernel for benchmarks")
    r.set_defaults(fn=cmd_run)
    rs = sub.add_parser("resume", help="resume a paused or interrupted task")
    rs.add_argument("task_id")
    rs.set_defaults(fn=cmd_resume)
    cn = sub.add_parser("cancel", help="stop a task (background run ends now; a foreground run at its next step)")
    cn.add_argument("task_id")
    cn.set_defaults(fn=cmd_cancel)
    mcl = sub.add_parser("mcp-client", help="use tools of MCP servers configured in [mcp_servers]")
    mcl.add_argument(
        "action", choices=["servers", "tools", "call", "health", "register", "enable", "disable", "rollback"]
    )
    mcl.add_argument("server", nargs="?")
    mcl.add_argument("tool", nargs="?")
    mcl.add_argument("--args", help="tool arguments or registration settings as a JSON object")
    mcl.add_argument("--yes", action="store_true", help="approve a registration change or a potentially mutating call")
    mcl.add_argument("--oauth", action="store_true", help="open browser consent for a configured public OAuth client")
    mcl.add_argument("--json", action="store_true")
    mcl.set_defaults(fn=cmd_mcp_client)
    pm = sub.add_parser("permissions", help="show the [permissions] rules and which providers can honour them")
    pm.add_argument("--json", action="store_true")
    pm.set_defaults(fn=cmd_permissions)
    s = sub.add_parser("status", help="list tasks, or show one task's steps")
    s.add_argument("task_id", nargs="?")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    ap = sub.add_parser(
        "apply",
        help="owner: bring a verified task's changes into your folder as uncommitted changes (no commit, no push)",
    )
    ap.add_argument("task_id")
    ap.add_argument("--yes", action="store_true", help="confirm")
    ap.add_argument("--files", nargs="+", help="accept only these files (all or nothing)")
    apply_modes = ap.add_mutually_exclusive_group()
    apply_modes.add_argument(
        "--commit",
        dest="apply_mode",
        action="store_const",
        const="commit",
        help='merge commit instead (old behaviour; or [apply] mode="commit")',
    )
    apply_modes.add_argument(
        "--uncommitted",
        dest="apply_mode",
        action="store_const",
        const="uncommitted",
        help="write uncommitted changes even if the project configures commit mode",
    )
    ap.set_defaults(fn=cmd_apply)
    ua = sub.add_parser(
        "unapply",
        help="owner: undo the last apply of a task (uncommitted: reverse patch; commit: reset if newest, else revert)",
    )
    ua.add_argument("task_id")
    ua.add_argument("--yes", action="store_true", help="confirm")
    ua.set_defaults(fn=cmd_unapply)
    ch = sub.add_parser("changes", help="files a task changed, with line counts (for per-file accept)")
    ch.add_argument("task_id")
    ch.add_argument("--json", action="store_true")
    ch.set_defaults(fn=cmd_changes)
    cp = sub.add_parser("checkpoints", help="the commits a task made, one per attempt")
    cp.add_argument("task_id")
    cp.add_argument("--json", action="store_true")
    cp.set_defaults(fn=cmd_checkpoints)
    sub.add_parser("bench", help="cost per verified task by arm tag").set_defaults(fn=cmd_bench)
    h = sub.add_parser("handoff", help="search handoffs")
    h.add_argument("action", choices=["search"])
    h.add_argument("query", nargs="+")
    h.add_argument("--limit", type=int, default=5)
    h.set_defaults(fn=cmd_handoff)
    d = sub.add_parser("doctor", help="check provider CLIs and sign-in")
    d.add_argument("--live", action="store_true", help="send one tiny prompt per provider (uses quota)")
    d.set_defaults(fn=cmd_doctor)
    w = sub.add_parser("workspace", help="multi-repo workspace: one change across several repositories")
    wsub = w.add_subparsers(dest="wcmd", required=True)
    wi = wsub.add_parser("init", help="make this folder a workspace for the given repositories")
    wi.add_argument("repos", nargs="+", help="paths to git repositories")
    wi.add_argument("--name", action="append", help="short name per repository, in the same order")
    wi.set_defaults(fn=cmd_ws_init)
    wa = wsub.add_parser("add", help="add repositories to this workspace")
    wa.add_argument("repos", nargs="+")
    wa.add_argument("--name", action="append")
    wa.set_defaults(fn=cmd_ws_add)
    wsub.add_parser("list", help="list the workspace repositories").set_defaults(fn=cmd_ws_list)
    wr = wsub.add_parser("run", help="run a multi-repo task file (TOML)")
    wr.add_argument("task")
    wr.add_argument("--tag", action="append")
    wr.set_defaults(fn=cmd_ws_run)
    wrs = wsub.add_parser("resume", help="resume a paused multi-repo task")
    wrs.add_argument("task_id")
    wrs.set_defaults(fn=cmd_ws_resume)
    wst = wsub.add_parser("status", help="list tasks, or show one multi-repo task and its parts")
    wst.add_argument("task_id", nargs="?")
    wst.add_argument("--json", action="store_true")
    wst.set_defaults(fn=cmd_ws_status)
    wk = wsub.add_parser("ask", help="plan a change across repositories from one plain-language request")
    wk.add_argument("request", nargs="+")
    wk.add_argument("--yes", action="store_true", help="run the plan straight away instead of only writing it")
    wk.set_defaults(fn=cmd_ws_ask)
    c = sub.add_parser("chat", help="one read-only message to a provider (reads the prompt from stdin with -)")
    c.add_argument("prompt", nargs="*")
    c.add_argument("--provider", default="auto")
    c.add_argument("--session", help="chat session name; usage is grouped under it")
    c.add_argument("--resume", help="provider session id to continue")
    c.add_argument("--model", help="model id for this message (default: the provider's chat setting)")
    c.add_argument("--effort", help="reasoning effort for this message, one of the provider's declared levels")
    c.add_argument("--image", action="append", help="attach an image file (providers with input.image)")
    c.add_argument("--json-schema", help="JSON Schema (file or inline JSON) for a validated final answer")
    c.add_argument("--fork", action="store_true", help="with --resume: continue as a new session (session.fork)")
    c.add_argument("--max-budget-usd", type=float, help="stop the run at this estimated spend (budget.max_usd)")
    c.add_argument("--search", action="store_true", help="allow live web search for this message")
    c.add_argument("--json", action="store_true")
    c.add_argument("--stream", action="store_true", help="print JSON-lines events (text, tool, done) as they happen")
    c.set_defaults(fn=cmd_chat)
    ar = sub.add_parser("artifact", help="create one file fast: text formats, svg, yaml, mermaid, zip (own branch)")
    ar.add_argument("action", choices=["write", "generate", "build", "zip", "list", "formats"])
    ar.add_argument("path", nargs="?")
    ar.add_argument(
        "text", nargs="*", help="generate: what the file should contain (- reads stdin); zip: tracked files/folders"
    )
    ar.add_argument("--replace", action="store_true", help="make a new version of an existing tracked file")
    ar.add_argument(
        "--from", dest="source", help="write/build: read the content or JSON spec from this file (- or omitted: stdin)"
    )
    ar.add_argument("--objective", help="write: the request, kept with the task")
    ar.add_argument("--provider", default="auto")
    ar.add_argument("--json", action="store_true")
    ar.set_defaults(fn=cmd_artifact)
    pv = sub.add_parser("providers", help="list, add, enable, disable or test providers")
    pv.add_argument(
        "action",
        nargs="?",
        choices=["list", "add", "set", "speed", "enable", "disable", "test", "capabilities", "registry"],
    )
    pv.add_argument("name", nargs="?")
    pv.add_argument("--base-url")
    pv.add_argument("--model", default=None)
    pv.add_argument("--key-env")
    pv.add_argument("--role", default="summaries")
    pv.add_argument("--turns", type=int, help="speed: most tool turns per chat answer")
    pv.add_argument("--effort", choices=["low", "medium", "high", "default"], help="speed: reasoning effort in chat")
    pv.add_argument("--fast-start", choices=["on", "off"], help="speed: skip loading MCP servers in chat")
    pv.add_argument(
        "--tools",
        default=None,
        help='speed: built-in tools chat may use, e.g. Read,Grep,Glob; "default" for the full set, "" for none',
    )
    pv.add_argument("--json", action="store_true")
    pv.add_argument("--discover", action="store_true", help="capabilities: ask each provider for its model list")
    pv.set_defaults(fn=cmd_providers)
    us = sub.add_parser("usage", help="token use per provider")
    us.add_argument("--json", action="store_true")
    us.set_defaults(fn=cmd_usage)
    m = sub.add_parser("mcp", help="MCP server for Claude Code, Codex and other MCP clients")
    msub = m.add_subparsers(dest="mcmd", required=True)
    msub.add_parser("serve", help="serve MCP over stdio (started by the client)").set_defaults(fn=cmd_mcp_serve)
    mc = msub.add_parser("config", help="print client configuration for this project")
    mc.add_argument("--write", action="store_true", help="also write .mcp.json in this folder for Claude Code")
    mc.set_defaults(fn=cmd_mcp_config)
    from .cli_m2 import register as register_m2

    register_m2(sub)
    from .cli_m3 import register as register_m3

    register_m3(sub)
    from .cli_m4 import register as register_m4

    register_m4(sub)
    argv = list(sys.argv[1:] if argv is None else argv)
    # Keep project arguments in argparse's normal position and preserve already-tokenized CLI arguments.
    pos = 0
    while pos < len(argv) and (argv[pos] in ("-C", "--project") or argv[pos].startswith("--project=")):
        pos += 2 if argv[pos] in ("-C", "--project") else 1
    try:
        if pos < len(argv) and argv[pos].startswith("/"):
            argv = argv[:pos] + _slash_args(argv[pos:])
        elif pos < len(argv) and argv[pos] == "slash" and len(argv) == pos + 2 and argv[-1] != "--help":
            import shlex

            line = sys.stdin.read(32_769) if argv[-1] == "-" else argv[-1]
            if len(line) > 32_768:
                raise ValueError("slash command exceeds 32768 characters")
            argv = argv[:pos] + _slash_args(shlex.split(line))
    except ValueError as exc:
        p.error(str(exc))
    args = p.parse_args(argv)
    if getattr(args, "cmd", None) == "providers":
        args.model_given = args.model is not None
        args.model = args.model or "auto"
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
