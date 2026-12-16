"""Capability IDs and the provider capability registry (M5 Batch 1).

Every adapter already declares what it can do in its contract (`adapters/contract.py`, fields such as `resume` or
`streaming`). This module gives those declarations stable capability IDs (`session.resume`, `chat.stream`, ...) so
routing can ask one question: does this provider have every capability the operation needs? A provider that
lacks a required capability is never chosen; nothing is emulated silently.

Only documented mechanisms are recorded: the IDs come from the adapter's own contract, plus `edit.workspace` from
the adapter's `can_edit`. Nothing here calls a provider.
"""

from __future__ import annotations

from .adapters.contract import EXPERIMENTAL, SUPPORTED, UNSUPPORTED, UNVERIFIED

# contract field -> capability ID
FIELD_IDS = {
    "streaming": "chat.stream",
    "resume": "session.resume",
    "model_selection": "model.select",
    "model_discovery": "model.discovery",
    "reasoning": "reasoning.effort",
    "usage": "usage.report",
    "context_limit": "context.window_report",
    "cancellation": "run.cancel",
    "unattended": "run.unattended",
    "persistent": "session.persistent",
    "quota": "quota.report",
    "auth": "auth.cli_or_key",
    "tools": "tools.read_only",
}
EDIT = "edit.workspace"
PERMISSION_IDS = ("tools.deny_web", "tools.deny_mcp", "exec.command.sandboxed")
FEATURE_IDS = ("input.image", "output.json_schema", "session.fork", "budget.max_usd", "tools.web_search")
KNOWN = tuple(sorted({*FIELD_IDS.values(), EDIT, *PERMISSION_IDS, *FEATURE_IDS}))


def feature_requires(req) -> tuple:
    """Capability IDs a run request needs for the features it asks for."""
    out = []
    if req.images:
        out.append("input.image")
    if req.json_schema:
        out.append("output.json_schema")
    if req.fork_session:
        out.append("session.fork")
    if req.max_budget_usd is not None:
        out.append("budget.max_usd")
    if req.web_search:
        out.append("tools.web_search")
    return tuple(out)


def provider_capabilities(adapter) -> dict[str, dict]:
    """{capability id: {"status", "note"?, "values"?}} for one adapter, from its declared contract."""
    declared = adapter.declared() if hasattr(adapter, "declared") else {}
    out: dict[str, dict] = {}
    for field_name, cap_id in FIELD_IDS.items():
        cap = declared.get(field_name)
        out[cap_id] = cap.to_dict() if cap is not None else {"status": UNVERIFIED}
    perms = adapter.permission_support() if hasattr(adapter, "permission_support") else {}
    for cap_id in PERMISSION_IDS:
        cap = perms.get(cap_id)
        out[cap_id] = cap.to_dict() if cap is not None else {"status": UNVERIFIED}
    feats = adapter.feature_support() if hasattr(adapter, "feature_support") else {}
    for cap_id in FEATURE_IDS:
        cap = feats.get(cap_id)
        out[cap_id] = cap.to_dict() if cap is not None else {"status": UNVERIFIED}
    can_edit = bool(getattr(adapter, "can_edit", False))
    out[EDIT] = {"status": SUPPORTED if can_edit else UNSUPPORTED, "note": "edits files in the task worktree"}
    return out


def allowed_unverified(config) -> set[str]:
    """Capability IDs the project accepts at status `unverified` ([capabilities] allow_unverified = [...])."""
    table = config.table("capabilities") if hasattr(config, "table") else {}
    return {str(x) for x in table.get("allow_unverified", [])}


def missing(adapter, requires, config=None) -> list[str]:
    """The required capability IDs this adapter does not provide (empty list: it qualifies).

    `supported` and `experimental` qualify; `unverified` qualifies only when the project allows it for that ID;
    `unsupported` never does. Unknown IDs never qualify: a typo must not route anywhere.
    """
    if not requires:
        return []
    caps = provider_capabilities(adapter)
    ok_unverified = allowed_unverified(config) if config is not None else set()
    out = []
    for cap_id in dict.fromkeys(requires):
        st = caps.get(cap_id, {}).get("status")
        if st in (SUPPORTED, EXPERIMENTAL) or (st == UNVERIFIED and cap_id in ok_unverified):
            continue
        out.append(cap_id)
    return out


def registry(config, adapters) -> list[dict]:
    """One row per configured provider: name, type, enabled, paid and its capabilities (no provider call)."""
    rows = []
    for name, ad in adapters.items():
        pc = config.providers.get(name)
        rows.append(
            {
                "name": name,
                "type": (pc.extra.get("type", name) if pc else name),
                "enabled": bool(pc and pc.enabled),
                "paid": bool((pc and pc.paid) or getattr(ad, "paid", False)),
                "capabilities": provider_capabilities(ad),
            }
        )
    return rows


def text(rows: list[dict]) -> str:
    lines = []
    for r in rows:
        flags = ", ".join(x for x in ("enabled" if r["enabled"] else "off", "paid" if r["paid"] else "") if x)
        lines.append(f"{r['name']} ({r['type']}, {flags})")
        for cap_id, cap in sorted(r["capabilities"].items()):
            lines.append(f"  {cap_id:<24} {cap['status']:<12} {cap.get('note', '')}".rstrip())
    return "\n".join(lines)
