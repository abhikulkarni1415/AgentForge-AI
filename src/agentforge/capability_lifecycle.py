"""Capability discovery and lifecycle management (M4 Phase 12) over the existing registries.

Inventory sources (all existing M2/M3 registries; discovery uses only their official interfaces):
- models: `registry.Registry` (filled by `agentforge models refresh`, which asks each official CLI/API);
- skills: `skill_engine.SkillEngine`; agents: `agents.AgentRegistry`; connectors: `connectors.ConnectorHub`;
- plugins: `plugins.BUILTIN` checked with `plugins.validate_plugin`.

`scan()` takes a snapshot; `diff()` compares it with the last accepted baseline and returns change records
(added, removed, version change, permission change, deprecation, health change). Each change says whether it needs
explicit owner approval: new permissions, a major version change, paid billing, or a new external integration.

Nothing is installed, downloaded or executed here. `activate()`, `retire()` and `rollback()` only flip state in the
existing registries, and only for the `owner` actor. `accept()` moves the baseline forward after review.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

KINDS = ("model", "skill", "agent", "connector", "plugin")


class CapabilityError(ValueError):
    pass


def _major(v) -> int | None:
    m = re.match(r"\D*(\d+)", str(v or ""))
    return int(m.group(1)) if m else None


def scan(config) -> dict:
    from .agents import AgentRegistry
    from .connectors import ConnectorHub
    from .plugins import BUILTIN as PLUGINS
    from .plugins import validate_plugin
    from .registry import Registry
    from .skill_engine import SkillEngine

    sd = config.state_dir
    items: dict[str, dict] = {}
    for r in Registry.load(sd).list():
        items[f"model:{r.key}"] = {
            "kind": "model",
            "id": r.key,
            "version": r.resolved_version,
            "status": r.lifecycle if r.enabled or r.lifecycle != "active" else "available",
            "enabled": r.enabled,
            "permissions": [],
            "billing": r.billing_mode,
            "data_class": r.data_class,
            "source": r.source,
        }
    for s in SkillEngine(sd).skills.values():
        items[f"skill:{s.name}"] = {
            "kind": "skill",
            "id": s.name,
            "version": s.version,
            "status": s.status,
            "enabled": s.status == "active",
            "permissions": sorted(s.tools),
            "source": s.origin,
        }
    for a in AgentRegistry.load(sd).agents.values():
        items[f"agent:{a.id}"] = {
            "kind": "agent",
            "id": a.id,
            "version": getattr(a, "version", None),
            "status": a.status,
            "enabled": a.status == "active",
            "permissions": sorted(set(a.allowed_tools) | ({"write"} if a.write else set())),
            "source": "registry",
        }
    try:
        hub = ConnectorHub.from_config(config)
        for c in hub.describe():
            items[f"connector:{c['name']}"] = {
                "kind": "connector",
                "id": c["name"],
                "version": c["version"],
                "status": "enabled" if c["enabled"] else "disabled",
                "enabled": c["enabled"],
                "permissions": sorted(
                    {x["name"] for x in c["capabilities"]} | ({"write"} if c["allow_write"] else set())
                ),
                "source": c["origin"],
            }
    except Exception as exc:  # noqa: BLE001 - a broken connector config must not hide the other registries
        items["connector:*"] = {"kind": "connector", "id": "*", "status": f"error: {type(exc).__name__}"}
    for p in PLUGINS:
        errs = validate_plugin(p, sd)
        items[f"plugin:{p.id}"] = {
            "kind": "plugin",
            "id": p.id,
            "version": p.version,
            "status": "valid" if not errs else "invalid",
            "enabled": not errs,
            "permissions": sorted(p.permissions),
            "source": "builtin",
        }
    return {"taken": time.time(), "items": items}


def _baseline_path(config) -> Path:
    return config.state_dir / "m4" / "capabilities-baseline.json"


def baseline(config) -> dict | None:
    p = _baseline_path(config)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def diff(prev: dict | None, cur: dict) -> list[dict]:
    old, new = (prev or {}).get("items", {}), cur["items"]
    out = []
    for k, it in sorted(new.items()):
        o = old.get(k)
        if o is None:
            out.append(_change("added", k, it, None, approval=bool(prev)))
            continue
        if o.get("version") != it.get("version"):
            major = _major(o.get("version")) != _major(it.get("version"))
            out.append(_change("version_changed", k, it, o, approval=major, note="major" if major else "minor"))
        added = sorted(set(it.get("permissions", [])) - set(o.get("permissions", [])))
        if added:
            out.append(_change("permissions_added", k, it, o, approval=True, note=", ".join(added)))
        if it.get("status") in ("deprecated", "missing", "invalid") and o.get("status") != it.get("status"):
            out.append(_change("deprecated", k, it, o, approval=False, note=it["status"]))
        if it.get("billing") and it.get("billing") != o.get("billing") and "paid" in str(it.get("billing")):
            out.append(_change("billing_changed", k, it, o, approval=True, note=str(it.get("billing"))))
    for k, o in sorted(old.items()):
        if k not in new:
            out.append(_change("removed", k, o, o, approval=False))
    return out


def _change(kind, key, it, old, approval: bool, note: str = "") -> dict:
    return {
        "change": kind,
        "key": key,
        "kind": it.get("kind"),
        "id": it.get("id"),
        "from": {k: old.get(k) for k in ("version", "status", "permissions")} if old else None,
        "to": {k: it.get(k) for k in ("version", "status", "permissions")},
        "needs_owner_approval": approval,
        "note": note,
        "action": "propose" if approval else "inform",
    }


def accept(config, snapshot: dict, actor: str) -> Path:
    if actor != "owner":
        raise CapabilityError("only the owner can accept a capability baseline")
    p = _baseline_path(config)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(snapshot, indent=2, sort_keys=True), encoding="utf-8")
    return p


def _set(config, kind: str, ident: str, on: bool) -> dict:
    from .agents import AgentRegistry
    from .connectors import ConnectorHub
    from .registry import Registry
    from .skill_engine import SkillEngine

    sd = config.state_dir
    if kind == "model":
        prov, _, mid = ident.partition("/")
        reg = Registry.load(sd)
        before = reg.get(prov, mid)
        if before is None:
            raise CapabilityError(f"unknown model {ident}")
        prev = {"enabled": before.enabled, "lifecycle": before.lifecycle}
        reg.set_state(prov, mid, "enable" if on else "deprecate")
        reg.save()
        return prev
    if kind == "skill":
        eng = SkillEngine(sd)
        prev = {"status": eng.skills[ident].status} if ident in eng.skills else {}
        eng.set_status(ident, "active" if on else "deprecated")
        return prev
    if kind == "agent":
        reg = AgentRegistry.load(sd)
        prev = {"status": reg.get(ident).status}
        reg.set_status(ident, "active" if on else "deprecated")
        return prev
    if kind == "connector":
        hub = ConnectorHub.from_config(config)
        prev = {"enabled": hub.reg[ident].enabled} if ident in hub.reg else {}
        hub.set_enabled(ident, on)
        return prev
    raise CapabilityError(f"{kind} capabilities are not switched here (plugins are code; review them)")


def _log(config, rec: dict) -> None:
    p = config.state_dir / "m4" / "capability-changes.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.time(), **rec}, sort_keys=True) + "\n")


def activate(config, kind: str, ident: str, actor: str, approved_change: dict | None = None) -> dict:
    if actor != "owner":
        raise CapabilityError("only the owner can activate a capability")
    prev = _set(config, kind, ident, True)
    _log(config, {"action": "activate", "kind": kind, "id": ident, "previous": prev, "change": approved_change})
    return {"activated": f"{kind}:{ident}", "previous": prev}


def retire(config, kind: str, ident: str, actor: str) -> dict:
    if actor != "owner":
        raise CapabilityError("only the owner can retire a capability")
    prev = _set(config, kind, ident, False)
    _log(config, {"action": "retire", "kind": kind, "id": ident, "previous": prev})
    return {"retired": f"{kind}:{ident}", "previous": prev}


def history(config) -> list[dict]:
    p = config.state_dir / "m4" / "capability-changes.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def rollback(config, actor: str) -> dict:
    """Undo the last activate/retire by restoring the recorded previous state."""
    if actor != "owner":
        raise CapabilityError("only the owner can roll back a capability change")
    hist = history(config)
    done = {r.get("of") for r in hist if r["action"] == "rollback"}
    h = [(i, r) for i, r in enumerate(hist) if r["action"] in ("activate", "retire") and i not in done]
    if not h:
        raise CapabilityError("no capability change left to roll back")
    idx, last = h[-1]
    prev = last.get("previous") or {}
    _restore(config, last["kind"], last["id"], prev)
    _log(config, {"action": "rollback", "of": idx, "kind": last["kind"], "id": last["id"], "restored": prev})
    return {"rolled_back": f"{last['kind']}:{last['id']}", "restored": prev}


def _restore(config, kind: str, ident: str, prev: dict) -> None:
    """Put back the exact recorded state (not just on/off)."""
    from .agents import AgentRegistry
    from .connectors import ConnectorHub
    from .registry import Registry
    from .skill_engine import SkillEngine

    sd = config.state_dir
    if kind == "model":
        reg = Registry.load(sd)
        prov, _, mid = ident.partition("/")
        rec = reg.get(prov, mid)
        if rec is None:
            raise CapabilityError(f"model {ident} is no longer in the registry; nothing to restore")
        rec.enabled, rec.lifecycle = bool(prev.get("enabled")), prev.get("lifecycle", rec.lifecycle)
        reg.save()
    elif kind == "skill" and prev.get("status"):
        SkillEngine(sd).set_status(ident, prev["status"])
    elif kind == "agent" and prev.get("status"):
        AgentRegistry.load(sd).set_status(ident, prev["status"])
    elif kind == "connector" and "enabled" in prev:
        ConnectorHub.from_config(config).set_enabled(ident, bool(prev["enabled"]))
    else:
        raise CapabilityError(f"no recorded previous state for {kind}:{ident}")


def health(config) -> dict:
    from .connectors import ConnectorHub
    from .registry import Registry

    out = {"models": {}, "connectors": {}}
    for r in Registry.load(config.state_dir).list():
        out["models"][r.key] = {"usable": r.usable(), "availability": r.availability, "lifecycle": r.lifecycle}
    try:
        hub = ConnectorHub.from_config(config)
        for c in hub.describe():
            if c["enabled"]:
                out["connectors"][c["name"]] = hub.health(c["name"])
    except Exception as exc:  # noqa: BLE001
        out["connectors"]["*"] = {"ok": False, "error": type(exc).__name__}
    return out
