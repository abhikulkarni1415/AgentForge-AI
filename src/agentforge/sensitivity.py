"""Data sensitivity classification and the data-sharing rule (spec 2A.3). Deterministic, no model calls.

Levels, lowest to highest: `public` < `code` < `secret`.

- `secret`: text that matches a secret pattern from the M1 secret-scan gate. Never leaves for any provider class
  other than the owner's subscriptions, and never for `third_party` even when the project allows code there.
- `code`: source code, diffs, file paths, or any content the caller marks as coming from the repository.
- `public`: none of the above.

Data classes allowed per level by default:

| level  | subscription | local | third_party | paid_api |
|--------|--------------|-------|-------------|----------|
| public | yes          | yes   | yes         | yes      |
| code   | yes          | yes   | project opt-in (`allow_third_party_code`) | project opt-in (`allow_paid_code`) |
| secret | yes          | yes   | never       | never    |

`paid_api` additionally always needs `allow_paid` on the task (M1 rule). `unknown` data classes get only public text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .console import _CODE_HINT
from .gates import SECRET_PATTERNS

LEVELS = ("public", "code", "secret")

_DIFF = re.compile(r"^(?:diff --git|@@ |\+\+\+ |--- )", re.MULTILINE)
_FENCE = re.compile(r"```")


@dataclass(frozen=True)
class Sensitivity:
    level: str
    reasons: tuple = ()


def classify(text: str, from_repository: bool = False) -> Sensitivity:
    text = text or ""
    hits = sorted({label for label, pat in SECRET_PATTERNS if pat.search(text)})
    if hits:
        return Sensitivity("secret", tuple(f"secret pattern: {h}" for h in hits))
    reasons = []
    if from_repository:
        reasons.append("content comes from the repository")
    if _DIFF.search(text):
        reasons.append("contains a diff")
    if _FENCE.search(text):
        reasons.append("contains a code block")
    if not reasons and _CODE_HINT.search(text) and len(text) > 200:
        reasons.append("long text with code or file references")
    return Sensitivity("code", tuple(reasons)) if reasons else Sensitivity("public")


def project_policy(config) -> dict:
    """`[data_sharing]` in .agentforge/config.toml; absent keys are False (the safe default)."""
    raw = getattr(config, "data_sharing", None) or {}
    return {
        "allow_third_party_code": bool(raw.get("allow_third_party_code", False)),
        "allow_paid_code": bool(raw.get("allow_paid_code", False)),
    }


def allowed(level: str, data_class: str, policy: dict) -> tuple[bool, str]:
    """Whether content of `level` may go to a provider of `data_class`, and why not."""
    if level not in LEVELS:
        return False, f"unknown sensitivity level {level!r}"
    if data_class in ("subscription", "local"):
        return True, ""
    if level == "public":
        return True, ""
    if level == "secret":
        return False, f"possible secrets may not be sent to a {data_class} provider"
    if data_class == "third_party" and policy.get("allow_third_party_code"):
        return True, ""
    if data_class == "paid_api" and policy.get("allow_paid_code"):
        return True, ""
    return False, f"source code may not be sent to a {data_class} provider unless the project allows it"


def redact(text: str | None, limit: int = 500) -> str | None:
    """Replace anything that matches a secret pattern and bound the length (for ledger details and errors)."""
    if text is None:
        return None
    out = str(text)
    for label, pat in SECRET_PATTERNS:
        out = pat.sub(f"[redacted {label}]", out)
    return out[:limit]
