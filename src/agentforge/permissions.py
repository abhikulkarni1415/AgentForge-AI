"""Project permission policy for provider runs (M5 Batch 2).

`.agentforge/config.toml`:

    [permissions]
    web = "allow"        # "deny": the provider may not search or fetch the web during Nexora runs
    mcp = "allow"        # "deny": the provider loads no MCP servers during Nexora runs
    sandbox = "provider" # "required": file-changing runs only on a provider that runs commands in an OS sandbox

Each rule is enforced through a documented provider mechanism (see the adapters' `permission_support`). A provider
that cannot enforce a rule is not chosen: the rule becomes a required capability, so routing skips it instead of
running it without the restriction. Nothing is emulated. Defaults keep today's behaviour.
"""

from __future__ import annotations

DEFAULTS = {"web": "allow", "mcp": "allow", "sandbox": "provider"}
CHOICES = {"web": ("allow", "deny"), "mcp": ("allow", "deny"), "sandbox": ("provider", "required")}

DENY_WEB = "tools.deny_web"
DENY_MCP = "tools.deny_mcp"
SANDBOXED = "exec.command.sandboxed"
IDS = (DENY_WEB, DENY_MCP, SANDBOXED)


class PermissionError_(ValueError):
    pass


def policy(config) -> dict:
    """The project's permission rules, validated. An unknown value is an error, never a silent default."""
    table = config.table("permissions") if hasattr(config, "table") else {}
    out = dict(DEFAULTS)
    for key, value in table.items():
        if key not in CHOICES:
            raise PermissionError_(f"[permissions] {key} is not a known rule (known: {', '.join(CHOICES)})")
        value = str(value).lower()
        if value not in CHOICES[key]:
            raise PermissionError_(f"[permissions] {key} must be one of {', '.join(CHOICES[key])}")
        out[key] = value
    return out


def requires(rules: dict, read_only: bool = False) -> tuple:
    """Capabilities a provider needs to honour the rules for one run."""
    out = []
    if rules.get("web") == "deny":
        out.append(DENY_WEB)
    if rules.get("mcp") == "deny":
        out.append(DENY_MCP)
    if rules.get("sandbox") == "required" and not read_only:
        out.append(SANDBOXED)
    return tuple(out)


def apply(req, rules: dict):
    """Set the run request's restriction flags; the adapter turns them into its documented CLI options."""
    req.deny_web = rules.get("web") == "deny"
    req.deny_mcp = rules.get("mcp") == "deny"
    return req


def describe(rules: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in rules.items())


def enforce(name: str, adapter, config, req):
    """Check that the provider can honour the project's rules for this request, then set its flags.

    Used where the provider was named explicitly (routing already skips providers that cannot honour the rules).
    Raises PermissionError_ instead of running without the restriction."""
    from . import capabilities

    rules = policy(config)
    lacking = capabilities.missing(adapter, requires(rules, read_only=bool(getattr(req, "read_only", True))), config)
    if lacking:
        raise PermissionError_(
            f"{name} cannot honour the project's [permissions] rules (lacks {', '.join(lacking)}); "
            "pick another provider or relax the rule"
        )
    return apply(req, rules)
