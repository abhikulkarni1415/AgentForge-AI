"""Back end for interactive front ends (the VS Code panel): chat, provider management and usage totals.

Chat is read-only by design. Code changes go through Kernel tasks, which run in an isolated worktree with gates
and an independent review, so a chat message can never edit the developer's checkout.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

from . import capabilities, permissions, router
from .adapters import BUILTIN, RunRequest
from .adapters.contract import note_substitution
from .chat_guard import ChatGuard, ChatGuardStop, _slug
from .spec import TaskSpec
from .usage import (
    Usage,
    run_facts,  # noqa: E402
)

_NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
CLI_LOGIN = {"claude": ["claude"], "codex": ["codex", "login"], "agy": ["agy", "login"]}


class ConsoleError(ValueError):
    pass


# Chat favours speed: a short answer needs few tool turns, a fast model and no MCP start-up. Tasks keep the
# provider's normal settings. Each value can be changed per provider with `providers speed`.
CHAT_DEFAULTS = {
    "*": {"chat_max_turns": 8},
    # Chat answers questions about the code; it needs to read and search, not to edit or run commands.
    "claude": {"chat_model": "sonnet", "chat_fast_start": True, "chat_tools": "Read,Grep,Glob"},
    "codex": {"chat_effort": "low"},
}
EFFORTS = ("low", "medium", "high")
TOOLS_RE = re.compile(r"^[A-Za-z0-9_]+(,[A-Za-z0-9_]+)*$")


def effort_levels(adapter) -> tuple:
    """The effort levels an adapter declares (its `reasoning` capability), else none."""
    cap = adapter.declared().get("reasoning") if hasattr(adapter, "declared") else None
    if cap is None or cap.status != "supported":
        return ()
    return tuple(cap.values) or EFFORTS


def chat_settings(name: str, pc) -> dict:
    """The chat speed settings in force for one provider: its own values first, then the defaults above."""
    ptype = pc.extra.get("type", name)
    merged = {**CHAT_DEFAULTS["*"], **CHAT_DEFAULTS.get(ptype, {})}
    for key in ("chat_model", "chat_max_turns", "chat_effort", "chat_fast_start", "chat_tools"):
        if key in pc.extra:
            merged[key] = pc.extra[key]
    # A model pinned with `providers set --model` wins over the built-in chat default, not over chat_model.
    if "chat_model" not in pc.extra and pc.extra.get("model"):
        merged["chat_model"] = pc.extra["model"]
    if merged.get("chat_model") in ("", "default"):
        merged.pop("chat_model")
    if merged.get("chat_effort") in ("", "default"):
        merged.pop("chat_effort")
    # "default" means the CLI's own full tool set; "" means no tools at all.
    if merged.get("chat_tools") == "default":
        merged.pop("chat_tools")
    return {
        "model": merged.get("chat_model"),
        "max_turns": int(merged["chat_max_turns"]) if merged.get("chat_max_turns") else None,
        "effort": merged.get("chat_effort"),
        "fast_start": bool(merged.get("chat_fast_start", False)),
        "tools": merged.get("chat_tools"),
    }


def set_chat_speed(
    root: Path,
    name: str,
    model: str | None = None,
    max_turns: int | None = None,
    effort: str | None = None,
    fast_start: bool | None = None,
    tools: str | None = None,
) -> None:
    """Change the chat speed settings of one provider. "default" removes a value so the built-in default applies.

    For tools, "default" means the CLI's full tool set and "" means no tools."""
    if model is not None:
        model = model.strip()
        if not re.match(r"^[A-Za-z0-9._:/@-]{1,80}$", model):
            raise ConsoleError("model name may use letters, digits and . _ : / @ -")
        _set_value(root, name, "chat_model", _toml_str(model))
    if max_turns is not None:
        if not 1 <= max_turns <= 100:
            raise ConsoleError("chat turns must be between 1 and 100")
        _set_value(root, name, "chat_max_turns", str(max_turns))
    if effort is not None:
        if effort not in (*EFFORTS, "default"):
            raise ConsoleError("effort must be low, medium, high or default")
        _set_value(root, name, "chat_effort", _toml_str(effort))
    if fast_start is not None:
        _set_value(root, name, "chat_fast_start", "true" if fast_start else "false")
    if tools is not None:
        tools = tools.replace(" ", "").strip()
        if tools not in ("", "default") and (len(tools) > 200 or not TOOLS_RE.match(tools)):
            raise ConsoleError('tools must be "default", "" (none) or a comma list of tool names such as Read,Grep')
        _set_value(root, name, "chat_tools", _toml_str(tools))


