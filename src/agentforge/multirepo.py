"""Multi-repo workspace: one change that spans several git repositories.

A workspace is a parent folder (it need not be a git repository) whose `.agentforge/config.toml` lists the
repositories under `[repos.<name>]`. A multi-repo task runs one ordinary sub-task per repository, in order,
all on the same branch name. Sub-tasks share one ledger, so later repositories see the handoffs of earlier
ones. When every part passes its own gates, the workspace runs the integration commands across all worktrees
and asks one independent reviewer to read the combined diff. Requested changes go back to the affected
repositories for a bounded number of rounds. Nothing is merged: every repository stops at awaiting_approval.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import cancel as C
from . import gates as G
from . import router
from .handoff import build_handoff
from .runner import DONE_STATES, Outcome, Runner, parse_verdict
from .spec import RISKS, SpecError, TaskSpec
from .workspace import Workspace

_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


@dataclass
class RepoPart:
    name: str
    objective: str
    acceptance: list[str]
    scope: list[str] = field(default_factory=lambda: ["**"])
    provider: str | None = None

    def __post_init__(self) -> None:
        if not _NAME.match(self.name or ""):
            raise SpecError(f"repo name '{self.name}' must be 1-40 chars of lowercase letters, digits and hyphens")
        if not (self.objective or "").strip():
            raise SpecError(f"repo '{self.name}' needs an objective")
        if not self.acceptance:
            raise SpecError(f"repo '{self.name}' needs at least one acceptance command")


@dataclass
class MultiSpec:
    id: str
    objective: str
    repos: list[RepoPart]
    integration: list[str] = field(default_factory=list)
    risk: str = "medium"
    provider: str | None = None
    reviewer: str | None = None
    max_attempts: int = 2
    max_rounds: int = 2
    max_turns: int | None = None
    timeout_minutes: int | None = None
    allow_paid: bool = False
    require_review: bool = True
    tags: list[str] = field(default_factory=list)
    idempotency_key: str = ""
    kind: str = "multi-repo"

    def __post_init__(self) -> None:
        self.repos = [r if isinstance(r, RepoPart) else RepoPart(**r) for r in self.repos]
        if not re.match(r"^[a-z0-9][a-z0-9-]{0,40}$", self.id or ""):
            raise SpecError("multi-repo task id must be 1-41 chars of lowercase letters, digits and hyphens")
        if not (self.objective or "").strip():
            raise SpecError("objective is required")
        if not self.repos:
            raise SpecError("list at least one [[task.repos]] entry")
        names = [r.name for r in self.repos]
        if len(set(names)) != len(names):
            raise SpecError("each repository may appear only once")
        if self.risk not in RISKS:
            raise SpecError(f"risk must be one of {RISKS}")
        if not 1 <= self.max_rounds <= 3:
            raise SpecError("max_rounds must be between 1 and 3")
        if self.risk == "high":
            self.require_review = True
        if not self.idempotency_key:
            body = json.dumps({k: v for k, v in asdict(self).items() if k != "idempotency_key"}, sort_keys=True)
            self.idempotency_key = hashlib.sha256(body.encode()).hexdigest()[:16]

    @property
    def branch(self) -> str:
        return f"agentforge/{self.id}"

    @classmethod
    def from_dict(cls, data: dict) -> "MultiSpec":
        unknown = set(data) - set(cls.__dataclass_fields__)
        if unknown:
            raise SpecError(f"unknown fields: {sorted(unknown)}")
        try:
            return cls(**data)
        except TypeError as exc:
            raise SpecError(str(exc)) from exc

    @classmethod
    def load(cls, path: str | Path) -> "MultiSpec":
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
        return cls.from_dict(data.get("task", data))

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    def sub_id(self, repo: str) -> str:
        return f"{self.id}--{repo}"


def env_name(repo: str) -> str:
    return "AGENTFORGE_" + re.sub(r"[^A-Z0-9]", "_", repo.upper()) + "_DIR"


class WorkspaceRunner:
    """Drives a MultiSpec across the repositories listed in the workspace config."""

    def __init__(self, config, ledger, adapters: dict):
        self.config = config
        self.ledger = ledger
        self.adapters = adapters

    # ---------------------------------------------------------------- entry points
    def run(self, spec: MultiSpec) -> Outcome:
        missing = [r.name for r in spec.repos if r.name not in self.config.repos]
        if missing:
            raise SpecError(f"repositories not in this workspace: {missing}. Add them with `workspace add`.")
        prior = self.ledger.task_by_idem(spec.idempotency_key)
        if prior is not None:
            if prior["status"] in DONE_STATES:
                return Outcome(prior["id"], prior["status"], "already done; not repeated")
            return self.resume(prior["id"])
        self.ledger.create_task(spec)
        self.ledger.update_task(spec.id, branch=spec.branch, worktree=str(self.config.state_dir / "worktrees"))
        return self._drive(spec)

    def resume(self, task_id: str) -> Outcome:
        row = self.ledger.task(task_id)
        if row is None:
            raise KeyError(task_id)
        if row["status"] in DONE_STATES:
            return Outcome(task_id, row["status"], "already done")
        C.clear(self.config.state_dir, task_id)
        return self._drive(MultiSpec.from_dict(json.loads(row["spec"])))

    # ---------------------------------------------------------------- main loop
    def _runner(self, repo: str) -> Runner:
        return Runner(self.config.for_repo(self.config.repos[repo]), self.ledger, self.adapters)

    def _sub_spec(self, spec: MultiSpec, part: RepoPart, earlier: list[str]) -> TaskSpec:
        others = ", ".join(r.name for r in spec.repos if r.name != part.name) or "none"
        objective = "\n\n".join(
            [
                f"This is one part of a change that spans several repositories (workspace task '{spec.id}').",
                f"Overall change:\n{spec.objective.strip()}",
                f"Your part, in repository '{part.name}':\n{part.objective.strip()}",
                f"Other repositories in this change: {others}. Do not try to edit them.",
                "Already done in earlier repositories:\n" + ("\n\n".join(earlier) if earlier else "nothing yet"),
            ]
        )
        return TaskSpec(
            id=spec.sub_id(part.name),
            objective=objective,
            kind="coding",
            scope=list(part.scope),
            acceptance=list(part.acceptance),
            risk=spec.risk,
            provider=part.provider or spec.provider,
            max_attempts=spec.max_attempts,
            max_turns=spec.max_turns,
            timeout_minutes=spec.timeout_minutes,
            allow_paid=spec.allow_paid,
            require_review=False,  # the workspace reviews all repositories together
            tags=sorted(set(spec.tags) | {f"workspace:{spec.id}"}),
            branch=spec.branch,
            idempotency_key=f"{spec.idempotency_key}-{part.name}",
        )

    def _run_parts(self, spec: MultiSpec) -> Outcome | None:
        """Bring every part to a verified state, in order. Returns an Outcome only when it has to stop."""
        earlier: list[str] = []
        for part in spec.repos:
            sid = spec.sub_id(part.name)
            row = self.ledger.task(sid)
            runner = self._runner(part.name)
            if row is None:
                out = runner.run(self._sub_spec(spec, part, earlier))
            elif row["status"] in DONE_STATES:
                out = Outcome(sid, row["status"])
            else:
                out = runner.resume(sid)
            if out.status not in DONE_STATES:
                self.ledger.update_task(spec.id, status=out.status)
                return Outcome(spec.id, out.status, f"stopped at repository '{part.name}': {out.detail}")
            earlier += [h["body"] for h in self._handoffs(sid)][-1:]
        return None

    def _drive(self, spec: MultiSpec) -> Outcome:
        led, tid = self.ledger, spec.id
        led.update_task(tid, status="running")
        steps = led.steps(tid)
        rounds_used = sum(1 for s in steps if s["name"] in ("integration", "cross-review") and s["status"] == "failed")
        while True:
            if C.requested(self.config.state_dir, tid):
                led.update_task(tid, status="cancelled")
                return Outcome(tid, "cancelled", f"cancelled; `agentforge workspace resume {tid}` continues it.")
            stop = self._run_parts(spec)
            if stop is not None:
                return stop
            round_no = rounds_used + 1
            ok, report, results = self._integration(spec, round_no)
            if not ok:
                feedback = "The cross-repository integration checks failed:\n" + report
                targets = [r.name for r in spec.repos]
            else:
                verdict, issues = self._cross_review(spec, round_no) if spec.require_review else ("approve", "")
                if verdict == "approve":
                    return self._finish(spec, results, "approved" if spec.require_review else None)
                if verdict == "unavailable":
                    led.update_task(tid, status="needs_review")
                    return Outcome(tid, "needs_review", issues)
                feedback = "An independent reviewer read the combined diff and requested changes:\n" + issues
                named = [r.name for r in spec.repos if re.search(rf"\b{re.escape(r.name)}\b", issues)]
                targets = named or [r.name for r in spec.repos]
            rounds_used += 1
            if rounds_used >= spec.max_rounds:
                led.update_task(tid, status="failed")
                return Outcome(tid, "failed", f"no verified result after {spec.max_rounds} rounds. {feedback[:400]}")
            for name in targets:
                out = self._runner(name).revise(spec.sub_id(name), feedback)
                if out.status not in DONE_STATES:
                    led.update_task(tid, status=out.status)
                    return Outcome(tid, out.status, f"stopped while revising '{name}': {out.detail}")

    # ---------------------------------------------------------------- pieces
    def _workspace(self, spec: MultiSpec, repo: str) -> Workspace:
        return Workspace(self.config.repos[repo], spec.sub_id(repo), self.config.state_dir, branch=spec.branch)

    def _handoffs(self, task_id: str):
        return self.ledger.db.execute("SELECT body FROM handoffs WHERE task_id=? ORDER BY ts", (task_id,)).fetchall()

    def _integration(self, spec: MultiSpec, round_no: int):
        sid = self.ledger.start_step(spec.id, "integration", round_no)
        env = {env_name(r.name): str(self._workspace(spec, r.name).path) for r in spec.repos}
        results = [
            G.run_command(f"integration-{i + 1}", cmd, self.config.root, env=env)
            for i, cmd in enumerate(spec.integration)
        ]
        for r in results:
            self.ledger.record_gate(spec.id, sid, r.name, r.command, r.exit_code, r.output, r.seconds)
        failed = [r for r in results if not r.passed]
        report = "\n".join(f"- {r.name} ({r.command}) exit {r.exit_code}:\n{r.output[-1500:]}" for r in failed)
        self.ledger.finish_step(sid, "failed" if failed else "done", detail=report[:8000] or None)
        return not failed, report, results

    def _combined_diff(self, spec: MultiSpec, max_chars: int = 120_000) -> str:
        parts = []
        for r in spec.repos:
            row = self.ledger.task(spec.sub_id(r.name))
            ws = self._workspace(spec, r.name)
            parts.append(
                f"### repository: {r.name}\n{ws.review_diff(row['base_commit'], budget=max_chars // len(spec.repos))}"
            )
        return "\n\n".join(parts)

    def _authors(self, spec: MultiSpec) -> list[str]:
        names = []
        for r in spec.repos:
            for s in self.ledger.steps(spec.sub_id(r.name)):
                if s["name"] == "author" and s["provider"]:
                    names.append(s["provider"])
        return list(dict.fromkeys(names))

    def _cross_review(self, spec: MultiSpec, round_no: int):
        authors = self._authors(spec)
        try:
            reviewer = router.pick("review", spec, self.adapters, self.config, exclude=tuple(authors))
            independent = True
        except router.NoProvider:
            try:
                reviewer, independent = router.pick("review", spec, self.adapters, self.config), False
            except router.NoProvider as exc:
                return "unavailable", f"no reviewer available ({exc}); a human must review branch {spec.branch}"
        parts = "\n".join(f"- {r.name}: {r.objective.strip()[:300]}" for r in spec.repos)
        prompt = "\n\n".join(
            [
                "You are an independent code reviewer. You did not write this change. Do not edit files.",
                f"One change spans several repositories.\nOverall objective:\n{spec.objective.strip()}",
                f"Parts:\n{parts}",
                "Each repository already passes its own acceptance commands"
                + (" and the cross-repository integration checks." if spec.integration else "."),
                f"Combined diff:\n{self._combined_diff(spec)}",
                "Check that the repositories agree with each other (APIs, schemas, versions, names), and check "
                "correctness, scope, security and missing tests. Ignore style nits. Name the repository for each "
                'issue. Finish with one line of JSON only: {"verdict": "approve"} or '
                '{"verdict": "changes", "issues": ["<repo>: ...", "..."]}.',
            ]
        )
        res, sid = self._runner(spec.repos[0].name)._call(
            spec, "cross-review", round_no, reviewer, prompt, self.config.root, read_only=True
        )
        if not res.ok:
            self.ledger.finish_step(sid, "failed", detail=f"reviewer error: {res.error}")
            return "unavailable", f"reviewer {reviewer} failed: {res.error}"
        verdict, issues = parse_verdict(res.text)
        note = "" if independent else " (same provider as an author, fresh read-only session)"
        self.ledger.finish_step(
            sid,
            "done" if verdict == "approve" else "failed",
            session_id=res.session_id,
            detail=(issues or verdict) + note,
        )
        return verdict, issues

    def _finish(self, spec: MultiSpec, results, review) -> Outcome:
        files = []
        for r in spec.repos:
            row = self.ledger.task(spec.sub_id(r.name))
            files += [f"{r.name}:{f}" for f in self._workspace(spec, r.name).changed_files(row["base_commit"])]
        body = build_handoff(spec, "verified across repositories, awaiting human merge", files, results, review, "")
        self.ledger.add_handoff(spec.id, None, files, body)
        self.ledger.update_task(spec.id, status="awaiting_approval")
        repos = ", ".join(r.name for r in spec.repos)
        return Outcome(
            spec.id, "awaiting_approval", f"branch {spec.branch} is ready in {repos} for your review and merge"
        )
