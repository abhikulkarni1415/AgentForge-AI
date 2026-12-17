"""Domain plugin architecture (M3 Phase 12). Core orchestration stays domain-neutral; a plugin brings the rest.

Plugin contract (`DomainPlugin`): identity and version, compatible core versions, domain entity and relation types,
skills, agent configurations, workflows, required connectors, validation rules, permissions and resource limits.

Rules checked by `validate()`:
- id is lowercase letters, digits and hyphens; version is semantic (x.y.z); the core version is in range;
- new entity types are namespaced `<plugin-id>.<type>` and new relation types are UPPER_CASE, so a plugin cannot
  redefine a core type;
- every workflow validates against the core plus plugin agents and skills;
- permissions come from a fixed list; network or write permissions must be declared to be used;
- connectors a plugin needs must exist in the hub when the plugin is enabled.

Reference plugins: `software` (primary; it uses the core graph types, built-in agents, skills and workflows) and
`research` (a lightweight non-software reference: sources, claims and topics; one deterministic workflow that
collects documents through the `local-docs` connector, extracts claims, checks citations and writes a brief).
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass, field

from . import __version__
from .agents import AgentDefinition, AgentRegistry
from .skill_engine import BUILTIN as BUILTIN_SKILLS
from .skill_engine import SkillEngine, SkillManifest
from .workflow import BUILTIN as BUILTIN_WORKFLOWS
from .workflow import Workflow, validate

PERMISSIONS = {"read", "write", "network", "graph-write", "connector-read", "connector-write"}
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


@dataclass
class DomainPlugin:
    id: str
    name: str
    version: str
    core: str = ">=0.4.0,<2.0.0"
    entity_types: list[str] = field(default_factory=list)
    relation_types: list[str] = field(default_factory=list)
    skills: list[SkillManifest] = field(default_factory=list)
    agents: list[AgentDefinition] = field(default_factory=list)
    workflows: list[Workflow] = field(default_factory=list)
    connectors: list[str] = field(default_factory=list)
    validation_rules: list[str] = field(default_factory=list)
    permissions: list[str] = field(default_factory=lambda: ["read"])
    resources: dict = field(default_factory=lambda: {"max_calls": 5, "max_minutes": 30})
    core_types: bool = False  # True only for the software plugin, which uses the core graph types


def _registry(config):
    config.state_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(config.state_dir / "plugins.sqlite3")
    db.execute(
        "CREATE TABLE IF NOT EXISTS plugins (id TEXT PRIMARY KEY, version TEXT, enabled INTEGER, "
        "previous_version TEXT, previous_enabled INTEGER)"
    )
    db.execute("CREATE TABLE IF NOT EXISTS manifests (id TEXT, version TEXT, body TEXT, PRIMARY KEY (id, version))")
    return db


def registrations(config):
    if not (config.state_dir / "plugins.sqlite3").is_file():
        return {}
    with closing(_registry(config)) as db:
        return {p: (v, bool(on)) for p, v, on in db.execute("SELECT id, version, enabled FROM plugins")}


def active_plugins(config):
    state = registrations(config)
    return [p for p in BUILTIN if state.get(p.id, (p.version, True)) == (p.version, True)] + _external_plugins(
        config, enabled_only=True
    )


def installed_plugins(config):
    return [*BUILTIN, *_external_plugins(config)]


def _external_plugins(config, *, enabled_only=False):
    if not (config.state_dir / "plugins.sqlite3").is_file():
        return []
    with closing(_registry(config)) as db:
        rows = db.execute(
            "SELECT body FROM manifests JOIN plugins USING (id, version) WHERE enabled OR ? ORDER BY id",
            (not enabled_only,),
        )
        return [_manifest(json.loads(body)) for (body,) in rows]


def _manifest(data):
    if not isinstance(data, dict) or set(data) - (DomainPlugin.__dataclass_fields__.keys() - {"core_types"}):
        raise ValueError("expected a Nexora domain plugin manifest")
    data = dict(data)
    for key in ("id", "name", "version", "core"):
        if not isinstance(data.get(key), str) or not data[key]:
            raise ValueError(f"plugin manifest requires {key}")
    data["agents"] = [AgentDefinition(**a) for a in data.get("agents", [])]
    data["skills"] = [SkillManifest(**s) for s in data.get("skills", [])]
    data["workflows"] = [Workflow.from_dict(w) for w in data.get("workflows", [])]
    return DomainPlugin(**data)


def read_manifest(path):
    with path.open("rb") as stream:
        raw = stream.read(256_001)
    if len(raw) > 256_000:
        raise ValueError("plugin manifest exceeds 256 KB")
    try:
        plugin = _manifest(json.loads(raw))
        prefix = plugin.id + "-"
        components = (
            [a.id for a in plugin.agents],
            [s.name for s in plugin.skills],
            [w.name for w in plugin.workflows],
        )
        if (
            plugin.id in {p.id for p in BUILTIN}
            or any(
                not re.fullmatch(r"[a-z][a-z0-9-]{1,63}", name) or not name.startswith(prefix)
                for ids in components
                for name in ids
            )
            or any(len(set(ids)) != len(ids) for ids in components)
        ):
            raise ValueError("plugin identifiers must be namespaced and may not replace built-in plugins")
        if set(plugin.permissions) != {"read"} or plugin.connectors or plugin.relation_types:
            raise ValueError("external manifests support read permission, namespaced entities and no connectors")
        if not isinstance(plugin.entity_types, list) or not all(isinstance(t, str) for t in plugin.entity_types):
            raise ValueError("external entity types must be a list of names")
        safe_tools = {"read", "search", "graph", "impact", "review"}
        for agent in plugin.agents:
            if agent.agt_id or agent.write or set(agent.allowed_tools) - safe_tools or agent.errors():
                raise ValueError(f"{agent.id}: external agents must be valid local read-only roles")
        for skill in plugin.skills:
            if (
                set(skill.tools) - safe_tools
                or not 0 < skill.max_chars <= 4000
                or not isinstance(skill.instructions, str)
                or any(
                    not isinstance(vals, list) or not all(isinstance(v, str) for v in vals)
                    for vals in (skill.triggers, skill.paths, skill.capabilities, skill.tools, skill.depends)
                )
            ):
                raise ValueError(f"{skill.name}: external skills must be bounded and read-only")
        for workflow in plugin.workflows:
            if workflow.domain != plugin.id or any(
                step.writes
                or (step.agent and not step.agent.startswith(prefix))
                or (step.tool and step.tool != "impact")
                or not 0 < step.timeout_s <= 1800
                or not 0 <= step.retries <= 2
                for step in workflow.steps
            ):
                raise ValueError(f"{workflow.name}: external workflows may only use plugin agents or the impact tool")
        return plugin
    except (TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise ValueError("invalid plugin manifest fields") from exc


def project_skills(config, plugins=()):
    manifests = list(BUILTIN_SKILLS) + [skill for plugin in plugins if not plugin.core_types for skill in plugin.skills]
    return SkillEngine(config.state_dir, manifests)


def health(config, plugin, hub):
    errors = validate_plugin(plugin, config.state_dir, hub)
    for name in plugin.connectors:
        if name in hub.reg and (not hub.reg[name].enabled or not hub.health(name)["ok"]):
            errors.append(f"{plugin.id}: connector {name} is unavailable")
    return errors


def configure(config, plugin, hub, action):
    if plugin.core_types:
        raise ValueError("the software plugin is part of the core")
    if action in ("register", "install", "enable") and (errors := health(config, plugin, hub)):
        raise ValueError("; ".join(errors))
    with closing(_registry(config)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        external = plugin.id not in {p.id for p in BUILTIN}
        if external and action in ("register", "install"):
            manifest = asdict(plugin)
            manifest.pop("core_types")
            body = json.dumps(manifest, sort_keys=True)
            stored = db.execute(
                "SELECT body FROM manifests WHERE id=? AND version=?", (plugin.id, plugin.version)
            ).fetchone()
            if stored and stored[0] != body:
                raise ValueError(f"{plugin.id}: changed manifest requires a new version")
            db.execute("INSERT OR IGNORE INTO manifests VALUES(?,?,?)", (plugin.id, plugin.version, body))
        row = db.execute(
            "SELECT version, enabled, previous_version, previous_enabled FROM plugins WHERE id=?", (plugin.id,)
        ).fetchone()
        if action == "rollback":
            if row is None:
                raise ValueError(f"{plugin.id}: no registration change to roll back")
            if row[2] is None:
                db.execute("DELETE FROM plugins WHERE id=?", (plugin.id,))
            elif not external and row[2] != plugin.version:
                raise ValueError(f"{plugin.id}: previous version {row[2]} is unavailable in this build")
            else:
                db.execute("INSERT OR REPLACE INTO plugins VALUES(?,?,?,?,?)", (plugin.id, *row[2:], *row[:2]))
        elif not external or action in ("register", "install") or (row and row[0] == plugin.version):
            previous = row[:2] if row else (None, None)
            enabled = action != "disable" and (not external or action != "register")
            if row and row[:2] == (plugin.version, enabled):
                return
            db.execute(
                "INSERT OR REPLACE INTO plugins VALUES(?,?,?,?,?)",
                (plugin.id, plugin.version, enabled, *previous),
            )
        else:
            raise ValueError(f"{plugin.id}: registration changed; retry")


def compatible(spec: str, version: str) -> bool:
    for part in [p.strip() for p in spec.split(",") if p.strip()]:
        m = re.match(r"^(>=|<=|<|>|==)\s*([\d.]+)$", part)
        if not m:
            return False
        op, v = m.groups()
        a, b = _ver(version), _ver(v)
        ok = {">=": a >= b, "<=": a <= b, "<": a < b, ">": a > b, "==": a == b}[op]
        if not ok:
            return False
    return True


def validate_plugin(p: DomainPlugin, state_dir, hub=None, core_version: str = __version__) -> list[str]:
    errs = []
    if not re.match(r"^[a-z][a-z0-9-]{1,30}$", p.id):
        errs.append(f"bad plugin id {p.id!r}")
    if not _SEMVER.match(p.version):
        errs.append(f"{p.id}: version must be x.y.z")
    if not compatible(p.core, core_version):
        errs.append(f"{p.id}: needs core {p.core}, running {core_version}")
    for t in p.entity_types:
        if not t.startswith(p.id + "."):
            errs.append(f"{p.id}: entity type {t!r} must be namespaced as '{p.id}.<type>'")
    for r in p.relation_types:
        if not re.match(r"^[A-Z][A-Z_]{1,30}$", r):
            errs.append(f"{p.id}: relation type {r!r} must be UPPER_CASE")
    bad = sorted(set(p.permissions) - PERMISSIONS)
    if bad:
        errs.append(f"{p.id}: unknown permissions {bad}")
    agents = AgentRegistry.load(state_dir, extra=p.agents)
    skills = SkillEngine(state_dir, list(BUILTIN_SKILLS) + list(p.skills))
    for w in p.workflows:
        errs += [f"{p.id}/{w.name}: {e}" for e in validate(w, agents, skills)]
    if hub is not None:
        missing = [c for c in p.connectors if c not in hub.reg]
        if missing:
            errs.append(f"{p.id}: required connectors not registered: {missing}")
    if any(c for c in p.connectors) and not ({"connector-read", "connector-write"} & set(p.permissions)):
        errs.append(f"{p.id}: uses connectors but does not declare a connector permission")
    return errs


SOFTWARE = DomainPlugin(
    "software",
    "Software engineering",
    "1.0.0",
    skills=list(BUILTIN_SKILLS),
    agents=[],
    workflows=[w for w in BUILTIN_WORKFLOWS if w.domain == "software"],
    connectors=["git"],
    validation_rules=["gates pass", "independent review for authored changes"],
    permissions=["read", "write", "graph-write", "connector-read"],
    core_types=True,
)

RESEARCH = DomainPlugin(
    "research",
    "Research briefs",
    "1.0.0",
    entity_types=["research.source", "research.claim", "research.topic"],
    relation_types=["CITES", "SUPPORTS"],
    skills=[
        SkillManifest(
            "research-brief",
            "Turn approved documents into a cited brief",
            "Collect documents through approved connectors, extract claims that contain figures or dates, keep each "
            "claim with its source and line, flag claims without a source, and write a short brief.",
            triggers=["brief", "sources"],
            capabilities=["research"],
            tools=["read", "connector"],
            origin="plugin:research",
        )
    ],
    workflows=[
        Workflow.from_dict(
            {
                "name": "research-brief",
                "version": "1.0.0",
                "domain": "research",
                "description": "Collect, extract, check citations, write a brief (deterministic)",
                "steps": [
                    {"id": "collect", "type": "tool", "tool": "research.collect"},
                    {"id": "extract", "type": "tool", "tool": "research.extract", "needs": ["collect"]},
                    {"id": "check", "type": "validate", "tool": "research.check", "needs": ["extract"]},
                    {"id": "brief", "type": "tool", "tool": "research.brief", "needs": ["check"]},
                ],
            }
        )
    ],
    connectors=["local-docs"],
    validation_rules=["every claim cites a source document and line"],
    permissions=["read", "graph-write", "connector-read"],
)

BUILTIN = [SOFTWARE, RESEARCH]
_CLAIM = re.compile(r"[^.\n]*\b(?:\d[\d,.%]*|19\d\d|20\d\d)\b[^.\n]*[.\n]")


def research_tools(hub, graph=None, ns: str = "project/research") -> dict:
    """Deterministic handlers for the research-brief workflow. Connector text stays data: it is quoted, never run."""

    def collect(step, ctx):
        q = ctx["inputs"].get("query", "")
        env = hub.call("local-docs", "search" if q else "list", {"query": q} if q else {})
        if not env["ok"]:
            return {"ok": False, "error": env.get("error")}
        paths = sorted({h["path"] for h in env["data"]})[: int(ctx["inputs"].get("max_docs", 10))]
        docs = []
        for p in paths:
            r = hub.call("local-docs", "read", {"path": p})
            if r["ok"]:
                docs.append({"path": p, "text": r["data"]["text"], "suspect": r.get("injection_suspect", False)})
        return {"ok": bool(docs), "docs": docs}

    def extract(step, ctx):
        claims = []
        for d in ctx["results"]["collect"]["output"]["docs"]:
            for i, line in enumerate(d["text"].splitlines(), 1):
                for m in _CLAIM.finditer(line + "\n"):
                    claims.append(
                        {"text": m.group(0).strip()[:300], "source": d["path"], "line": i, "suspect": d["suspect"]}
                    )
        if graph is not None:
            for d in ctx["results"]["collect"]["output"]["docs"]:
                sid = graph.upsert_node(
                    ns, "research.source", d["path"], source=d["path"], method="connector:local-docs"
                )
                for c in [c for c in claims if c["source"] == d["path"]]:
                    cid = graph.upsert_node(
                        ns, "research.claim", f"{d['path']}:{c['line']}", c["text"][:120], source=d["path"],
                        method="pattern:figure", status="inferred", attrs={"line": c["line"]},
                    )  # fmt: skip
                    graph.upsert_edge(
                        ns, "CITES", cid, sid, source=d["path"], method="pattern:figure", status="inferred"
                    )
        return {"ok": True, "claims": claims}

    def check(step, ctx):
        claims = ctx["results"]["extract"]["output"]["claims"]
        bad = [c for c in claims if not c.get("source") or not c.get("line")]
        return {"ok": not bad and bool(claims), "checked": len(claims), "uncited": len(bad)}

    def brief(step, ctx):
        claims = ctx["results"]["extract"]["output"]["claims"]
        lines = [f"# Brief: {ctx['inputs'].get('query') or 'all documents'}", "", UNTRUSTED_LINE, ""]
        for c in claims[:30]:
            flag = " (possible injected instruction; verify)" if c["suspect"] else ""
            lines.append(f"- {c['text']} [{c['source']}:{c['line']}]{flag}")
        return {"ok": True, "brief": "\n".join(lines) + "\n"}

    return {"research.collect": collect, "research.extract": extract, "research.check": check, "research.brief": brief}


UNTRUSTED_LINE = "_Claims are quoted from the sources as data; check each source before relying on it._"