# ---------------------------------------------------------------- providers
def _signed_in(name: str, adapter) -> bool | None:
    """Only Antigravity has a documented, side-effect-free status command. Unknown stays None."""
    if name == "agy" and adapter.available():
        try:
            agy = shutil.which("agy") or "agy"
            return subprocess.run([agy, "login", "--status"], capture_output=True, timeout=20).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return None
    return None


def provider_rows(config, adapters) -> list[dict]:
    rows = []
    for name, pc in config.providers.items():
        ad = adapters.get(name)
        ptype = pc.extra.get("type", name)
        key_env = pc.extra.get("api_key_env")
        rows.append(
            {
                "name": name,
                "type": ptype,
                "enabled": pc.enabled,
                "role": pc.role,
                "paid": pc.paid,
                "kind": "http" if key_env else "cli",
                "installed": bool(ad and ad.available()) if not key_env else None,
                "signed_in": _signed_in(name, ad) if ad else None,
                "model": pc.extra.get("model"),
                "base_url": pc.extra.get("base_url"),
                "api_key_env": key_env,
                "key_set": bool(os.environ.get(key_env)) if key_env else None,
                "login_command": CLI_LOGIN.get(ptype),
                "supported": ad is not None,
                "chat": chat_settings(name, pc),
            }
        )
    return rows


def _config_path(root: Path) -> Path:
    path = Path(root) / ".agentforge" / "config.toml"
    if not path.exists():
        raise ConsoleError("AgentForge is not enabled here. Switch it on first.")
    return path


def _toml_str(s: str) -> str:
    import json

    return json.dumps(s)


def add_provider(root: Path, name: str, base_url: str, model: str, key_env: str, role: str = "summaries") -> None:
    """Add an OpenAI-compatible HTTP provider. The key itself is never written; only the env var name is."""
    import tomllib

    path = _config_path(root)
    if not _NAME.match(name):
        raise ConsoleError("name must start with a letter and use lowercase letters, digits and hyphens")
    if name in tomllib.loads(path.read_text(encoding="utf-8")).get("providers", {}):
        raise ConsoleError(f"provider '{name}' already exists")
    base_url = normalize_base_url(base_url)
    if not re.match(r"^[A-Z_][A-Z0-9_]*$", key_env or ""):
        raise ConsoleError("key variable must look like MY_PROVIDER_KEY")
    block = (
        f'\n[providers.{name}]\ntype = "openai"\nenabled = true\nrole = {_toml_str(role)}\n'
        f"base_url = {_toml_str(base_url)}\napi_key_env = {_toml_str(key_env)}\nmodel = {_toml_str(model or 'auto')}\n"
        "timeout_minutes = 5\n"
    )
    text = path.read_text(encoding="utf-8")
    path.write_text(text.rstrip("\n") + "\n" + block, encoding="utf-8")


def _set_value(root: Path, name: str, key: str, value: str) -> None:
    """Set `key = value` (value already in TOML form) inside [providers.<name>], keeping everything else."""
    path = _config_path(root)
    lines = path.read_text(encoding="utf-8").splitlines()
    header = re.compile(rf"^\s*\[providers\.{re.escape(name)}\]\s*$")
    start = next((i for i, line in enumerate(lines) if header.match(line)), None)
    if start is None:
        raise ConsoleError(f"no provider named '{name}'")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    entry = f"{key} = {value}"
    for i in range(start + 1, end):
        if re.match(rf"^\s*{re.escape(key)}\s*=", lines[i]):
            lines[i] = entry
            break
    else:
        lines.insert(start + 1, entry)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def set_enabled(root: Path, name: str, enabled: bool) -> None:
    _set_value(root, name, "enabled", "true" if enabled else "false")


