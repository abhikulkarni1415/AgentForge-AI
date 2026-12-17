"""Turn one plain-language request into a multi-repo plan.

A read-only planning call looks at a short summary of every repository in the workspace and proposes which
repositories need a change, what each part is, and which commands prove it. The plan is written as a task file
for a human to read. Nothing runs until the human runs that file (or passes --yes).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import permissions, router
from .adapters import RunRequest
from .adapters.contract import note_substitution
from .multirepo import MultiSpec
from .spec import SpecError, TaskSpec
from .usage import run_facts

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".agentforge", ".next", "target"}
MANIFESTS = ("package.json", "pyproject.toml", "requirements.txt", "go.mod", "Cargo.toml", "pom.xml", "build.gradle")
# The planner gets a summary of every repository, so it needs only a few tool turns. A provider can set its own
# limit with plan_max_turns; its general max_turns (30 for Claude) is for coding and is not used here.
PLAN_MAX_TURNS = 6


class PlanError(ValueError):
    pass


def repo_summary(name: str, path: Path, max_entries: int = 40) -> str:
    lines = [f"## repository: {name}", f"path: {path}"]
    try:
        entries = sorted(p for p in path.iterdir() if p.name not in SKIP_DIRS)
    except OSError as exc:
        return "\n".join(lines + [f"(cannot read: {exc})"])
    shown = [p.name + ("/" if p.is_dir() else "") for p in entries[:max_entries]]
    lines.append("top level: " + ", ".join(shown) + (" ..." if len(entries) > max_entries else ""))
    for manifest in MANIFESTS:
        f = path / manifest
        if f.is_file():
            text = f.read_text(errors="replace")
            if manifest == "package.json":
                try:
                    data = json.loads(text)
                    text = json.dumps({k: data.get(k) for k in ("name", "scripts", "dependencies")}, indent=1)
                except ValueError:
                    pass
            lines.append(f"{manifest}:\n{text[:1200]}")
    for readme in ("README.md", "README.rst", "README.txt", "README"):
        f = path / readme
        if f.is_file():
            lines.append("README (start):\n" + "\n".join(f.read_text(errors="replace").splitlines()[:30]))
            break
    return "\n".join(lines)


def plan_prompt(request: str, repos: dict[str, Path]) -> str:
    summaries = "\n\n".join(repo_summary(n, p) for n, p in repos.items())
    names = ", ".join(repos)
    return "\n\n".join(
        [
            "You are planning one change across several git repositories. Do not edit any files.",
            f"Request from the developer:\n{request.strip()}",
            f"Repositories in this workspace ({names}):\n\n{summaries}",
            "Rely on these summaries. Open a file only when a summary is not enough to decide; do not list or "
            "search whole repositories.",
            "Decide which repositories need a change. Leave out repositories that do not. Order the parts so that "
            "providers of an API or shared code come before their consumers. For each part give a precise "
            "objective, path patterns it may change, and shell commands that prove the part works (prefer the "
            "repository's existing test commands). Add integration commands only if a check across repositories "
            "is useful; they run from the workspace folder and can use the env vars AGENTFORGE_<NAME>_DIR.",
            "Answer with one JSON object only, no prose:\n"
            '{"id": "short-kebab-id", "objective": "...", "integration": [], "repos": ['
            '{"name": "<repo>", "objective": "...", "scope": ["src/**"], "acceptance": ["..."]}]}',
        ]
    )


def _extract_json(text: str) -> dict:
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [fence.group(1)] if fence else []
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for c in candidates:
        try:
            data = json.loads(c)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    raise PlanError("the planner did not return a JSON plan")


def slug(text: str, limit: int = 30) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-")
    return s or "change"


def parse_plan(text: str, request: str, repos: dict[str, Path]) -> MultiSpec:
    data = _extract_json(text)
    parts = data.get("repos") or []
    if not isinstance(parts, list) or not parts:
        raise PlanError("the plan lists no repositories to change")
    clean = []
    for p in parts:
        if not isinstance(p, dict) or p.get("name") not in repos:
            raise PlanError(f"the plan names a repository that is not in this workspace: {p!r:.80}")
        clean.append(
            {
                "name": p["name"],
                "objective": str(p.get("objective") or "").strip(),
                "scope": [str(s) for s in (p.get("scope") or ["**"])],
                "acceptance": [str(c) for c in (p.get("acceptance") or [])],
            }
        )
    digest = hashlib.sha256(request.encode()).hexdigest()[:6]
    task_id = f"{slug(str(data.get('id') or request))}-{digest}"
    try:
        return MultiSpec(
            id=task_id,
            objective=str(data.get("objective") or request).strip(),
            repos=clean,
            integration=[str(c) for c in (data.get("integration") or [])],
        )
    except SpecError as exc:
        raise PlanError(f"the plan is not valid: {exc}") from exc


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)  # a JSON string is a valid TOML basic string


def _toml_list(items) -> str:
    return "[" + ", ".join(_toml_str(i) for i in items) + "]"


def to_toml(spec: MultiSpec, request: str = "") -> str:
    out = []
    if request:
        out += [f"# Planned by AgentForge from: {line}" for line in request.strip().splitlines()[:5]]
        out += ["# Read and edit this plan, then run: agentforge workspace run <this file>", ""]
    out += [
        "[task]",
        f"id = {_toml_str(spec.id)}",
        f"objective = {_toml_str(spec.objective)}",
        f"integration = {_toml_list(spec.integration)}",
    ]
    for r in spec.repos:
        out += [
            "",
            "[[task.repos]]",
            f"name = {_toml_str(r.name)}",
            f"objective = {_toml_str(r.objective)}",
            f"scope = {_toml_list(r.scope)}",
            f"acceptance = {_toml_list(r.acceptance)}",
        ]
    return "\n".join(out) + "\n"


def plan_turns(pc) -> int:
    """Tool-turn limit for one planning call: plan_max_turns if set, else PLAN_MAX_TURNS."""
    value = pc.extra.get("plan_max_turns", PLAN_MAX_TURNS)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100:
        raise PlanError(f"{pc.name}: plan_max_turns must be a whole number from 1 to 100")
    return value


def make_plan(config, ledger, adapters, request: str) -> tuple[MultiSpec, Path]:
    """One read-only planning call; usage is recorded in the ledger like any other run."""
    if not request.strip():
        raise PlanError("the request is empty")
    digest = hashlib.sha256(request.encode()).hexdigest()[:6]
    record = TaskSpec(id=f"plan-{slug(request, 20)}-{digest}", objective=request, kind="research", tags=["plan"])
    if ledger.task(record.id) is None:
        ledger.create_task(record)
    role = "plan" if config.routing.get("plan") else "coding"
    selected, explanation = {}, []
    excluded = tuple(n for n, ad in adapters.items() if not ad.enforces_read_only)
    try:
        provider = router.pick(
            role, record, adapters, config, exclude=excluded, selection=selected, explain=explanation
        )
    except router.NoProvider as exc:
        ledger.update_task(record.id, status="paused")
        raise PlanError(str(exc)) from exc
    pc = config.providers[provider]
    from .agents import AgentRegistry
    from .plugins import active_plugins

    plugins = active_plugins(config)
    agents = AgentRegistry.load(config.state_dir, extra=[a for p in plugins for a in p.agents])
    agent = agents.for_request(provider, selected.get("model"), ["planning", "architecture", "requirements"])
    prompt = plan_prompt(request, config.repos)
    if agent:
        prompt = f"Role: {agent.role}. {agent.objective} Keep this plan read-only.\n\n{prompt}"
    sid = ledger.start_step(record.id, "plan", 1, provider)
    req = RunRequest(
        prompt=prompt,
        workdir=config.root,
        read_only=True,
        max_turns=plan_turns(pc),
        timeout_s=60 * pc.timeout_minutes,
        model=selected.get("model") or pc.extra.get("model"),
        effort=selected.get("effort"),
    )
    permissions.apply(req, permissions.policy(config))
    ledger.event(
        record.id,
        "route.decision",
        provider=provider,
        explanation=explanation,
        agent=agent.id if agent else None,
        **selected,
    )
    res = adapters[provider].run(req)
    ledger.record_usage(
        record.id,
        sid,
        provider,
        res.usage,
        model=res.model,
        raw=(res.raw or "")[-4000:],
        usage_raw=res.usage_raw,
        **adapters[provider].accounting(),
        facts=run_facts(req, res, task_class="plan"),
    )
    note_substitution(ledger, record.id, provider, req.model, res.model)
    if not res.ok:
        ledger.finish_step(sid, "failed", detail=res.error)
        ledger.update_task(record.id, status="paused" if res.error_kind in ("quota", "auth", "timeout") else "failed")
        raise PlanError(f"{provider}: {res.error}")
    try:
        spec = parse_plan(res.text, request, config.repos)
    except PlanError as exc:
        ledger.finish_step(sid, "failed", detail=str(exc))
        ledger.update_task(record.id, status="failed")
        raise
    path = config.state_dir / "plans" / f"{spec.id}.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_toml(spec, request), encoding="utf-8")
    ledger.finish_step(sid, "done", session_id=res.session_id, detail=str(path))
    ledger.update_task(record.id, status="completed")
    return spec, path
