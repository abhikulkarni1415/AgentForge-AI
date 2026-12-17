"""Provider routing for `run`, `chat` and multi-repo tasks. Never falls back to a paid provider unless allowed.

Since M5 Batch 1 there is one routing policy: `pick()` asks `routing_policy.route()` (data sharing before
preferences, paid gate, unattended verification, required capabilities, optional M4 history), so `run` and `ask`
decide the same way. `[routing_policy] run_router = "legacy"` restores the M1 configured-order picker.
"""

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


def unified(config) -> bool:
    table = config.table("routing_policy") if hasattr(config, "table") else {}
    return str(table.get("run_router", "unified")).lower() != "legacy"


def pick(
    role: str,
    spec,
    adapters,
    config,
    exclude=(),
    need_edit: bool = False,
    *,
    requires: tuple = (),
    history: dict | None = None,
    explain: list | None = None,
    selection: dict | None = None,
) -> str:
    """The provider for `role`. `explain`, when given, receives the routing explanation lines.

    The project's permission rules ([permissions], see permissions.py) are added as required capabilities, so a
    provider that cannot enforce them is skipped, with either router."""
    from . import permissions as P

    try:
        rules = P.policy(config) if hasattr(config, "table") else dict(P.DEFAULTS)
    except P.PermissionError_ as exc:
        raise NoProvider(str(exc)) from exc
    requires = (*requires, *P.requires(rules, read_only=not need_edit))
    if not unified(config):
        name = _legacy_pick(role, spec, adapters, config, exclude, need_edit, requires)
        if explain is not None:
            explain.append(f"legacy router chose {name}")
        return name
    from .registry import Registry, RegistryError
    from .routing_policy import route

    registry = None
    if selection is not None:
        try:
            registry = Registry.load(config.state_dir)
        except RegistryError as exc:
            raise NoProvider(str(exc)) from exc

    objective = getattr(spec, "objective", "") or ""
    common = dict(
        role=role,
        mode=config.table("routing_policy").get("task_mode", "auto") if selection is not None else "manual",
        registry=registry,
        allow_paid=bool(getattr(spec, "allow_paid", False)),
        from_repository=True,
        need_edit=need_edit,
        exclude=tuple(exclude),
        requires=tuple(requires),
    )
    explicit = getattr(spec, "reviewer", None) if role == "review" else getattr(spec, "provider", None)
    tried: list[str] = []
    if explicit and explicit not in exclude:
        # An explicit choice still follows the existing eligibility and fallback rules.
        d = route(objective, config, adapters, provider=explicit, **common)
        if not d.refused:
            if explain is not None:
                explain.extend(d.explanation)
            if selection is not None:
                selection.update(model=d.model, effort=d.effort, mode=d.mode)
            return d.provider
        tried.append(d.refused)
    d = route(objective, config, adapters, history=history, **common)
    if explain is not None:
        explain.extend(d.explanation)
    if d.refused:
        raise NoProvider("; ".join([*tried, d.refused]))
    if selection is not None:
        selection.update(model=d.model, effort=d.effort, mode=d.mode)
    return d.provider


def _legacy_pick(role: str, spec, adapters, config, exclude=(), need_edit: bool = False, requires=()) -> str:
    from . import capabilities

    candidates = []
    if role != "review" and spec.provider:
        candidates.append(spec.provider)
    elif role == "review" and spec.reviewer:
        candidates.append(spec.reviewer)
    candidates += config.routing.get(role, [])
    for name in dict.fromkeys(candidates):
        if need_edit and not getattr(adapters.get(name), "can_edit", False):
            continue
        if requires and name in adapters and capabilities.missing(adapters[name], requires, config):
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