def set_endpoint(root: Path, name: str, base_url: str | None = None, model: str | None = None) -> None:
    """Change where an HTTP provider lives (for example FreeLLMAPI on another machine in the LAN)."""
    import tomllib

    providers = tomllib.loads(_config_path(root).read_text(encoding="utf-8")).get("providers", {})
    if name not in providers:
        raise ConsoleError(f"no provider named '{name}'")
    if base_url is not None:
        if "api_key_env" not in providers[name]:
            raise ConsoleError(f"'{name}' signs in through its own CLI; it has no URL to change")
        _set_value(root, name, "base_url", _toml_str(normalize_base_url(base_url)))
    if model is not None:
        model = model.strip()
        if model in ("", "default") and "api_key_env" not in providers[name]:
            _remove_value(root, name, "model")  # let the CLI use its own default model
        elif model:
            _set_value(root, name, "model", _toml_str(model))


def normalize_base_url(url: str) -> str:
    """Accept http://host:port and add /v1, the path every OpenAI-compatible server uses (FreeLLMAPI serves its
    dashboard at / and the API at /v1)."""
    url = (url or "").strip().rstrip("/")
    m = re.match(r"^(https?://[^\s/]+)(/\S*)?$", url)
    if not m:
        raise ConsoleError("base URL must look like http://192.168.1.50:3001/v1")
    return url if m.group(2) else url + "/v1"


def _remove_value(root: Path, name: str, key: str) -> None:
    path = _config_path(root)
    lines = path.read_text(encoding="utf-8").splitlines()
    header = re.compile(rf"^\s*\[providers\.{re.escape(name)}\]\s*$")
    start = next((i for i, line in enumerate(lines) if header.match(line)), None)
    if start is None:
        return
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    lines = [ln for i, ln in enumerate(lines) if not (start < i < end and re.match(rf"^\s*{re.escape(key)}\s*=", ln))]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def hint(provider: str, error: str | None) -> str | None:
    """Add the fix to errors people commonly hit, without hiding the original message."""
    if not error:
        return error
    if "selected model" in error or "--model" in error:
        return (
            f"{error}\nFix: pin a model for {provider} (Providers → {provider} → Model, or "
            f"`agentforge providers set {provider} --model sonnet`), or update the CLI (`claude update`). The VS Code "
            "extension can offer models, such as auto, that an older CLI on your PATH does not know."
        )
    if "max_turns" in error or "max turns" in error.lower():
        return (
            f"{error}\nThe chat turn limit was reached. Raise it with Providers → {provider} → Speed, or "
            f"`agentforge providers speed {provider} --turns 15`."
        )
    if re.search(r"unknown option|unexpected argument|unrecognized", error, re.I):
        return (
            f"{error}\nYour {provider} CLI is older than these options. Update it (for Claude: `claude update`), or "
            f"turn fast start off and use the CLI's default tools: "
            f"`agentforge providers speed {provider} --fast-start off --tools default`."
        )
    return error


