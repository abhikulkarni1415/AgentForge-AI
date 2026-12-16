"""Minimal task-specific skill loading (M2 Phase 10). Not a marketplace: a folder of small instruction files.

Contract (stable for M3): a skill is a folder `.agentforge/skills/<name>/` with `SKILL.md`:

    ---
    name: python-tests
    description: How this project runs and writes tests
    triggers: test, pytest, failing
    paths: tests/*, *_test.py
    ---
    <instructions>

A skill loads only when a trigger word appears in the request or a touched path matches `paths`. Loaded skills are
bounded (`max_chars` each, `max_skills` total). Skill text is project-owned instruction text: it is loaded as
instructions only from the project's own skills folder, never from memory, caches or model output.

Connectors (future): an object with `name`, `describe() -> dict` and `fetch(query) -> list[dict]`, registered in
`[connectors]`; none ship in M2.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Skill:
    name: str
    description: str
    body: str
    triggers: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)


def parse_skill(text: str, fallback_name: str) -> Skill:
    meta, body = {}, text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if k.strip():
                meta[k.strip().lower()] = v.strip()
        body = m.group(2)

    def split(v):
        return [x.strip() for x in (v or "").split(",") if x.strip()]

    return Skill(
        name=meta.get("name") or fallback_name,
        description=meta.get("description", ""),
        body=body.strip(),
        triggers=[t.lower() for t in split(meta.get("triggers"))],
        paths=split(meta.get("paths")),
    )


def discover(state_dir: Path) -> list[Skill]:
    root = Path(state_dir) / "skills"
    out = []
    for f in sorted(root.glob("*/SKILL.md")):
        try:
            out.append(parse_skill(f.read_text(encoding="utf-8"), f.parent.name))
        except OSError:
            continue
    return out


def select(skills: list[Skill], request: str, paths=(), max_skills: int = 3) -> list[Skill]:
    words = set(re.findall(r"[a-z0-9_+-]+", request.lower()))
    scored = []
    for s in skills:
        score = sum(1 for t in s.triggers if t in words or (" " in t and t in request.lower()))
        score += sum(2 for p in paths for pat in s.paths if fnmatch.fnmatch(p, pat))
        if score:
            scored.append((score, s.name, s))
    return [s for _, _, s in sorted(scored, key=lambda x: (-x[0], x[1]))[:max_skills]]


def render(selected: list[Skill], max_chars: int = 1500) -> str:
    parts = []
    for s in selected:
        body = s.body if len(s.body) <= max_chars else s.body[:max_chars] + "\n[skill truncated]"
        parts.append(f"Skill {s.name}: {s.description}\n{body}")
    return "\n\n".join(parts)
