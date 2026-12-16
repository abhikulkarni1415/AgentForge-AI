"""Rule-based provider routing. Never falls back to a paid provider unless the task allows it."""

from __future__ import annotations


class NoProvider(RuntimeError):
    pass


def eligible(name, adapters, config, spec, exclude=()) -> bool:
    pc = config.providers.get(name)
    ad = adapters.get(name)
    if pc is None or ad is None or not pc.enabled or name in exclude:
        return False
    if (pc.paid or ad.paid) and not spec.allow_paid:
        return False
    return ad.available()


def pick(role: str, spec, adapters, config, exclude=(), need_edit: bool = False) -> str:
    candidates = []
    if role != "review" and spec.provider:
        candidates.append(spec.provider)
    elif role == "review" and spec.reviewer:
        candidates.append(spec.reviewer)
    candidates += config.routing.get(role, [])
    for name in dict.fromkeys(candidates):
        if need_edit and not getattr(adapters.get(name), "can_edit", False):
            continue
        if eligible(name, adapters, config, spec, exclude):
            return name
    raise NoProvider(f"no eligible provider for role '{role}' (tried {list(dict.fromkeys(candidates))})")


def pick_reviewer(spec, adapters, config, author: str, exclude=()) -> tuple[str, bool]:
    """Prefer a different provider; fall back to the author's provider in a fresh read-only session.
    `exclude` removes providers that may not see this change (the data-sharing rule)."""
    try:
        return pick("review", spec, adapters, config, exclude=(author, *exclude)), True
    except NoProvider:
        return pick("review", spec, adapters, config, exclude=tuple(exclude)), False
