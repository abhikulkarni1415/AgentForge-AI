"""agentforge command line: enable, disable, run, resume, status, usage, bench, handoff, doctor."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__
from .adapters import RunRequest, build_adapters
from .config import DEFAULT_TOML, STATE_DIR, Config
from .handoff import install_block, remove_block
from .ledger import Ledger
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
        cfg_path.write_text(DEFAULT_TOML)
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
    _print_outcome(led, out)
    return 0 if out.status in ("awaiting_approval", "completed") else 2


def cmd_resume(args) -> int:
    root = _root(args)
    _guard(root)
    cfg, led = _open(root)
    out = Runner(cfg, led, build_adapters(cfg)).resume(args.task_id)
    _print_outcome(led, out)
    return 0 if out.status in ("awaiting_approval", "completed") else 2


def _fmt(v) -> str:
    return "unknown" if v is None else (f"{v:,}" if isinstance(v, int) else f"{v:.4f}")


def _print_outcome(led, out) -> None:
    u = led.task_usage(out.task_id)
    print(f"{out.task_id}: {out.status}. {out.detail}")
    print(
        f"  tokens in {_fmt(u.input_tokens)}, out {_fmt(u.output_tokens)}, cache read "
        f"{_fmt(u.cache_read_tokens)}, API-equivalent cost {_fmt(u.cost_usd)} USD"
    )
    missing = led.unmeasured_runs(out.task_id)
    if missing:
        print(f"  warning: {missing} run(s) reported no usage; they are recorded as unknown, not zero")


def cmd_status(args) -> int:
    root = _root(args)
    cfg, led = _open(root)
    rows = [led.task(args.task_id)] if args.task_id else led.tasks()
    for r in filter(None, rows):
        u = led.task_usage(r["id"])
        tokens = f"in {_fmt(u.input_tokens):>10} out {_fmt(u.output_tokens):>9}"
        print(f"{r['id']:<32} {r['status']:<18} {tokens}  {r['branch'] or ''}")
        if args.task_id:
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
    root = _root(args)
    cfg = Config.load(root)
    print(f"agentforge {__version__}; project {'enabled' if _enabled(root) else 'NOT enabled'}: {root}")
    adapters = build_adapters(cfg)
    for name, ad in adapters.items():
        pc = cfg.providers[name]
        state = "available" if ad.available() else "missing"
        if name == "agy" and ad.available():
            rc = subprocess.run(["agy", "login", "--status"], capture_output=True).returncode
            state += ", signed in" if rc == 0 else ", NOT signed in (run `agy login`)"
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


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="agentforge", description="AgentForge Kernel")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-C", "--project", help="project directory (default: current)")
    sub = p.add_subparsers(dest="cmd", required=True)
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
    s = sub.add_parser("status", help="list tasks, or show one task's steps")
    s.add_argument("task_id", nargs="?")
    s.set_defaults(fn=cmd_status)
    sub.add_parser("bench", help="cost per verified task by arm tag").set_defaults(fn=cmd_bench)
    h = sub.add_parser("handoff", help="search handoffs")
    h.add_argument("action", choices=["search"])
    h.add_argument("query", nargs="+")
    h.add_argument("--limit", type=int, default=5)
    h.set_defaults(fn=cmd_handoff)
    d = sub.add_parser("doctor", help="check provider CLIs and sign-in")
    d.add_argument("--live", action="store_true", help="send one tiny prompt per provider (uses quota)")
    d.set_defaults(fn=cmd_doctor)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
