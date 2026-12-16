"""Bounded multi-agent collaboration (M3 Phase 8). Standard library only.

A collaboration is a small DAG of tasks, each assigned to one agent from the registry. The executor that actually
does a task is injected: in production it is the M1 runner or the M2 `ask` pipeline (so routing, data sharing,
budgets, gates and the ledger keep applying); in tests it is a deterministic function.

Enforced before and during execution:
- maximum delegation depth and maximum number of distinct agents;
- no cycles in task dependencies, and no delegation loop (the same agent and objective already in the chain);
- bounded retries per task and a total call budget;
- write permission: a task that writes paths needs an agent whose `write` patterns cover them;
- conflict detection: two tasks that may run independently and write overlapping paths are refused up front, and
  overlapping writes reported at run time are escalated to a human;
- independent review: a review task must use a different agent than the task it reviews, and, when providers are
  known, a different provider (no self-approval);
- provider data sharing: `provider_class` and the content sensitivity are checked with the 2A.3 rule.
Parallel execution happens only when `Limits.parallel` is set (owner-approved); the default is sequential.
Results flow to dependent tasks as structured handoffs (shared, authorized knowledge).
"""

from __future__ import annotations

import fnmatch
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .agents import AgentRegistry
from .sensitivity import allowed, classify, project_policy
from .structured_handoff import Handoff


@dataclass
class Limits:
    max_depth: int = 2
    max_agents: int = 4
    max_retries: int = 1
    max_calls: int = 12
    parallel: bool = False


@dataclass
class CollabTask:
    id: str
    agent: str
    objective: str
    deps: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    reviews: str | None = None
    parent: str | None = None
    provider: str | None = None
    provider_class: str = "subscription"


@dataclass
class TaskResult:
    ok: bool
    summary: str = ""
    handoff: Handoff | None = None
    written: list[str] = field(default_factory=list)
    verdict: str | None = None  # approve | request_changes for review tasks
    delegate: list[CollabTask] = field(default_factory=list)
    calls: int = 1


@dataclass
class Outcome:
    status: str  # done | needs_human | refused | failed
    results: dict = field(default_factory=dict)
    attempts: dict = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    calls: int = 0
    order: list[str] = field(default_factory=list)

    def consolidated(self) -> str:
        lines = [f"status: {self.status}"]
        for tid in self.order:
            r = self.results.get(tid)
            if r is not None:
                lines.append(
                    f"- {tid}: {'ok' if r.ok else 'failed'}{' ' + r.verdict if r.verdict else ''}: {r.summary}"
                )
        lines += [f"! {p}" for p in self.problems]
        return "\n".join(lines)


def _overlap(a: list[str], b: list[str]) -> bool:
    return any(x == y or fnmatch.fnmatch(x, y) or fnmatch.fnmatch(y, x) for x in a for y in b)


