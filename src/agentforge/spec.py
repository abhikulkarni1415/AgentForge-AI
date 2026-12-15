"""TaskSpec: the typed contract for one unit of work."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

KINDS = ("coding", "review", "research", "summaries")
RISKS = ("low", "medium", "high")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,99}$")


class SpecError(ValueError):
    pass


@dataclass
class TaskSpec:
    id: str
    objective: str
    kind: str = "coding"
    scope: list[str] = field(default_factory=lambda: ["**"])
    acceptance: list[str] = field(default_factory=list)
    risk: str = "low"
    provider: str | None = None
    reviewer: str | None = None
    max_attempts: int = 2
    max_turns: int | None = None
    timeout_minutes: int | None = None
    allow_paid: bool = False
    require_review: bool = True
    tags: list[str] = field(default_factory=list)
    branch: str | None = None
    idempotency_key: str = ""

    def __post_init__(self) -> None:
        if not _ID.match(self.id or ""):
            raise SpecError("id must be 1-100 chars of lowercase letters, digits and hyphens")
        if not (self.objective or "").strip():
            raise SpecError("objective is required")
        if self.kind not in KINDS:
            raise SpecError(f"kind must be one of {KINDS}")
        if self.risk not in RISKS:
            raise SpecError(f"risk must be one of {RISKS}")
        if self.kind == "coding" and not self.acceptance:
            raise SpecError("coding tasks need at least one acceptance command")
        if not self.scope:
            raise SpecError("scope must list at least one path pattern")
        if not 1 <= self.max_attempts <= 5:
            raise SpecError("max_attempts must be between 1 and 5")
        if self.risk == "high":
            self.require_review = True
        if not self.idempotency_key:
            body = json.dumps({k: v for k, v in asdict(self).items() if k != "idempotency_key"}, sort_keys=True)
            self.idempotency_key = hashlib.sha256(body.encode()).hexdigest()[:16]

    @classmethod
    def from_dict(cls, data: dict) -> "TaskSpec":
        known = {f for f in cls.__dataclass_fields__}
        unknown = set(data) - known
        if unknown:
            raise SpecError(f"unknown fields: {sorted(unknown)}")
        return cls(**data)

    @classmethod
    def load(cls, path: str | Path) -> "TaskSpec":
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
        return cls.from_dict(data.get("task", data))

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)
