"""Agent registry and capability management (M3 Phase 7). Standard library only.

An agent is a configured execution role (objective, capabilities, tools, providers, budgets, permissions,
contracts), not a running process and not necessarily an extra model call. Deterministic services (index, graph,
impact analysis, gates) are used instead of agents wherever they suffice.

Built-in roles reuse the immutable AgentForge registry IDs (AGT-001..AGT-028, English display names). Twelve roles
are `active` with full definitions; the other sixteen registered IDs are kept as `registered` (known, not
configured) so the original registry is preserved without pretending those roles are implemented.

Project overrides: `.agentforge/agents/<id>.toml` (owner-written configuration). Fields given there replace the
built-in values; an unknown id adds a new role. Enable/disable state is stored in `.agentforge/agents-state.json`.
"""

from __future__ import annotations

import fnmatch
import json
import tomllib
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from .sensitivity import allowed, project_policy

STATUSES = ("active", "inactive", "deprecated", "registered")
REASONING = ("low", "medium", "high")
TOOLS = {"read", "search", "graph", "impact", "edit", "test", "git-read", "git-commit", "web", "connector", "review"}


@dataclass
class AgentDefinition:
    id: str
    role: str
    agt_id: str | None = None
    objective: str = ""
    capabilities: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=lambda: ["read", "search"])
    allowed_providers: list[str] = field(default_factory=lambda: ["*"])
    allowed_models: list[str] = field(default_factory=lambda: ["*"])
    reasoning: str = "medium"
    context_budget: int = 8000
    resource_budget: dict = field(default_factory=lambda: {"max_calls": 3, "max_minutes": 30})
    data_scope: list[str] = field(default_factory=lambda: ["project"])
    read: bool = True
    write: list[str] = field(default_factory=list)  # path patterns it may modify; empty = read-only
    inputs: list[str] = field(default_factory=lambda: ["objective"])
    outputs: list[str] = field(default_factory=lambda: ["handoff"])
    validation: list[str] = field(default_factory=list)
    escalation: list[str] = field(default_factory=lambda: ["owner"])
    version: str = "1.0.0"
    status: str = "active"

    def errors(self) -> list[str]:
        out = []
        if not self.id or not self.id.replace("-", "").isalnum():
            out.append(f"bad agent id {self.id!r}")
        if self.status not in STATUSES:
            out.append(f"{self.id}: unknown status {self.status!r}")
        if self.reasoning not in REASONING:
            out.append(f"{self.id}: reasoning must be one of {REASONING}")
        bad = [t for t in self.allowed_tools if t not in TOOLS]
        if bad:
            out.append(f"{self.id}: unknown tools {bad}")
        if self.write and "edit" not in self.allowed_tools:
            out.append(f"{self.id}: write paths need the 'edit' tool")
        if self.context_budget <= 0 or int(self.resource_budget.get("max_calls", 0)) < 0:
            out.append(f"{self.id}: budgets must be positive")
        if self.status == "active" and not (self.objective and self.capabilities):
            out.append(f"{self.id}: an active agent needs an objective and capabilities")
        return out

    def may_use(self, tool: str) -> bool:
        return tool in self.allowed_tools

    def may_write(self, path: str) -> bool:
        return any(fnmatch.fnmatch(path, p) for p in self.write)

    def may_use_provider(self, provider: str, model: str | None = None) -> bool:
        ok = "*" in self.allowed_providers or provider in self.allowed_providers
        return ok and (model is None or "*" in self.allowed_models or model in self.allowed_models)


def _a(id_, role, agt, objective, caps, tools, **kw) -> AgentDefinition:
    return AgentDefinition(id_, role, agt, objective, caps, tools, **kw)