class Collaboration:
    def __init__(
        self,
        registry: AgentRegistry,
        executor: Callable[[CollabTask, object, list[Handoff]], TaskResult],
        limits: Limits | None = None,
        config=None,
    ):
        self.reg, self.exe, self.limits, self.config = registry, executor, limits or Limits(), config

    # ---------------------------------------------------------------- validation
    def validate(self, tasks: list[CollabTask]) -> list[str]:
        p, by_id = [], {t.id: t for t in tasks}
        if len(by_id) != len(tasks):
            p.append("duplicate task ids")
        agents = {t.agent for t in tasks}
        if len(agents) > self.limits.max_agents:
            p.append(f"{len(agents)} agents exceed the limit of {self.limits.max_agents}")
        for t in tasks:
            try:
                a = self.reg.get(t.agent)
            except ValueError as exc:
                p.append(str(exc))
                continue
            if a.status != "active":
                p.append(f"{t.id}: agent {t.agent} is {a.status}")
            for d in t.deps:
                if d not in by_id:
                    p.append(f"{t.id}: unknown dependency {d}")
            bad = [w for w in t.writes if not a.may_write(w)]
            if bad:
                p.append(f"{t.id}: agent {t.agent} may not write {bad}")
            if t.provider and not a.may_use_provider(t.provider):
                p.append(f"{t.id}: agent {t.agent} may not use provider {t.provider}")
            level = classify(t.objective, from_repository=bool(t.writes)).level
            ok, why = allowed(level, t.provider_class, project_policy(self.config) if self.config else {})
            if not ok:
                p.append(f"{t.id}: data sharing refused: {why}")
            if t.reviews:
                rev = by_id.get(t.reviews)
                if rev is None:
                    p.append(f"{t.id}: reviews unknown task {t.reviews}")
                else:
                    if rev.agent == t.agent:
                        p.append(f"{t.id}: self-approval: {t.agent} cannot review its own task")
                    if rev.provider and t.provider and rev.provider == t.provider:
                        p.append(f"{t.id}: self-approval: review uses the author's provider {t.provider}")
                    if t.reviews not in t.deps:
                        t.deps.append(t.reviews)
        if self._cycle(tasks):
            p.append("task dependencies contain a cycle")
        # independent tasks (neither depends on the other) must not write the same paths
        anc = {t.id: self._ancestors(t.id, by_id) for t in tasks}
        for i, a in enumerate(tasks):
            for b in tasks[i + 1 :]:
                independent = a.id not in anc[b.id] and b.id not in anc[a.id]
                if independent and a.writes and b.writes and _overlap(a.writes, b.writes):
                    p.append(f"conflict: {a.id} and {b.id} may write the same paths; make one depend on the other")
        return p

    @staticmethod
    def _ancestors(tid, by_id) -> set[str]:
        out, stack = set(), list(by_id[tid].deps) if tid in by_id else []
        while stack:
            d = stack.pop()
            if d in out or d not in by_id:
                continue
            out.add(d)
            stack += by_id[d].deps
        return out

    @staticmethod
    def _cycle(tasks) -> bool:
        deps = {t.id: set(t.deps) for t in tasks}
        state: dict[str, int] = {}

        def visit(n) -> bool:
            if state.get(n) == 1:
                return True
            if state.get(n) == 2 or n not in deps:
                return False
            state[n] = 1
            if any(visit(d) for d in deps[n]):
                return True
            state[n] = 2
            return False

        return any(visit(t) for t in deps)

    def _depth(self, t: CollabTask, by_id) -> int:
        d, cur = 0, t
        while cur.parent and cur.parent in by_id:
            d += 1
            cur = by_id[cur.parent]
        return d

    def _loop(self, t: CollabTask, by_id) -> bool:
        cur = by_id.get(t.parent) if t.parent else None
        while cur is not None:
            if cur.agent == t.agent and cur.objective.strip().lower() == t.objective.strip().lower():
                return True
            cur = by_id.get(cur.parent) if cur.parent else None
        return False

    # ---------------------------------------------------------------- execution
    def run(self, tasks: list[CollabTask]) -> Outcome:
        out = Outcome("done")
        problems = self.validate(tasks)
        if problems:
            out.status, out.problems = "refused", problems
            return out
        by_id = {t.id: t for t in tasks}
        pending = [t.id for t in tasks]
        written: dict[str, str] = {}
        while pending:

            def passed(d):
                r = out.results.get(d)  # a review that did not approve blocks its dependents
                return r is not None and r.ok and not (by_id[d].reviews and r.verdict != "approve")

            ready = [tid for tid in pending if all(passed(d) for d in by_id[tid].deps)]
            blocked = [tid for tid in pending if any(d in out.results and not passed(d) for d in by_id[tid].deps)]
            for tid in blocked:
                pending.remove(tid)
                out.problems.append(f"{tid}: skipped because a dependency failed")
            if not ready:
                if pending:
                    out.problems.append(f"no runnable task among {pending}")
                break
            batch = ready if self.limits.parallel else ready[:1]
            if self.limits.parallel and len(batch) > 1:
                with ThreadPoolExecutor(max_workers=min(4, len(batch))) as pool:
                    results = list(pool.map(lambda tid: (tid, self._attempt(by_id[tid], by_id, out)), batch))
            else:
                results = [(tid, self._attempt(by_id[tid], by_id, out)) for tid in batch]
            for tid, res in results:
                pending.remove(tid)
                out.results[tid] = res
                out.order.append(tid)
                for w in res.written:
                    if w in written and written[w] != tid and not self._ordered(written[w], tid, by_id):
                        out.problems.append(f"conflict: {written[w]} and {tid} both wrote {w}")
                        out.status = "needs_human"
                    written[w] = tid
                    t = by_id[tid]
                    if not self.reg.get(t.agent).may_write(w):
                        out.problems.append(f"{tid}: wrote {w} without permission")
                        out.status = "needs_human"
                if by_id[tid].reviews and res.ok and res.verdict == "request_changes":
                    out.problems.append(f"{tid}: reviewer requested changes; escalate to the author or the owner")
                    out.status = "needs_human"
                for child in res.delegate:
                    child.parent = tid
                    if child.id in by_id:
                        out.problems.append(f"{tid}: delegation reuses task id {child.id}")
                        continue
                    by_id[child.id] = child
                    if self._depth(child, by_id) > self.limits.max_depth:
                        out.problems.append(f"{tid}: delegation depth limit {self.limits.max_depth} reached")
                        del by_id[child.id]
                        out.status = "needs_human"
                        continue
                    if self._loop(child, by_id):
                        out.problems.append(f"{tid}: recursive delegation to {child.agent} refused")
                        del by_id[child.id]
                        out.status = "needs_human"
                        continue
                    errs = self.validate(list(by_id.values()))
                    if errs:
                        out.problems += [f"{tid}: delegation refused: {e}" for e in errs]
                        del by_id[child.id]
                        out.status = "needs_human"
                        continue
                    pending.append(child.id)
        if any(not r.ok for r in out.results.values()) and out.status == "done":
            out.status = "failed"
        if out.calls > self.limits.max_calls and out.status == "done":
            out.status = "needs_human"
        return out

    def _ordered(self, a: str, b: str, by_id) -> bool:
        return a in self._ancestors(b, by_id) or b in self._ancestors(a, by_id)

    def _attempt(self, t: CollabTask, by_id, out: Outcome) -> TaskResult:
        agent = self.reg.get(t.agent)
        inputs = [out.results[d].handoff for d in t.deps if d in out.results and out.results[d].handoff]
        last = TaskResult(False, "not run")
        for attempt in range(1, self.limits.max_retries + 2):
            if out.calls >= self.limits.max_calls:
                out.problems.append(f"{t.id}: call budget {self.limits.max_calls} exhausted")
                return TaskResult(False, "budget exhausted", calls=0)
            out.attempts[t.id] = attempt
            try:
                last = self.exe(t, agent, inputs)
            except Exception as exc:  # noqa: BLE001 - one failing task must not crash the collaboration
                last = TaskResult(False, f"{type(exc).__name__}: {exc}")
            out.calls += max(0, last.calls)
            if last.ok:
                return last
        return last
