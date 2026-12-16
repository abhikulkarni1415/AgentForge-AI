"""Explainability and human governance (M4 Phase 14).

Owner controls live in `<state>/m4/controls.json` (per project; the state folder is project-local):
- `learning`: record and use experience at all (default: follows `[m4] enabled`);
- `frozen`: no policy changes (mirrors the policy registry freeze);
- `disabled_modules`: adaptive modules switched off individually (routing, retrieval, workflow, skills,
  failure, evolution, experiments, capabilities, schedule).

Only the `owner` actor can change controls. Learning never turns itself on, and nothing learned writes to the
controls or to owner preferences.

`Recommendation` is the one shape every adaptive suggestion is explained in: what, why, supporting experience,
uncertainty, previous and proposed policy, expected impact, required approvals and alternatives.

Learning-input safety: `trusted_input()` says whether a piece of feedback or a preference may be learned from.
Untrusted tool, connector or model output, and a single isolated request, are never learned as preferences.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

MODULES = (
    "routing",
    "retrieval",
    "workflow",
    "skills",
    "failure",
    "evolution",
    "experiments",
    "capabilities",
    "schedule",
)
TRUSTED_SOURCES = ("owner", "user")
UNTRUSTED_SOURCES = ("tool", "connector", "model", "web", "file", "scheduler")


class GovernanceError(PermissionError):
    pass


@dataclass
class Recommendation:
    what: str
    why: str
    supporting_experience: list = field(default_factory=list)
    uncertainty: str = ""
    previous_policy: str | None = None
    proposed_policy: str | None = None
    expected_impact: str = ""
    required_approvals: list = field(default_factory=list)
    alternatives: list = field(default_factory=list)
    applied: bool = False
    module: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def render(self) -> str:
        lines = [f"Recommendation ({self.module}): {self.what}", f"  why: {self.why}"]
        if self.supporting_experience:
            lines.append(f"  evidence: {len(self.supporting_experience)} experiences, e.g. "
                         + ", ".join(map(str, self.supporting_experience[:3])))  # fmt: skip
        for k in ("uncertainty", "previous_policy", "proposed_policy", "expected_impact"):
            v = getattr(self, k)
            if v:
                lines.append(f"  {k.replace('_', ' ')}: {v}")
        if self.required_approvals:
            lines.append("  approvals: " + ", ".join(self.required_approvals))
        if self.alternatives:
            lines.append("  alternatives: " + "; ".join(map(str, self.alternatives)))
        lines.append("  applied: " + ("yes (active owner-approved policy)" if self.applied else "no (shadow)"))
        return "\n".join(lines)


def _path(config) -> Path:
    return config.state_dir / "m4" / "controls.json"


def controls(config) -> dict:
    t = config.table("m4") if hasattr(config, "table") else {}
    base = {"learning": bool(t.get("enabled", False)), "frozen": False, "disabled_modules": []}
    for m in MODULES:
        if t.get(m) is False:
            base["disabled_modules"].append(m)
    p = _path(config)
    if p.exists():
        try:
            saved = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                raise ValueError("controls must be an object")
        except (OSError, ValueError):
            base["learning"] = False  # a corrupted control file fails safe
            return base
        cfg_off = set(base["disabled_modules"])
        base |= {k: v for k, v in saved.items() if k in ("learning", "frozen", "disabled_modules")}
        base["learning"] = bool(base["learning"])
        base["disabled_modules"] = sorted(cfg_off | set(saved.get("disabled_modules") or []))
    return base


def set_control(config, actor: str, *, learning: bool | None = None, frozen: bool | None = None,
                module: str | None = None, module_on: bool | None = None) -> dict:  # fmt: skip
    if actor != "owner":
        raise GovernanceError(f"only the owner can change learning controls (actor {actor!r})")
    c = controls(config)
    if learning is not None:
        c["learning"] = bool(learning)
    if frozen is not None:
        c["frozen"] = bool(frozen)
    if module is not None:
        if module not in MODULES:
            raise GovernanceError(f"module must be one of {', '.join(MODULES)}")
        dis = set(c["disabled_modules"])
        (dis.discard if module_on else dis.add)(module)
        c["disabled_modules"] = sorted(dis)
    p = _path(config)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)
    return c


def module_on(config, module: str) -> bool:
    c = controls(config)
    return bool(c["learning"]) and module not in c["disabled_modules"]


def trusted_input(source: str, occurrences: int = 1, explicit: bool = False) -> tuple[bool, str]:
    """May this input shape learning? Preferences need an explicit owner statement; feedback a trusted actor."""
    if source in UNTRUSTED_SOURCES or source not in TRUSTED_SOURCES:
        return False, f"{source} output is untrusted data, not feedback"
    if not explicit and occurrences < 2:
        return False, "a single request is not a preference; ask the owner to set it explicitly"
    return True, "trusted"