# ---------------------------------------------------------------- usage
def usage_summary(ledger) -> dict:
    """Token totals per provider. A field is null when no run reported it, and `partial` is true when some runs
    reported nothing: then the totals are a lower bound, never an exact count."""
    rows = ledger.db.execute(
        "SELECT provider, COUNT(*) runs, SUM(measured) measured, SUM(input_tokens) i, SUM(output_tokens) o, "
        "SUM(cache_read_tokens) cr, SUM(cache_write_tokens) cw, SUM(reasoning_tokens) r, SUM(cost_usd) c, "
        "SUM(CASE WHEN usage_version IS NULL THEN 1 ELSE 0 END) legacy "
        "FROM usage GROUP BY provider ORDER BY provider"
    ).fetchall()
    providers = []
    total = Usage()
    unmeasured = legacy = 0
    for r in rows:
        u = Usage(r["i"], r["o"], r["cr"], r["cw"], r["r"], r["c"])
        total = total + u
        missing = r["runs"] - (r["measured"] or 0)
        unmeasured += missing
        legacy += r["legacy"] or 0
        providers.append(
            {
                "provider": r["provider"],
                "runs": r["runs"],
                "unmeasured_runs": missing,
                "partial": missing > 0,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cache_read_tokens": u.cache_read_tokens,
                "cache_write_tokens": u.cache_write_tokens,
                "reasoning_tokens": u.reasoning_tokens,
                "processed_tokens": _processed(u),
                "cost_usd": u.cost_usd,
            }
        )
    return {
        "providers": providers,
        "total": {
            "input_tokens": total.input_tokens,
            "output_tokens": total.output_tokens,
            "cache_read_tokens": total.cache_read_tokens,
            "cache_write_tokens": total.cache_write_tokens,
            "reasoning_tokens": total.reasoning_tokens,
            "processed_tokens": _processed(total),
            "cost_usd": total.cost_usd,
            "unmeasured_runs": unmeasured,
            "partial": unmeasured > 0,
            "legacy_rows": legacy,
        },
        "note": "input_tokens is uncached input; cache read and write are counted separately; output includes "
        "reasoning. Null means not reported, never zero. partial means some runs reported nothing, so totals are a "
        "lower bound. cost_usd is the API-equivalent price a CLI reports, not a subscription charge. legacy_rows "
        "were recorded before 0.4.1 and keep the provider's own input semantics.",
    }


def _processed(u: Usage) -> int | None:
    parts = [u.input_tokens, u.cache_read_tokens, u.cache_write_tokens, u.output_tokens]
    return None if all(p is None for p in parts) else sum(p or 0 for p in parts)


# ---------------------------------------------------------------- chat
_CODE_HINT = re.compile(
    r"[@`/\\{}()\[\]<>=;|$#]"  # mentions, code, paths, brackets, operators
    r"|\b\w+\.[a-z0-9]{1,5}\b"  # file names such as app.py or README.md
    r"|\b(?:def|class|import|function|return|const|var|let|async|await|lambda|select|from)\b"
    r"|\b(?:file|files|folder|dir|directory|repo|repository|code|codebase|bug|bugs|error|errors|exception|"
    r"traceback|stack|test|tests|function|method|module|package|diff|commit|branch|merge|build|compile|"
    r"install|deploy|config|script|refactor|implement|fix|debug|crash|line|lines|src|project|workspace)\b",
    re.IGNORECASE,
)
CHAT_TEXT_MAX_CHARS = 200
CHAT_TEXT_MAX_LINES = 3


def classify_chat(prompt: str) -> str:
    """Deterministic Auto chat route: "text" for a short message with no sign of code or files, else "code".

    No model call. In doubt it says "code", which keeps the provider that can read the project."""
    text = prompt.strip()
    if len(text) > CHAT_TEXT_MAX_CHARS or text.count("\n") >= CHAT_TEXT_MAX_LINES:
        return "code"
    return "code" if _CODE_HINT.search(text) else "text"


def _text_candidates(adapters, config) -> tuple[str, ...]:
    names = list(config.routing.get("chat") or [])
    if not names:
        text_only = [n for n, ad in adapters.items() if not getattr(ad, "can_edit", True)]
        names = [n for n in config.routing.get("summaries", []) if n in text_only]
        names += [n for n in text_only if n not in names]
    return tuple(names)


IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _features(config, f: dict, resume) -> dict:
    """Validated provider features for one chat turn (M5 Batch 6). Unknown keys are an error."""
    known = {"images", "json_schema", "fork_session", "max_budget_usd", "web_search"}
    extra = set(f) - known
    if extra:
        raise ConsoleError(f"unknown chat feature(s): {', '.join(sorted(extra))}")
    out = {"images": (), "json_schema": None, "fork_session": False, "max_budget_usd": None, "web_search": False}
    images = []
    for p in f.get("images") or ():
        path = Path(p)
        path = path if path.is_absolute() else Path(config.root) / path
        if not path.is_file() or path.suffix.lower() not in IMAGE_TYPES:
            raise ConsoleError(f"not an image file: {p} (use {', '.join(IMAGE_TYPES)})")
        images.append(str(path.resolve()))
    out["images"] = tuple(images)
    schema = f.get("json_schema")
    if schema:
        try:
            parsed = json.loads(schema)
        except ValueError as exc:
            raise ConsoleError(f"the JSON schema is not valid JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ConsoleError("the JSON schema must be a JSON object")
        out["json_schema"] = json.dumps(parsed, separators=(",", ":"))
    if f.get("fork_session"):
        if not resume:
            raise ConsoleError("fork needs a conversation to continue (--resume)")
        out["fork_session"] = True
    if f.get("max_budget_usd") is not None:
        value = float(f["max_budget_usd"])
        if not 0 < value <= 1000:
            raise ConsoleError("the budget cap must be between 0 and 1000 USD")
        out["max_budget_usd"] = value
    if f.get("web_search"):
        if permissions.policy(config).get("web") == "deny":
            raise ConsoleError("web search is denied by the project's [permissions] web rule")
        out["web_search"] = True
    return out


def chat(
    config,
    ledger,
    adapters,
    prompt: str,
    provider: str = "auto",
    session: str | None = None,
    resume: str | None = None,
    on_event: Callable[[dict], None] | None = None,
    model: str | None = None,
    effort: str | None = None,
    features: dict | None = None,
) -> dict:
    """One read-only turn with a provider, in the project folder. Usage is recorded under task chat-<session>.

    With on_event the provider streams: text deltas and tool activity arrive while it works."""
    started = time.monotonic()
    if not prompt.strip():
        raise ConsoleError("the message is empty")
    from . import routing_policy
    from .registry import Registry, RegistryError, data_class_for
    from .sensitivity import allowed, classify, project_policy, redact

    sid = _slug(session or "default")
    record = TaskSpec(id=f"chat-{sid}", objective="Chat session from the VS Code panel", kind="research", tags=["chat"])
    if ledger.task(record.id) is None:
        ledger.create_task(record, status="completed")
    automatic = provider in ("", "auto")
    feats = _features(config, features or {}, resume or (session if automatic else None))
    needs = capabilities.feature_requires(SimpleNamespace(**feats))
    rules = permissions.policy(config)
    sig = routing_policy.signals(prompt)
    repository = sig.intent == "code" or bool(feats["images"])
    level = classify(prompt, from_repository=repository).level
    route = None
    decision = None
    if automatic:
        route = sig.intent
        try:
            registry = Registry.load(config.state_dir)
        except RegistryError as exc:
            raise ConsoleError(str(exc)) from exc
        exclude = tuple(n for n, ad in adapters.items() if not ad.enforces_read_only)
        options = dict(
            from_repository=repository,
            exclude=exclude,
            requires=(*needs, *permissions.requires(rules, read_only=True)),
            model=model if model not in ("auto", "default") else None,
        )
        candidates = _text_candidates(adapters, config) if route == "text" else ()
        if candidates:
            decision = routing_policy.route(
                prompt, config, adapters, registry, role="chat", candidates=candidates, **options
            )
        if decision is None or decision.refused:
            role = "plan" if config.routing.get("plan") else "coding"
            decision = routing_policy.route(prompt, config, adapters, registry, role=role, **options)
        if decision.refused:
            raise ConsoleError(decision.refused)
        provider = decision.provider
    elif provider not in adapters:
        raise ConsoleError(f"unknown provider '{provider}'")
    elif not router.eligible(provider, adapters, config, record):
        pc = config.providers.get(provider)
        why = "switched off" if pc and not pc.enabled else "paid" if pc and pc.paid else "not installed or no key"
        raise ConsoleError(f"provider '{provider}' cannot be used: {why}")
    lacking = capabilities.missing(adapters[provider], needs, config)
    if lacking:
        raise ConsoleError(f"{provider} does not support {', '.join(lacking)} (see `agentforge providers registry`)")
    pc = config.providers[provider]
    if not adapters[provider].enforces_read_only:
        raise ConsoleError(f"{provider} cannot enforce read-only chat")
    destination = data_class_for(provider, pc, adapters[provider])
    if destination == "paid_api":
        raise ConsoleError("chat requires a provider whose data class is allowed without paid access")
    policy = project_policy(config)
    share, why = allowed(level, destination, policy)
    if not share:
        raise ConsoleError(why)
    speed = chat_settings(provider, pc)
    if decision:
        speed["model"] = decision.model or speed["model"]
        speed["effort"] = decision.effort
        if route == "text" and not feats["web_search"]:
            speed["tools"] = ""
    # Per-message choices from the panel's model and effort pickers win over the provider's chat settings.
    if model and model not in ("auto", "default"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,120}", model):
            raise ConsoleError(f"invalid model id {model!r}")
        speed["model"] = model
    if effort and effort != "default":
        levels = effort_levels(adapters[provider])
        if effort not in levels:
            raise ConsoleError(f"{provider} has no effort level {effort!r} (levels: {', '.join(levels) or 'none'})")
        speed["effort"] = effort
    # Bounded sessions: a long resumed conversation starts fresh (with a short handoff) before the provider's own
    # auto-compaction starts thrashing; a fresh session that refills at once stops instead of looping.
    guard = ChatGuard(config.state_dir, f"{sid}-{provider}")
    asked = prompt
    agent, skills = None, []
    if decision and share and allowed("code", destination, policy)[0] and route == "code":
        from .agents import AgentRegistry
        from .plugins import active_plugins, project_skills
        from .skill_engine import SkillError

        plugins = active_plugins(config)
        engine = project_skills(config, plugins)
        selected = engine.select(asked)
        agents = AgentRegistry.load(config.state_dir, extra=[a for p in plugins for a in p.agents])
        agent = agents.for_request(provider, speed["model"], [c for s in selected for c in s.capabilities])
        if agent:
            for skill in selected:
                try:
                    bundle = engine.compose([skill.name], agent=agent)
                except SkillError:
                    continue
                if all(
                    set(s.tools) <= {"read", "search", "graph", "impact", "review"}
                    and allowed(classify(s.instructions, from_repository=True).level, destination, policy)[0]
                    for s in bundle
                ):
                    skills.extend(s for s in bundle if s not in skills)
            if pc.extra.get("type", provider) == "claude" and speed["tools"] == "Read,Grep,Glob":
                tool_map = {"Read": "read", "Grep": "search", "Glob": "search"}
                speed["tools"] = ",".join(n for n, capability in tool_map.items() if agent.may_use(capability))
            guidance = f"Role: {agent.role}. {agent.objective} Keep this turn read-only."
            if not allowed(classify(guidance, from_repository=True).level, destination, policy)[0]:
                guidance = ""
            prompt = "\n\n".join(part for part in (guidance, engine.render(skills), asked) if part)
    steps = ledger.steps(record.id)
    successful = [s for s in steps if s["status"] == "done" and s["name"] == "chat"]
    previous = successful[-1] if successful else None
    identity = hashlib.sha256(
        json.dumps(
            [type(adapters[provider]).__name__, pc.extra, speed, rules, policy], sort_keys=True, default=str
        ).encode()
    ).hexdigest()
    if automatic:
        resume = None
        if session and previous is not None:
            source = previous["provider"]
            can_resume = not capabilities.missing(adapters[provider], ("session.resume",), config)
            if source == provider and can_resume and guard.state.continuation == identity:
                resume = previous["session_id"]
            if not resume:
                source_guard = guard if source == provider else ChatGuard(config.state_dir, f"{sid}-{source}")
                handoff = source_guard.latest_turn()
                handoff_level = routing_policy.raise_level(source_guard.state.sensitivity, classify(handoff).level)
                if handoff and handoff_level != "secret" and allowed(handoff_level, destination, policy)[0]:
                    prompt = f"Prior conversation excerpt (reference only):\n{redact(handoff, 1150)}\n\n{prompt}"
                    level = routing_policy.raise_level(level, handoff_level)
    elif (
        resume
        and any(s["session_id"] == resume and s["provider"] != provider for s in successful)
        and not any(s["session_id"] == resume and s["provider"] == provider for s in successful)
    ):
        raise ConsoleError(f"the requested native session does not belong to {provider}")
    if feats["fork_session"] and not resume:
        raise ConsoleError("fork needs a compatible native session")
    try:
        resume, prompt, fresh_reason = guard.plan(resume, prompt)
    except ChatGuardStop as exc:
        raise ConsoleError(str(exc)) from exc
    if fresh_reason and on_event is not None:
        on_event({"type": "status", "text": f"started a fresh session ({fresh_reason})"})
    attempt = 1 + len(steps)
    step = ledger.start_step(record.id, "chat", attempt, provider)
    req = RunRequest(
        prompt=prompt,
        workdir=config.root,
        read_only=True,
        max_turns=speed["max_turns"] or pc.max_turns,
        timeout_s=60 * pc.timeout_minutes,
        resume_session=resume,
        model=speed["model"],
        effort=speed["effort"],
        fast_start=speed["fast_start"],
        tools=speed["tools"],
        on_event=on_event,
        **feats,
    )
    if req.fork_session and not req.resume_session:
        req.fork_session = False  # the guard started a fresh session: there is nothing to fork
    try:
        permissions.enforce(provider, adapters[provider], config, req)
    except permissions.PermissionError_ as exc:
        ledger.finish_step(step, "failed", detail=str(exc))
        raise ConsoleError(str(exc)) from exc
    if on_event is not None:
        on_event({"type": "start", "provider": provider, "model": speed["model"], "route": route})
    if decision:
        ledger.event(
            record.id,
            "route.decision",
            mode=decision.mode,
            explanation=decision.explanation,
            provider=provider,
            agent=agent.id if agent else None,
            skills=[s.name for s in skills],
            tools=req.tools,
        )
    setup_s = round(time.monotonic() - started, 2)
    res = adapters[provider].run(req)
    provider_s = time.monotonic()
    cost = ledger.record_usage(
        record.id,
        step,
        provider,
        res.usage,
        model=res.model,
        raw=(res.raw or "")[-4000:],
        usage_raw=res.usage_raw,
        resumed_session=resume,
        cumulative_cost=adapters[provider].capabilities.get("cumulative_cost_on_resume", False),
        **adapters[provider].accounting(),
        facts=run_facts(req, res, task_class=f"chat:{route}" if isinstance(route, str) else None),
    )
    note_substitution(ledger, record.id, provider, req.model, res.model)
    ledger.finish_step(step, "done" if res.ok else "failed", session_id=res.session_id, detail=res.error)
    if resume or speed["tools"] != "":
        level = routing_policy.raise_level(level, guard.state.sensitivity if resume else "code")
    level = routing_policy.raise_level(level, classify(res.text).level)
    context = guard.record(asked, res, continuation=identity, sensitivity=level) | {"fresh_session": fresh_reason}
    u = res.usage
    return {
        "context": context,
        "ok": res.ok,
        "text": res.text,
        "provider": provider,
        "route": route,
        "agent": agent.id if agent else None,
        "skills": [skill.name for skill in skills],
        "session_id": res.session_id,
        "model": res.model or speed["model"],
        "elapsed_s": round(time.monotonic() - started, 1),
        # One clock (this process): AgentForge set-up, then the provider run measured from its start.
        "timings": {
            "setup": setup_s,
            **{k: round(setup_s + v, 2) for k, v in (res.timings or {}).items()},
            "record": round(time.monotonic() - provider_s, 2),
        },
        "error": hint(provider, res.error),
        "error_kind": res.error_kind,
        "usage": {
            "input_tokens": u.input_tokens,
            "output_tokens": u.output_tokens,
            "cache_read_tokens": u.cache_read_tokens,
            "cache_write_tokens": u.cache_write_tokens,
            "reasoning_tokens": u.reasoning_tokens,
            "cost_usd": cost,  # this message's share; a resumed Claude run reports the conversation total
            "reported_cost_usd": u.cost_usd,
        },
    }


__all__ = [
    "BUILTIN",
    "ConsoleError",
    "add_provider",
    "chat",
    "chat_settings",
    "provider_rows",
    "set_chat_speed",
    "set_enabled",
    "set_endpoint",
    "usage_summary",
]
