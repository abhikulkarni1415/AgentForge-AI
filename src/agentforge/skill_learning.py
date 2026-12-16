"""Skill learning and reusable experience (M4 Phase 8). Extends the M3 skill engine; never auto-activates.

- `effectiveness(store)`: verified success per skill and version (versions are never pooled).
- `compare_versions(store, skill)`: whether a newer version is clearly better or worse than the older one.
- `recurring_patterns(store)`: recurring verified successes (same task class, workflow and retrieval strategy) that
  could become a reusable template or playbook.
- `SkillProposal`: a proposed new skill or skill version. It must carry every field the spec requires (source
  experiences, intended benefit, changed instructions, required permissions, compatibility, validation plan,
  rollback). `check_proposal()` refuses proposals whose sources are not verified ledger experiences, whose
  instructions contain shell commands or injection phrases, or that widen tools without saying so.
- `apply_approved()`: writes the skill into the project's skills folder only for an owner-approved proposal, with
  status `disabled` (the owner enables it with `agentforge skills enable`), and keeps the old file for rollback.

Conversations are never turned into instructions automatically: proposal text is written by a person or a reviewed
generator and always goes through `check_proposal()` and owner approval.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .connectors import INJECTION
from .learnstats import DEFAULT_MIN_SAMPLES, Tally, better
from .skill_engine import _SHELL, SkillEngine, parse_manifest

REQUIRED_FIELDS = (
    "source_experiences",
    "intended_benefit",
    "changed_instructions",
    "required_permissions",
    "compatibility",
    "validation_plan",
    "rollback",
)


@dataclass
class SkillProposal:
    skill: str
    version: str
    source_experiences: list = field(default_factory=list)
    intended_benefit: str = ""
    changed_instructions: str = ""
    required_permissions: list = field(default_factory=list)  # tools the skill needs
    compatibility: str = ""
    validation_plan: str = ""
    rollback: str = ""
    description: str = ""
    triggers: list = field(default_factory=list)
    status: str = "proposed"  # proposed | approved | rejected | applied | rolled_back
    approved_by: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def effectiveness(store, min_samples: int = DEFAULT_MIN_SAMPLES) -> list[dict]:
    groups: dict[tuple, Tally] = {}
    for e in store.eligible():
        if e.skill:
            groups.setdefault((e.skill, e.skill_version or "unknown"), Tally()).add(e)
    return [{"skill": s, "version": v} | t.to_dict(min_samples) for (s, v), t in sorted(groups.items())]


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "0"))


def compare_versions(store, skill: str, min_samples: int = DEFAULT_MIN_SAMPLES) -> dict:
    t: dict[str, Tally] = {}
    for e in store.eligible():
        if e.skill == skill and e.skill_version:
            t.setdefault(e.skill_version, Tally()).add(e)
    vs = sorted(t, key=_ver)
    if len(vs) < 2:
        return {"skill": skill, "verdict": "insufficient evidence", "versions": vs}
    old, new = vs[-2], vs[-1]
    if better(t[new], t[old], min_samples):
        verdict = f"{new} is clearly better than {old}"
    elif better(t[old], t[new], min_samples):
        verdict = f"{new} is clearly worse than {old}: consider rollback"
    else:
        verdict = "no clear difference (or insufficient evidence)"
    return {"skill": skill, "verdict": verdict, "evidence": {v: t[v].to_dict(min_samples) for v in vs}}


def recurring_patterns(store, min_count: int = 3) -> list[dict]:
    groups = defaultdict(list)
    for e in store.eligible():
        if e.outcome == "verified_success":
            groups[(e.task_class, e.workflow, e.retrieval_strategy, e.skill)].append(e.id)
    out = []
    for (tc, wf, rs, sk), ids in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(ids) >= min_count:
            out.append(
                {
                    "task_class": tc,
                    "workflow": wf,
                    "retrieval_strategy": rs,
                    "skill": sk,
                    "count": len(ids),
                    "source_experiences": ids[:20],
                    "suggestion": "reusable template" if sk is None else f"playbook for {sk}",
                }
            )
    return out


def check_proposal(p: SkillProposal, store, engine: SkillEngine | None = None, allow_new_tools: bool = False) -> list:
    errs = [f"missing {f}" for f in REQUIRED_FIELDS if not getattr(p, f)]
    if not re.match(r"^[a-z0-9-]{1,60}$", p.skill or ""):
        errs.append("skill names are lowercase letters, digits and '-'")
    for eid in p.source_experiences:
        try:
            e = store.get(eid)
        except ValueError:
            errs.append(f"unknown source experience {eid}")
            continue
        if e.provenance != "ledger" or e.verification != "verified":
            errs.append(f"source {eid} is not a verified ledger experience")
    meta = [p.skill, p.version, p.description, p.intended_benefit, *p.triggers, *p.required_permissions]
    if any("\n" in str(v) or "\r" in str(v) or "---" in str(v) or ":" in str(v) for v in meta if v):
        errs.append("front-matter fields can't contain newlines, ':' or '---'")
    text = p.changed_instructions or ""
    if text.lstrip().startswith("---"):
        errs.append("instructions can't start with a front-matter block")
    if _SHELL.search(text):
        errs.append("instructions contain shell commands; skills describe steps, they don't run commands")
    if INJECTION.search(text):
        errs.append("instructions contain prompt-injection phrases")
    if engine is not None and p.skill in engine.skills:
        cur = engine.skills[p.skill]
        extra = sorted(set(p.required_permissions) - set(cur.tools))
        if extra and not allow_new_tools:
            errs.append(f"widens tools {extra}: needs a separate owner decision (allow_new_tools)")
        if _ver(p.version) <= _ver(cur.version):
            errs.append(f"version {p.version} must be newer than {cur.version}")
    return errs


def manifest_text(p: SkillProposal) -> str:
    def one(v) -> str:
        v = str(v)
        if any(c in v for c in "\r\n:") or "---" in v:
            raise ValueError("front-matter values can't contain newlines, ':' or '---'")
        return v

    tools = ", ".join(one(x) for x in p.required_permissions) or "read"
    trig = ", ".join(one(x) for x in p.triggers)
    desc = one(p.description or p.intended_benefit)
    body = p.changed_instructions
    if body.lstrip().startswith("---"):
        raise ValueError("instructions can't start with a front-matter block")
    return (
        f"---\nname: {one(p.skill)}\nversion: {one(p.version)}\ndescription: {desc}\n"
        f"status: disabled\ntools: {tools}\n" + (f"triggers: {trig}\n" if trig else "") + f"---\n{body}\n"
    )


def apply_approved(p: SkillProposal, state_dir: Path, actor: str) -> dict:
    """Write an owner-approved proposal as a disabled project skill; keep the previous file for rollback."""
    if actor != "owner" or p.approved_by != "owner" or p.status != "approved":
        raise PermissionError("only an owner-approved proposal can be applied, by the owner")
    dest = Path(state_dir) / "skills" / p.skill / "SKILL.md"
    backup = None
    if dest.exists():
        backup = dest.with_name(f"SKILL.md.bak-{int(time.time())}")
        backup.write_text(dest.read_text(encoding="utf-8"), encoding="utf-8")
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = manifest_text(p)
    if parse_manifest(text, p.skill).status != "disabled":  # must parse with the M3 engine, and stay disabled
        raise ValueError("the generated manifest would not be disabled")
    dest.write_text(text, encoding="utf-8")
    p.status = "applied"
    return {"path": str(dest), "backup": str(backup) if backup else None, "status": "disabled until owner enables"}


def rollback(skill: str, state_dir: Path, actor: str) -> dict:
    if actor != "owner":
        raise PermissionError("only the owner can roll back a skill")
    d = Path(state_dir) / "skills" / skill
    baks = sorted(d.glob("SKILL.md.bak-*"))
    if not baks:
        dest = d / "SKILL.md"
        if dest.exists():
            dest.unlink()
            return {"restored": None, "removed": str(dest)}
        raise FileNotFoundError(f"nothing to roll back for {skill}")
    (d / "SKILL.md").write_text(baks[-1].read_text(encoding="utf-8"), encoding="utf-8")
    baks[-1].unlink()
    return {"restored": str(d / "SKILL.md")}
