"""Lightweight declarative workflow engine (M3 Phase 10). Deterministic; standard library only.

A workflow definition is versioned data (dict, JSON or TOML):

    name = "bug-fix"            version = "1.0.0"
    [[steps]] id = "impact"    type = "tool"      tool = "impact"
    [[steps]] id = "fix"       type = "agent"     agent = "developer"  skill = "fix-bug"  needs = ["impact"]
              writes = ["src/**"]  retries = 1  timeout_s = 1800
    [[steps]] id = "review"    type = "agent"     agent = "reviewer"   skill = "review-code"  needs = ["fix"]
    [[steps]] id = "approve"   type = "approval"  needs = ["review"]   when = "review.verdict == 'approve'"

Step types: `tool` (a deterministic handler), `agent` (an agent task through the injected executor), `validate`
(a check handler that must return ok), `approval` (a human gate), `condition` (evaluates `when` only).
`when` is a tiny safe expression: `<step>.ok`, `not <step>.ok`, `<step>.<key> == '<value>'` or `!=`.

Validation before execution: unique ids, known types, known dependencies, no cycles, active agents, known skills,
agent tools cover the skill's tools, writes are within the agent's write permissions, and any `protected` step
(deployments, pushes, external mutations) depends on an approval step. A `deploy` step is always protected.

Execution: dependency order; a checkpoint (atomic JSON) after every step; bounded retries; per-step timeout;
cancellation through `cancel()` (checked between steps); `awaiting_approval` pauses the run until `resume()` is
called with the approval granted; an audit log of every event (JSON lines). Parallel groups run concurrently only
when the engine is created with `allow_parallel=True` (owner-approved); otherwise everything is sequential.
A handler that times out is reported as failed; its thread cannot be killed and is left to finish in the background.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import tomllib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import asdict, dataclass, field
from pathlib import Path

STEP_TYPES = ("tool", "agent", "validate", "approval", "condition")
_WHEN = re.compile(r"^\s*(not\s+)?([\w-]+)\.(\w+)\s*(?:(==|!=)\s*'([^']*)')?\s*$")


@dataclass
class Step:
    id: str
    type: str
    needs: list[str] = field(default_factory=list)
    agent: str | None = None
    skill: str | None = None
    tool: str | None = None
    when: str | None = None
    writes: list[str] = field(default_factory=list)
    retries: int = 0
    timeout_s: float = 1800
    group: str | None = None
    protected: bool = False
    params: dict = field(default_factory=dict)


@dataclass
class Workflow:
    name: str
    version: str
    steps: list[Step]
    description: str = ""
    domain: str = "software"

    @classmethod
    def from_dict(cls, d: dict) -> "Workflow":
        steps = []
        for s in d.get("steps", []):
            s = dict(s)
            if s.get("tool") == "deploy" or s.get("type") == "deploy":
                s["protected"] = True
                if s.get("type") == "deploy":
                    s["type"], s["tool"] = "tool", "deploy"
            steps.append(Step(**{k: v for k, v in s.items() if k in Step.__dataclass_fields__}))
        return cls(
            d["name"], str(d.get("version", "1.0.0")), steps, d.get("description", ""), d.get("domain", "software")
        )

    @classmethod
    def load(cls, path: Path) -> "Workflow":
        text = Path(path).read_text(encoding="utf-8")
        return cls.from_dict(json.loads(text) if str(path).endswith(".json") else tomllib.loads(text))


@dataclass
class StepResult:
    ok: bool
    output: dict = field(default_factory=dict)
    error: str | None = None
    attempts: int = 0
    skipped: bool = False


@dataclass
class Run:
    run_id: str
    workflow: str
    version: str
    status: str = "running"  # running | done | failed | cancelled | awaiting_approval
    results: dict = field(default_factory=dict)
    waiting_for: str | None = None
    inputs: dict = field(default_factory=dict)
    approvals: list[str] = field(default_factory=list)
    updated: float = 0.0


def validate(wf: Workflow, agents=None, skills=None) -> list[str]:
    errs = []
    ids = [s.id for s in wf.steps]
    if len(set(ids)) != len(ids):
        errs.append("duplicate step ids")
    by = {s.id: s for s in wf.steps}
    for s in wf.steps:
        if s.type not in STEP_TYPES:
            errs.append(f"{s.id}: unknown step type {s.type!r}")
        for n in s.needs:
            if n not in by:
                errs.append(f"{s.id}: unknown dependency {n!r}")
        if s.when:
            m = _WHEN.match(s.when)
            if not m or m.group(2) not in by:
                errs.append(f"{s.id}: invalid condition {s.when!r}")
            elif m.group(2) not in _ancestors(s.id, by):
                errs.append(f"{s.id}: condition reads {m.group(2)!r}, which is not a dependency")
        if s.type == "agent":
            if not s.agent:
                errs.append(f"{s.id}: an agent step needs an agent")
            elif agents is not None:
                try:
                    a = agents.get(s.agent)
                except ValueError:
                    errs.append(f"{s.id}: unknown agent {s.agent!r}")
                    a = None
                if a is not None:
                    if a.status != "active":
                        errs.append(f"{s.id}: agent {s.agent} is {a.status}")
                    bad = [w for w in s.writes if not a.may_write(w)]
                    if bad:
                        errs.append(f"{s.id}: permission conflict: {s.agent} may not write {bad}")
                    if skills is not None and s.skill:
                        sk = skills.skills.get(s.skill)
                        if sk is None:
                            errs.append(f"{s.id}: unknown skill {s.skill!r}")
                        else:
                            miss = [t for t in sk.tools if not a.may_use(t)]
                            if miss:
                                errs.append(f"{s.id}: missing capability: {s.agent} lacks tools {miss} for {s.skill}")
        if s.type in ("tool", "validate") and not s.tool:
            errs.append(f"{s.id}: a {s.type} step needs a tool")
        if s.protected:
            gates = [by[a] for a in _ancestors(s.id, by) if a in by and by[a].type == "approval"]
            if not gates:
                errs.append(f"{s.id}: protected step must depend on an approval step")
            for gate in gates:
                if gate.when:
                    errs.append(f"{gate.id}: an approval that guards protected step {s.id} cannot be conditional")
    if _has_cycle(by):
        errs.append("workflow contains a cycle")
    return errs


def _ancestors(sid, by) -> set[str]:
    out, stack = set(), list(by[sid].needs)
    while stack:
        n = stack.pop()
        if n in out or n not in by:
            continue
        out.add(n)
        stack += by[n].needs
    return out


def _has_cycle(by) -> bool:
    state: dict[str, int] = {}

    def visit(n):
        if state.get(n) == 1:
            return True
        if state.get(n) == 2 or n not in by:
            return False
        state[n] = 1
        if any(visit(d) for d in by[n].needs):
            return True
        state[n] = 2
        return False

    return any(visit(n) for n in by)


def _eval(expr: str, results: dict) -> bool:
    m = _WHEN.match(expr)
    neg, sid, key, op, val = m.groups()
    r = results.get(sid)
    if r is None:
        return False
    if key == "ok" and op is None:
        v = bool(r["ok"]) and not r.get("skipped")
    else:
        got = str(r.get("output", {}).get(key))
        v = (got == val) if op == "==" else (got != val) if op == "!=" else bool(r.get("output", {}).get(key))
    return (not v) if neg else v


class WorkflowEngine:
    def __init__(
        self,
        state_dir: Path,
        *,
        tools: dict[str, Callable] | None = None,
        executor: Callable | None = None,
        agents=None,
        skills=None,
        allow_parallel: bool = False,
    ):
        self.dir = Path(state_dir) / "workflows"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tools, self.executor, self.agents, self.skills = tools or {}, executor, agents, skills
        self.allow_parallel = allow_parallel

    # ---------------------------------------------------------------- persistence
    def _cp(self, run_id: str) -> Path:
        if not re.match(r"^[\w.-]{1,80}$", run_id):
            raise ValueError("run ids are 1-80 letters, digits, '.', '_' or '-'")
        return self.dir / f"{run_id}.json"

    def _save(self, run: Run) -> None:
        run.updated = time.time()
        path = self._cp(run.run_id)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".tmp-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(run), f, indent=1, sort_keys=True)
        os.replace(tmp, path)

    def _log(self, run: Run, event: str, **data) -> None:
        with (self.dir / f"{run.run_id}.log.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.time(), "event": event, **data}, sort_keys=True, default=str) + "\n")

    def load(self, run_id: str) -> Run:
        try:
            return Run(**json.loads(self._cp(run_id).read_text(encoding="utf-8")))
        except FileNotFoundError:
            raise ValueError(f"no workflow run {run_id!r}") from None
        except (ValueError, TypeError) as exc:
            raise ValueError(f"workflow checkpoint {run_id!r} is corrupted: {exc}") from exc

    def history(self, run_id: str) -> list[dict]:
        self._cp(run_id)  # validates the id
        p = self.dir / f"{run_id}.log.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def cancel(self, run_id: str) -> None:
        self._cp(run_id)  # validates the id
        (self.dir / f"{run_id}.cancel").write_text("cancel", encoding="utf-8")

    # ---------------------------------------------------------------- execution
    def start(self, wf: Workflow, run_id: str, inputs: dict | None = None, approvals=()) -> Run:
        errs = validate(wf, self.agents, self.skills)
        if errs:
            raise ValueError("invalid workflow: " + "; ".join(errs))
        if self._cp(run_id).exists():
            raise ValueError(f"run {run_id!r} exists; use resume")
        run = Run(run_id, wf.name, wf.version, inputs=dict(inputs or {}), approvals=list(approvals))
        self._log(run, "start", workflow=wf.name, version=wf.version)
        return self._drive(wf, run)

    def resume(self, wf: Workflow, run_id: str, approve: list[str] = ()) -> Run:
        run = self.load(run_id)
        if run.workflow != wf.name or run.version != wf.version:
            raise ValueError("checkpoint belongs to another workflow or version")
        if run.status in ("done", "cancelled"):
            return run
        run.approvals = sorted(set(run.approvals) | set(approve))
        run.status, run.waiting_for = "running", None
        # failed steps are retried on resume; completed ones are kept
        run.results = {k: v for k, v in run.results.items() if v["ok"] or v.get("skipped")}
        self._log(run, "resume", approvals=list(approve))
        return self._drive(wf, run)

    def _drive(self, wf: Workflow, run: Run) -> Run:
        by = {s.id: s for s in wf.steps}
        self._by = by
        while True:
            if (self.dir / f"{run.run_id}.cancel").exists():
                run.status = "cancelled"
                self._log(run, "cancelled")
                self._save(run)
                return run
            done = set(run.results)
            ready = [s for s in wf.steps if s.id not in done and all(n in done for n in s.needs)]
            if not ready:
                failed = [k for k, v in run.results.items() if not v["ok"] and not v.get("skipped")]
                run.status = "failed" if failed or len(done) < len(by) else "done"
                self._log(run, run.status)
                self._save(run)
                return run
            batch = [ready[0]]
            if self.allow_parallel and ready[0].group:
                batch = [s for s in ready if s.group == ready[0].group]
            outs = self._batch(batch, run)
            waiting = None
            for s, res in outs:
                if res is None:  # approval needed; record the siblings' results first
                    waiting = waiting or s.id
                    continue
                run.results[s.id] = asdict(res)
                self._log(
                    run, "step", step=s.id, ok=res.ok, skipped=res.skipped, attempts=res.attempts, error=res.error
                )
                self._save(run)
            if waiting:
                run.status, run.waiting_for = "awaiting_approval", waiting
                self._log(run, "awaiting_approval", step=waiting)
                self._save(run)
                return run

    def _batch(self, steps, run):
        if len(steps) == 1:
            return [(steps[0], self._step(steps[0], run))]
        with ThreadPoolExecutor(max_workers=min(4, len(steps))) as pool:
            return list(zip(steps, pool.map(lambda s: self._step(s, run), steps), strict=True))

    def _step(self, s: Step, run: Run) -> StepResult | None:
        failed_dep = [n for n in s.needs if not run.results[n]["ok"] or run.results[n].get("skipped")]
        if s.protected:
            by = getattr(self, "_by", {})
            gates = [a for a in _ancestors(s.id, by) if by[a].type == "approval"] if by else []
            granted = [
                a
                for a in gates
                if run.results.get(a, {}).get("ok") and not run.results[a].get("skipped") and a in run.approvals
            ]
            if not gates or len(granted) != len(gates):
                return StepResult(False, error="protected step refused: its approval was not granted", skipped=True)
        if s.when and not _eval(s.when, run.results):
            return StepResult(True, {"reason": f"condition false: {s.when}"}, skipped=True)
        if failed_dep and not s.when:
            return StepResult(False, error=f"dependencies did not succeed: {failed_dep}", skipped=True)
        if s.type == "condition":
            return StepResult(True, {"value": True})
        if s.type == "approval":
            return StepResult(True, {"approved_by": "owner"}) if s.id in run.approvals else None
        fn = self._handler(s)
        if fn is None:
            return StepResult(False, error=f"no handler for {s.type} {s.tool or s.agent}")
        ctx = {"inputs": run.inputs, "results": run.results, "step": asdict(s)}
        last = StepResult(False, error="not run")
        for attempt in range(1, max(0, int(s.retries)) + 2):
            pool = ThreadPoolExecutor(max_workers=1)
            fut = pool.submit(fn, s, ctx)
            try:
                out = fut.result(timeout=s.timeout_s)
                ok = bool(out.get("ok", True)) if isinstance(out, dict) else bool(out)
                last = StepResult(
                    ok,
                    out if isinstance(out, dict) else {"value": out},
                    None if ok else "step reported failure",
                    attempt,
                )
            except FutureTimeout:
                # the handler cannot be cancelled: never start a second copy beside it
                last = StepResult(
                    False, error=f"timed out after {s.timeout_s}s; may still be running", attempts=attempt
                )
                pool.shutdown(wait=False)
                break
            except Exception as exc:  # noqa: BLE001 - a failing step is recorded, never crashes the engine
                last = StepResult(False, error=f"{type(exc).__name__}: {exc}", attempts=attempt)
            finally:
                pool.shutdown(wait=False)
            if s.type == "validate" and not last.ok:
                break  # a failed validation is a result, not a transient error
            if last.ok:
                break
        return last

    def _handler(self, s: Step):
        if s.type == "agent":
            if self.executor is None:
                return None
            return lambda step, ctx: self.executor(step, ctx)
        return self.tools.get(s.tool)


def _wf(name, desc, steps, domain="software") -> Workflow:
    return Workflow.from_dict({"name": name, "version": "1.0.0", "description": desc, "domain": domain, "steps": steps})


BUILTIN = [
    _wf("bug-fix", "Reproduce, fix, review and approve a bug fix", [
        {"id": "impact", "type": "tool", "tool": "impact"},
        {"id": "fix", "type": "agent", "agent": "developer", "skill": "fix-bug", "needs": ["impact"], "retries": 1},
        {"id": "gates", "type": "validate", "tool": "gates", "needs": ["fix"]},
        {"id": "review", "type": "agent", "agent": "reviewer", "skill": "review-code", "needs": ["gates"]},
        {"id": "approve", "type": "approval", "needs": ["review"], "when": "review.verdict == 'approve'"},
    ]),
    _wf("feature", "Design, implement, test, review and approve a feature", [
        {"id": "requirements", "type": "agent", "agent": "analyst"},
        {"id": "design", "type": "agent", "agent": "architect", "skill": "analyze-impact", "needs": ["requirements"]},
        {"id": "build", "type": "agent", "agent": "developer", "needs": ["design"], "retries": 1},
        {"id": "tests", "type": "agent", "agent": "qa", "skill": "generate-tests", "needs": ["build"]},
        {"id": "gates", "type": "validate", "tool": "gates", "needs": ["tests"]},
        {"id": "review", "type": "agent", "agent": "reviewer", "skill": "review-code", "needs": ["gates"]},
        {"id": "approve", "type": "approval", "needs": ["review"], "when": "review.verdict == 'approve'"},
    ]),
    _wf("code-review", "Independent review of a change", [
        {"id": "impact", "type": "tool", "tool": "impact"},
        {"id": "review", "type": "agent", "agent": "reviewer", "skill": "review-code", "needs": ["impact"]},
    ]),
    _wf("security-audit", "Security audit with an owner sign-off", [
        {"id": "scan", "type": "tool", "tool": "secret-scan"},
        {"id": "audit", "type": "agent", "agent": "security", "skill": "security-audit", "needs": ["scan"]},
        {"id": "signoff", "type": "approval", "needs": ["audit"]},
    ]),
    _wf("cross-repo-change", "Plan a change across repositories; each write needs approval", [
        {"id": "plan", "type": "tool", "tool": "xrepo-plan"},
        {"id": "authorize", "type": "approval", "needs": ["plan"]},
        {"id": "apply", "type": "tool", "tool": "multirepo-run", "needs": ["authorize"], "protected": True},
        {"id": "review", "type": "agent", "agent": "reviewer", "skill": "review-code", "needs": ["apply"]},
    ]),
    _wf("research", "Technical research from approved sources", [
        {"id": "collect", "type": "agent", "agent": "research", "skill": "research"},
        {"id": "check", "type": "validate", "tool": "citations", "needs": ["collect"]},
    ]),
    _wf("documentation", "Write documentation from verified facts", [
        {"id": "facts", "type": "tool", "tool": "graph-query"},
        {"id": "write", "type": "agent", "agent": "documentation", "skill": "create-document", "needs": ["facts"]},
        {"id": "review", "type": "agent", "agent": "reviewer", "skill": "review-code", "needs": ["write"]},
    ]),
    _wf("deploy", "Deployment: defined, never run without explicit authorization", [
        {"id": "gates", "type": "validate", "tool": "gates"},
        {"id": "authorize", "type": "approval", "needs": ["gates"]},
        {"id": "deploy", "type": "deploy", "needs": ["authorize"]},
    ]),
]  # fmt: skip


def builtin(name: str) -> Workflow:
    for w in BUILTIN:
        if w.name == name:
            return w
    raise ValueError(f"unknown workflow {name!r}")
