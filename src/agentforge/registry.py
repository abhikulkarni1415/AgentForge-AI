"""Model registry (M2 Phase 2): one record per provider model, built on the M1 provider contracts.

Rules:

- Unknown stays unknown: a field the provider does not report is None, never a guess. Nothing is inferred from a
  model's marketing name.
- Discovery uses only the adapters' official read-only commands (`discover_models`). Providers whose unattended use
  is not `supported` are skipped unless the owner names them explicitly.
- Lifecycle: a newly discovered or manually added model is a `candidate` and stays disabled until the owner enables
  it. A model named in the provider config is `active` (the owner chose it there). A known model that a successful
  discovery no longer lists becomes `missing`. `deprecated` is set by the owner. Nothing is activated automatically.
- Data-sharing class (spec 2A.3): CLI subscriptions are `subscription`; OpenAI-compatible endpoints, including the
  local FreeLLMAPI proxy, are `third_party` because they forward to upstream providers; paid endpoints are
  `paid_api`. A provider's `data_class` config key overrides this.

The registry is a JSON file in the project state directory, written atomically. It stores no credential.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .adapters.contract import SUPPORTED, UNVERIFIED, configured_models

REGISTRY_VERSION = 1
FILE_NAME = "models.json"

LIFECYCLES = ("candidate", "active", "deprecated", "missing")
DATA_CLASSES = ("subscription", "third_party", "local", "paid_api", "unknown")
CLI_TYPES = ("claude", "codex", "agy")
HTTP_TYPES = ("freellmapi", "openai")


class RegistryError(ValueError):
    pass


@dataclass
class ModelRecord:
    provider: str
    model_id: str
    display_name: str | None = None
    family: str | None = None
    resolved_version: str | None = None
    auth_mode: str | None = None
    billing_mode: str | None = None
    availability: str = "unknown"  # available | unavailable | unknown
    reasoning_levels: list[str] | None = None
    default_reasoning: str | None = None
    context_limit: int | None = None
    output_limit: int | None = None
    input_modalities: list[str] | None = None
    output_modalities: list[str] | None = None
    tools: str = UNVERIFIED
    streaming: str = UNVERIFIED
    session: str = UNVERIFIED
    cache: str = UNVERIFIED
    usage_reporting: str = UNVERIFIED
    quota_reporting: str = UNVERIFIED
    data_class: str = "unknown"
    source: str = "manual"  # discovered | configured | manual
    verified_at: float | None = None
    lifecycle: str = "candidate"
    enabled: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.provider}/{self.model_id}"

    def usable(self) -> bool:
        """Routing may pick this model only when the owner enabled it and it is active."""
        return self.enabled and self.lifecycle == "active"

    @classmethod
    def from_dict(cls, data: dict) -> "ModelRecord":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def provider_type(name: str, pc) -> str:
    extra = getattr(pc, "extra", None) or {}
    return extra.get("type") or name


def data_class_for(name: str, pc, adapter=None) -> str:
    extra = getattr(pc, "extra", None) or {}
    override = extra.get("data_class")
    if override is not None:
        if override not in DATA_CLASSES:
            raise RegistryError(f"provider {name}: data_class must be one of {', '.join(DATA_CLASSES)}")
        return override
    if getattr(pc, "paid", False) or getattr(adapter, "paid", False):
        return "paid_api"
    ptype = provider_type(name, pc)
    if ptype in CLI_TYPES:
        return "subscription"
    if ptype in HTTP_TYPES:
        return "third_party"
    if ptype == "fake":
        return "local"
    return "unknown"


def _provider_defaults(name: str, pc, adapter) -> dict:
    """Provider-level facts copied onto each of its models. Statuses come from the M1 contract."""
    caps = adapter.declared() if adapter is not None else {}

    def status(key: str) -> str:
        cap = caps.get(key)
        return cap.status if cap is not None else UNVERIFIED

    reasoning = caps.get("reasoning")
    levels = list(reasoning.values) if reasoning is not None and reasoning.values else None
    ptype = provider_type(name, pc)
    paid = getattr(pc, "paid", False) or getattr(adapter, "paid", False)
    return {
        "auth_mode": "api_key" if ptype in HTTP_TYPES else None,
        "billing_mode": "paid_api" if paid else None,
        "reasoning_levels": levels,
        "tools": status("tools"),
        "streaming": status("streaming"),
        "session": status("resume"),
        "usage_reporting": status("usage"),
        "quota_reporting": status("quota"),
        "data_class": data_class_for(name, pc, adapter),
    }


class Registry:
    def __init__(self, path: Path, records: dict[str, ModelRecord] | None = None):
        self.path = Path(path)
        self.records: dict[str, ModelRecord] = records or {}

    # --- storage ---

    @classmethod
    def load(cls, state_dir: Path) -> "Registry":
        path = Path(state_dir) / FILE_NAME
        if not path.exists():
            return cls(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RegistryError(f"cannot read {path}: {exc}") from exc
        if not isinstance(data, dict) or data.get("version") != REGISTRY_VERSION:
            raise RegistryError(f"{path}: unsupported registry version {data.get('version')!r}")
        recs = [ModelRecord.from_dict(r) for r in data.get("models", []) if isinstance(r, dict)]
        return cls(path, {r.key: r for r in recs})

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = {"version": REGISTRY_VERSION, "models": [asdict(r) for r in self.list()]}
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".models.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(body, fh, indent=2, sort_keys=True)
                fh.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    # --- queries ---

    def list(self, provider: str | None = None) -> list[ModelRecord]:
        recs = [r for r in self.records.values() if provider is None or r.provider == provider]
        return sorted(recs, key=lambda r: (r.provider, r.model_id))

    def get(self, provider: str, model_id: str) -> ModelRecord | None:
        return self.records.get(f"{provider}/{model_id}")

    def usable(self, provider: str | None = None) -> list[ModelRecord]:
        return [r for r in self.list(provider) if r.usable()]

    # --- updates ---

    def sync(self, config, adapters, discover: bool = False, only: list[str] | None = None, now=None) -> list[str]:
        """Bring records in line with the config and, optionally, provider discovery. Returns warnings."""
        now = time.time() if now is None else now
        warnings: list[str] = []
        for name, pc in config.providers.items():
            if only and name not in only:
                continue
            adapter = adapters.get(name)
            defaults = _provider_defaults(name, pc, adapter)
            for mid in configured_models(pc):
                if mid.lower() in ("auto", "default"):
                    continue  # an alias, not a model id
                rec = self._upsert(name, mid, defaults, source="configured")
                if rec.lifecycle == "candidate":
                    rec.lifecycle, rec.enabled = "active", True
            if not discover or adapter is None:
                continue
            unattended = adapter.declared().get("unattended")
            if not only and (unattended is None or unattended.status != SUPPORTED):
                warnings.append(f"{name}: skipped discovery, unattended use is not verified (name it to run it)")
                continue
            try:
                found = adapter.discover_models()
            except NotImplementedError:
                warnings.append(f"{name}: model discovery is not supported; use `models add` for a manual entry")
                continue
            except Exception as exc:  # noqa: BLE001 - discovery is best effort; it becomes a warning
                warnings.append(f"{name}: model discovery failed: {str(exc)[:200]}")
                continue
            seen = set()
            for info in found:
                rec = self._upsert(name, info.id, defaults, source="discovered")
                seen.add(rec.key)
                rec.availability, rec.verified_at = "available", now
                if info.display_name:
                    rec.display_name = info.display_name
                if info.reasoning:
                    rec.reasoning_levels = list(info.reasoning)
                if rec.lifecycle == "missing":
                    rec.lifecycle = "active" if rec.enabled else "candidate"
                    rec.notes.append("listed again by discovery")
            for rec in self.list(name):
                if rec.key not in seen and rec.source != "manual" and rec.lifecycle != "deprecated" and found:
                    if rec.lifecycle != "missing":
                        warnings.append(f"{rec.key}: no longer listed by discovery; marked missing")
                    rec.lifecycle, rec.availability = "missing", "unavailable"
        return warnings

    def _upsert(self, provider: str, model_id: str, defaults: dict, source: str) -> ModelRecord:
        rec = self.get(provider, model_id)
        if rec is None:
            rec = ModelRecord(provider=provider, model_id=model_id, source=source)
            self.records[rec.key] = rec
        elif rec.source == "manual" and source != "manual":
            rec.source = source  # an official interface now confirms it
        for k, v in defaults.items():
            if k == "reasoning_levels" and rec.reasoning_levels:
                continue  # keep per-model levels from discovery
            setattr(rec, k, v)
        return rec

    def add_manual(self, config, adapters, provider: str, model_id: str, display_name=None, reasoning=None):
        if provider not in config.providers:
            raise RegistryError(f"unknown provider '{provider}'")
        if not model_id or any(c.isspace() for c in model_id):
            raise RegistryError("a model id must be non-empty and contain no spaces")
        defaults = _provider_defaults(provider, config.providers[provider], adapters.get(provider))
        rec = self._upsert(provider, model_id, defaults, source="manual")
        if display_name:
            rec.display_name = display_name
        if reasoning:
            rec.reasoning_levels = list(reasoning)
        return rec

    def set_state(self, provider: str, model_id: str, action: str) -> ModelRecord:
        rec = self.get(provider, model_id)
        if rec is None:
            raise RegistryError(f"unknown model '{provider}/{model_id}'; run `models refresh` or `models add`")
        if action == "enable":
            if rec.lifecycle in ("missing", "deprecated"):
                raise RegistryError(f"{rec.key} is {rec.lifecycle}; it cannot be enabled")
            rec.enabled, rec.lifecycle = True, "active"
        elif action == "disable":
            rec.enabled = False
        elif action == "deprecate":
            rec.enabled, rec.lifecycle = False, "deprecated"
        else:
            raise RegistryError(f"unknown action {action!r}")
        return rec