BUILTIN = [
    _a("orchestrator", "Orchestrator", "AGT-014", "Plan the task, pick skills, workflows and agents; never edit code.",
       ["planning", "routing", "delegation"], ["read", "search", "graph", "impact"], reasoning="high",
       outputs=["plan", "handoff"], escalation=["owner"]),
    _a("research", "Research Agent", "AGT-016", "Collect and cite evidence from approved sources.",
       ["research", "summarize"], ["read", "search", "graph", "web", "connector"], outputs=["report"],
       validation=["every claim cites a source"]),
    _a("architect", "Architect Agent", "AGT-002", "Design changes and contracts; assess impact before code changes.",
       ["architecture", "impact", "design"], ["read", "search", "graph", "impact"], reasoning="high",
       outputs=["design", "handoff"]),
    _a("developer", "Developer Agent", "AGT-005", "Implement scoped changes inside the task worktree with tests.",
       ["coding", "bugfix", "tests"], ["read", "search", "graph", "impact", "edit", "test", "git-read"],
       write=["**"], validation=["gates pass", "scope respected"], outputs=["diff", "handoff"]),
    _a("reviewer", "Independent Reviewer", "AGT-021", "Review another agent's change; never review its own work.",
       ["review"], ["read", "search", "graph", "impact", "review", "git-read"], reasoning="high",
       outputs=["verdict"], validation=["verdict is approve or request_changes"]),
    _a("qa", "QA Agent", "AGT-006", "Select and write tests; run the gates.",
       ["tests", "qa"], ["read", "search", "graph", "impact", "edit", "test"], write=["tests/**", "**/test_*"],
       outputs=["test_results"]),
    _a("security", "Security Agent", "AGT-011", "Audit for vulnerabilities, secrets and permission problems.",
       ["security", "review"], ["read", "search", "graph", "impact", "review"], reasoning="high",
       outputs=["findings"], validation=["findings cite file and line"]),
    _a("devops", "DevOps Agent", "AGT-008", "Prepare build and deployment changes; never deploy without approval.",
       ["devops", "ci"], ["read", "search", "edit", "test"], write=[".github/**", "Dockerfile", "*.yml", "*.yaml"],
       escalation=["owner: any deployment"]),
    _a("knowledge", "Knowledge Manager", None, "Keep the graph and memory fresh, deduplicated and verified.",
       ["knowledge", "lifecycle"], ["read", "search", "graph"], outputs=["lifecycle_report"]),
    _a("optimization", "Optimization Agent", "AGT-017", "Find performance and resource problems with measurements.",
       ["performance", "optimization"], ["read", "search", "graph", "test"], outputs=["findings"],
       validation=["numbers are measured, not estimated"]),
    _a("documentation", "Documentation Agent", "AGT-018", "Write and update documentation from verified facts.",
       ["documentation"], ["read", "search", "graph", "edit"], write=["docs/**", "*.md"], outputs=["docs"]),
    _a("analyst", "Business Analyst", "AGT-009", "Turn requests into requirements, rules and acceptance criteria.",
       ["requirements", "estimation"], ["read", "search", "graph"], outputs=["requirements"]),
]  # fmt: skip
_REGISTERED = {
    "AGT-001": "Chief AI Architect", "AGT-003": "Senior Backend Developer", "AGT-004": "Senior Frontend Developer",
    "AGT-007": "UI/UX Designer", "AGT-010": "Product Manager", "AGT-012": "Database Architect",
    "AGT-013": "Git & Release Manager", "AGT-015": "Integration Engineer", "AGT-019": "Change Management Analyst",
    "AGT-020": "Project Coordinator", "AGT-022": "AI Strategy & Critical Thinking Advisor",
    "AGT-023": "Senior Business Logic Engineer", "AGT-024": "Business Logic Validation Specialist",
    "AGT-025": "Senior AI Integration & Automation Engineer",
    "AGT-026": "Senior Security & Penetration Testing Engineer",
    "AGT-027": "System Reliability & Disaster Recovery Engineer",
}  # fmt: skip
for _agt, _name in _REGISTERED.items():
    BUILTIN.append(AgentDefinition(_agt.lower(), _name, _agt, status="registered", allowed_tools=["read"]))


class AgentError(ValueError):
    pass


class AgentRegistry:
    def __init__(self, agents: list[AgentDefinition], state_path: Path | None = None):
        self.state_path = state_path
        self.agents = {a.id: a for a in agents}
        state = {}
        if state_path and state_path.exists():
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
        for aid, st in state.items():
            if aid in self.agents and st in STATUSES:
                self.agents[aid] = replace(self.agents[aid], status=st)

    @classmethod
    def load(cls, state_dir: Path, extra: list[AgentDefinition] = ()) -> "AgentRegistry":
        agents = {a.id: a for a in BUILTIN}
        for a in extra:
            agents[a.id] = a
        names = {f.name for f in fields(AgentDefinition)}
        for f in sorted((Path(state_dir) / "agents").glob("*.toml")):
            try:
                data = tomllib.loads(f.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError) as exc:
                raise AgentError(f"{f.name}: {exc}") from exc
            data = {k: v for k, v in data.items() if k in names}
            aid = data.get("id") or f.stem
            base = agents.get(aid)
            agents[aid] = replace(base, **data) if base else AgentDefinition(**{"role": aid, **data, "id": aid})
        return cls(list(agents.values()), Path(state_dir) / "agents-state.json")

    def validate(self) -> list[str]:
        return [e for a in self.agents.values() for e in a.errors()]

    def get(self, aid: str) -> AgentDefinition:
        if aid not in self.agents:
            raise AgentError(f"unknown agent {aid!r}")
        return self.agents[aid]

    def active(self) -> list[AgentDefinition]:
        return [a for a in self.agents.values() if a.status == "active"]

    def set_status(self, aid: str, status: str) -> None:
        if status not in STATUSES:
            raise AgentError(f"unknown status {status!r}")
        a = self.get(aid)
        errs = replace(a, status=status).errors()
        if status == "active" and errs:
            raise AgentError(f"{aid} cannot be activated: {errs}")
        self.agents[aid] = replace(a, status=status)
        if self.state_path:
            state = {}
            if self.state_path.exists():
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
            state[aid] = status
            self.state_path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")

    def select(self, capabilities: list[str], limit: int = 3) -> list[AgentDefinition]:
        """Active agents covering the most requested capabilities (fewest agents first, no 'invoke everyone')."""
        want = set(capabilities)
        scored = [(len(want & set(a.capabilities)), a) for a in self.active()]
        scored = [(s, a) for s, a in scored if s]
        scored.sort(key=lambda x: (-x[0], len(x[1].capabilities), x[1].id))
        out, covered = [], set()
        for _, a in scored:
            if set(a.capabilities) & (want - covered):
                out.append(a)
                covered |= set(a.capabilities)
            if covered >= want or len(out) >= limit:
                break
        return out

    def for_request(self, provider: str, model: str | None, capabilities: list[str]) -> AgentDefinition | None:
        """Pick an active role which permits the destination of this request."""
        eligible = AgentRegistry([a for a in self.active() if a.may_use_provider(provider, model)])
        choices = eligible.select(capabilities, limit=1) or eligible.select(["research", "summarize"], limit=1)
        return choices[0] if choices else None

    def check_data(self, aid: str, provider_class: str, level: str, config=None) -> tuple[bool, str]:
        """The data-sharing rule (2A.3) applies to every agent: an agent never widens it."""
        policy = project_policy(config) if config is not None else {}
        return allowed(level, provider_class, policy)

    def describe(self) -> list[dict]:
        return [asdict(a) for a in sorted(self.agents.values(), key=lambda a: (a.status != "active", a.id))]
