"""Provider capability contracts: what each provider can do, and how sure we are about it.

A contract is declared per adapter and can be checked against the installed CLI (version probe, model discovery).
Every field carries a status, so callers never have to guess:

- supported: documented and verified on the owner's machine;
- unsupported: the provider (or this kernel) cannot do it;
- unverified: not documented, or documented but never checked here;
- experimental: works today through an undocumented or debug interface that may change.

Nothing here reads, prints or stores a credential. `health` reports only whether a key's environment
variable NAME is set, never its value.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass, field

SUPPORTED = "supported"
UNSUPPORTED = "unsupported"
UNVERIFIED = "unverified"
EXPERIMENTAL = "experimental"
STATUSES = (SUPPORTED, UNSUPPORTED, UNVERIFIED, EXPERIMENTAL)

FIELDS = (
    "auth",
    "model_discovery",
    "model_selection",
    "reasoning",
    "resume",
    "persistent",
    "streaming",
    "tools",
    "usage",
    "quota",
    "context_limit",
    "cancellation",
    "unattended",
)


@dataclass(frozen=True)
class Capability:
    status: str
    note: str = ""
    values: tuple = ()

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"unknown capability status {self.status!r}; use one of {', '.join(STATUSES)}")

    def to_dict(self) -> dict:
        out: dict = {"status": self.status}
        if self.note:
            out["note"] = self.note
        if self.values:
            out["values"] = list(self.values)
        return out


@dataclass(frozen=True)
class ModelInfo:
    id: str
    display_name: str | None = None
    source: str = "discovered"  # discovered | configured
    reasoning: tuple = ()

    def to_dict(self) -> dict:
        out: dict = {"id": self.id, "source": self.source}
        if self.display_name:
            out["display_name"] = self.display_name
        if self.reasoning:
            out["reasoning"] = list(self.reasoning)
        return out


@dataclass
class ProviderContract:
    name: str
    type: str
    binary: str | None
    version: str | None
    capabilities: dict[str, Capability]
    models: list[ModelInfo] = field(default_factory=list)
    health: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "type": self.type,
            "binary": self.binary,
            "version": self.version,
            "capabilities": {k: self.capabilities[k].to_dict() for k in FIELDS if k in self.capabilities},
            "models": [m.to_dict() for m in self.models],
            "health": dict(self.health),
            "warnings": list(self.warnings),
        }


# --- probes (module-level so tests can monkeypatch them; tests never call a real CLI) ---


def run_command(cmd: list[str], timeout: float = 10) -> str:
    """Run an official CLI's read-only command and return stdout. Raises RuntimeError on any failure."""
    exe = shutil.which(cmd[0])
    if exe is None:
        raise RuntimeError(f"{cmd[0]} is not on PATH")
    try:
        proc = subprocess.run(
            [exe, *cmd[1:]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{' '.join(cmd)} timed out after {timeout}s") from exc
    except OSError as exc:
        raise RuntimeError(f"{' '.join(cmd)} could not start: {exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} exited {proc.returncode}: {(proc.stderr or '').strip()[:200]}")
    return proc.stdout or ""


def http_get_json(url: str, headers: dict | None = None, timeout: float = 10):
    """GET a JSON document. Raises on any failure; the caller turns that into a warning."""
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def probe_version(binary: str | None) -> str | None:
    """The first line of `<binary> --version`, or None when it cannot be read."""
    if not binary:
        return None
    try:
        out = run_command([binary, "--version"])
    except RuntimeError:
        return None
    for line in out.splitlines():
        if line.strip():
            return line.strip()[:120]
    return None


# --- model list parsers: each returns [] on input it does not understand ---


def parse_codex_models(text: str) -> list[ModelInfo]:
    """`codex debug models` JSON: {"models": [{slug, display_name, supported_reasoning_levels: [{effort}]}]}."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    items = data.get("models") if isinstance(data, dict) else None
    out = []
    for m in items if isinstance(items, list) else []:
        if not isinstance(m, dict) or not isinstance(m.get("slug"), str) or not m["slug"]:
            continue
        levels = m.get("supported_reasoning_levels")
        efforts = tuple(
            lvl["effort"]
            for lvl in (levels if isinstance(levels, list) else [])
            if isinstance(lvl, dict) and isinstance(lvl.get("effort"), str)
        )
        name = m.get("display_name")
        out.append(ModelInfo(m["slug"], name if isinstance(name, str) else None, "discovered", efforts))
    return out


def parse_agy_models(text: str) -> list[ModelInfo]:
    """`agy models`: a progress line, then `<id>\\t<display name>` lines."""
    out = []
    for line in (text or "").splitlines():
        if "\t" not in line:
            continue
        mid, _, name = line.partition("\t")
        mid, name = mid.strip(), name.strip()
        if mid and " " not in mid:
            out.append(ModelInfo(mid, name or None, "discovered"))
    return out


def parse_openai_models(data) -> list[ModelInfo]:
    """OpenAI-style GET /models: {"data": [{"id": ...}]}."""
    items = data.get("data") if isinstance(data, dict) else None
    return [
        ModelInfo(m["id"], None, "discovered")
        for m in (items if isinstance(items, list) else [])
        if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"]
    ]


def configured_models(pc) -> list[str]:
    """Model ids named in the provider's config (`model`, `chat_model`), in order, without duplicates."""
    extra = getattr(pc, "extra", None) or {}
    out: list[str] = []
    for key in ("model", "chat_model"):
        val = extra.get(key)
        if isinstance(val, str) and val.strip() and val.strip() not in out:
            out.append(val.strip())
    return out


def merge_models(discovered: list[ModelInfo], configured: list[str]) -> tuple[list[ModelInfo], list[str]]:
    """Discovered models plus configured ones; warn when a configured model was not discovered."""
    models = list(discovered)
    warnings = []
    known = {m.id for m in discovered}
    for mid in configured:
        if mid in known:
            continue
        models.append(ModelInfo(mid, None, "configured"))
        if discovered and not _is_alias(mid):
            warnings.append(f"configured model {mid!r} is not in the discovered model list")
    return models, warnings


# --- model substitution ---

_ALIASES = ("auto", "default")


def _is_alias(model: str | None) -> bool:
    return not model or model.strip().lower() in _ALIASES


def _norm(model: str) -> str:
    m = model.strip().lower()
    m = re.sub(r"\[[^\]]*\]$", "", m)  # e.g. "claude-opus-5-5[1m]"
    if "/" in m:
        m = m.rsplit("/", 1)[1]  # e.g. "openrouter/x-model"
    return m.strip()


def model_substituted(requested: str | None, returned: str | None) -> bool:
    """True when the provider ran a model other than the one asked for.

    An alias request ("auto", "default", none) cannot be substituted, and a missing answer is unknown, not a
    substitution. Short names match their full ids in either direction ("sonnet" vs "claude-sonnet-5-5").
    """
    if _is_alias(requested) or not returned or not returned.strip():
        return False
    a, b = _norm(requested), _norm(returned)
    if not a or not b:
        return False
    return not (a == b or a in b or b in a)


def note_substitution(ledger, task_id: str | None, provider: str, requested: str | None, returned: str | None):
    """Record a `model_substituted` ledger event when the returned model differs from the requested one."""
    if ledger is None or not model_substituted(requested, returned):
        return False
    ledger.event(task_id, "model_substituted", provider=provider, requested=requested, returned=returned)
    return True
