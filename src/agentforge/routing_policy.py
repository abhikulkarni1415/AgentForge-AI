"""Deterministic routing (M2 Phase 3). Extends the M1 router and the T8 Auto chat classifier; no model calls.

Order of rules, first to last:

1. Eligibility from the M1 router: enabled, installed, and never paid without `allow_paid`.
2. Data sharing (spec 2A.3): content sensitivity against each provider's data class. Applied before any preference.
3. An explicit user choice of provider or model wins, if 1 and 2 allow it. If they do not, routing refuses and says
   why; it never substitutes silently.
4. The mode (Auto, Eco, Fast, Balanced, Deep, Manual) picks a reasoning profile. Auto derives it from the request.
5. Provider order: the project's role routing list, reordered only by measured benchmark history with enough runs.
   Unknown history keeps the configured order (uncertainty is not a ranking).
6. The model: explicit, else a registered model configured for the selected mode, else the provider's configured
   model or default.

Reasoning levels are provider-specific labels. A mode maps to a level per provider through `[routing_profiles]`;
a level the model does not list is not sent (the provider default applies) and the explanation says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from types import SimpleNamespace

from . import capabilities, router
from .adapters.contract import SUPPORTED
from .console import classify_chat
from .sensitivity import allowed, classify, project_policy

MODES = ("auto", "eco", "fast", "balanced", "deep", "manual")

# Default mode -> requested level, per provider. Only providers with an official effort setting are listed.
DEFAULT_PROFILES = {
    "claude": {"eco": "low", "fast": "low", "balanced": "medium", "deep": "high"},
    "codex": {"eco": "low", "fast": "low", "balanced": "medium", "deep": "high"},
}
MIN_HISTORY_RUNS = 5
DEFAULT_MAX_ESCALATIONS = 2

_DEEP = re.compile(
    r"\b(?:architect\w*|design|refactor\w*|migrat\w*|security|vulnerab\w*|concurren\w*|race|deadlock|"
    r"performance|optimi[sz]\w*|across|multiple|several|all files|whole|entire|root cause|investigat\w*)\b",
    re.IGNORECASE,
)
_RISK = re.compile(r"\b(?:delete|drop|production|prod|deploy|migrat\w*|credential|secret|password|auth\w*)\b", re.I)
_FILES = re.compile(r"\b[\w./\\-]+\.[a-z0-9]{1,5}\b", re.IGNORECASE)


@dataclass
class Signals:
    intent: str  # text | code
    complexity: str  # trivial | normal | complex
    components: int
    risk: str  # low | high
    sensitivity: str
    sensitivity_reasons: tuple = ()
    est_chars: int = 0


@dataclass
class Decision:
    provider: str | None
    model: str | None
    effort: str | None
    mode: str
    signals: Signals
    explanation: list[str] = field(default_factory=list)
    refused: str | None = None
    escalations: int = 0

    def summary(self) -> str:
        if self.refused:
            return f"refused: {self.refused}"
        parts = [self.provider or "?", self.model or "default model", f"effort {self.effort or 'default'}"]
        return f"{' / '.join(parts)} ({self.mode})"


_IDENT = re.compile(
    r"\b[a-z]+_[a-z0-9_]+\b"  # snake_case
    r"|\b[A-Z][a-z]+[A-Z]\w*\b"  # CamelCase
    r"|\b[A-Za-z_]\w*\.[a-z_]\w{2,}\b"  # module.attribute
)


def signals(prompt: str, from_repository: bool = False, context_chars: int = 0) -> Signals:
    intent = classify_chat(prompt)
    if intent == "text" and _IDENT.search(prompt or ""):
        intent = "code"  # snake_case, CamelCase or call syntax: a code identifier the T8 classifier misses
    files = {m.group(0) for m in _FILES.finditer(prompt or "")}
    deep_hits = len(_DEEP.findall(prompt or ""))
    n = len(prompt or "")
    if intent == "text" and n < 120:
        complexity = "trivial"
    elif deep_hits >= 2 or len(files) >= 4 or n > 2000:
        complexity = "complex"
    else:
        complexity = "normal"
    sens = classify(prompt, from_repository=from_repository)
    return Signals(
        intent=intent,
        complexity=complexity,
        components=max(1, len(files)),
        risk="high" if _RISK.search(prompt or "") else "low",
        sensitivity=sens.level,
        sensitivity_reasons=sens.reasons,
        est_chars=n + context_chars,
    )


def auto_mode(sig: Signals) -> str:
    if sig.complexity == "complex" or sig.risk == "high":
        return "deep"
    if sig.complexity == "trivial":
        return "fast"
    return "balanced"


def _profiles(config) -> dict:
    out = {k: dict(v) for k, v in DEFAULT_PROFILES.items()}
    for prov, table in (config.table("routing_profiles") if hasattr(config, "table") else {}).items():
        if isinstance(table, dict):
            out.setdefault(prov, {}).update({k: str(v) for k, v in table.items()})
    return out


def _history_order(names: list[str], history: dict | None, task_class: str) -> tuple[list[str], str | None]:
    """Reorder by measured success rate when every candidate has enough runs; else keep the configured order."""
    if not history or len(names) < 2:
        return names, None
    stats = {}
    for n in names:
        h = history.get((n, task_class))
        if not h or h.get("runs", 0) < MIN_HISTORY_RUNS:
            return names, None
        stats[n] = h["success"] / h["runs"]
    ordered = sorted(names, key=lambda n: -stats[n])
    if ordered == names:
        return names, None
    return ordered, "order from measured success rates: " + ", ".join(f"{n} {stats[n]:.0%}" for n in ordered)


def _data_class(name, config, adapters, registry=None) -> str:
    """Always from the live configuration: a cached registry record may predate a config change."""
    from .registry import data_class_for

    return data_class_for(name, config.providers[name], adapters.get(name))


def raise_level(*levels: str | None) -> str:
    """The highest of several sensitivity levels (None ignored)."""
    from .sensitivity import LEVELS

    return max((lv for lv in levels if lv), key=LEVELS.index, default="public")


def route(
    prompt: str,
    config,
    adapters,
    registry=None,
    *,
    role: str = "coding",
    mode: str = "auto",
    provider: str | None = None,
    model: str | None = None,
    allow_paid: bool = False,
    from_repository: bool = False,
    context_chars: int = 0,
    history: dict | None = None,
    need_edit: bool = False,
    exclude: tuple = (),
    content_level: str | None = None,
    requires: tuple = (),
    candidates: tuple[str, ...] | None = None,
) -> Decision:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    sig = signals(prompt, from_repository=from_repository, context_chars=context_chars)
    if content_level and raise_level(sig.sensitivity, content_level) != sig.sensitivity:
        sig.sensitivity = raise_level(sig.sensitivity, content_level)
        sig.sensitivity_reasons = (*sig.sensitivity_reasons, f"attached context is {content_level}")
    expl = [
        f"request: {sig.intent}, {sig.complexity}, risk {sig.risk}, sensitivity {sig.sensitivity}"
        + (f" ({'; '.join(sig.sensitivity_reasons)})" if sig.sensitivity_reasons else "")
    ]
    eff_mode = auto_mode(sig) if mode == "auto" else mode
    if mode == "auto":
        expl.append(f"auto mode chose {eff_mode}")
    spec = SimpleNamespace(allow_paid=allow_paid, provider=None, reviewer=None)
    policy = project_policy(config)
    task_class = f"{sig.intent}:{sig.complexity}"

    unattended_ok = (
        set(config.table("routing_policy").get("allow_unattended", [])) if hasattr(config, "table") else set()
    )

    def check(name: str, explicit: bool = False) -> str | None:
        if name not in config.providers or name not in adapters:
            return f"{name} is not configured"
        un = adapters[name].declared().get("unattended") if hasattr(adapters[name], "declared") else None
        if not explicit and name not in unattended_ok and (un is None or un.status != SUPPORTED):
            return f"{name}: unattended use is not verified (name it explicitly or list it in allow_unattended)"
        if name in exclude:
            return f"{name} is excluded"
        if need_edit and not getattr(adapters[name], "can_edit", False):
            return f"{name} cannot edit files"
        lacking = capabilities.missing(adapters[name], requires, config)
        if lacking:
            return f"{name} lacks {', '.join(lacking)}"
        if not router.eligible(name, adapters, config, spec):
            pc, ad = config.providers[name], adapters[name]
            if (pc.paid or ad.paid) and not allow_paid:
                return f"{name} is paid and the task does not allow paid use"
            return f"{name} is switched off or not installed"
        dclass = _data_class(name, config, adapters)
        if dclass == "paid_api" and not allow_paid:
            return f"{name} has data class paid_api and the task does not allow paid use"
        ok, why = allowed(sig.sensitivity, dclass, policy)
        return None if ok else why

    if provider:
        why = check(provider, explicit=True)
        if why:
            return Decision(None, None, None, eff_mode, sig, expl + [f"explicit choice {provider}: {why}"], why)
        names = [provider]
        expl.append(f"explicit choice: {provider}")
    else:
        names = list(dict.fromkeys(candidates if candidates is not None else config.routing.get(role, [])))
        if not names and candidates is None:
            names = [n for n, pc in config.providers.items() if pc.role == role]
        skipped = []
        kept = []
        for n in names:
            why = check(n)
            (skipped if why else kept).append(f"{n}: {why}" if why else n)
        if skipped:
            expl.append("skipped " + "; ".join(skipped))
        names = kept
        if not names:
            reason = f"no eligible provider for role '{role}'" + (f" ({'; '.join(skipped)})" if skipped else "")
            return Decision(None, None, None, eff_mode, sig, expl, reason)
        names, note = _history_order(names, history, task_class)
        if note:
            expl.append(note)
    chosen = names[0]

    chosen_model = model
    if not chosen_model and registry is not None and eff_mode != "manual":
        profiles = config.table("routing_models").get(chosen, {})
        candidate = profiles.get(eff_mode) if isinstance(profiles, dict) else None
        if isinstance(candidate, str):
            registered = registry.get(chosen, candidate)
            if registered is not None and registered.usable():
                chosen_model = candidate
                expl.append(f"{eff_mode} model profile requested {chosen}/{candidate}")
            else:
                expl.append(f"{eff_mode} model profile skipped {chosen}/{candidate}; no enabled registry entry")
    if not chosen_model:
        extra = config.providers[chosen].extra
        cm = extra.get("model")
        chosen_model = cm if isinstance(cm, str) and cm and cm.lower() not in ("auto", "default") else None
    rec = registry.get(chosen, chosen_model) if registry is not None and chosen_model else None
    if rec is not None and not rec.usable():
        why = f"model {chosen}/{chosen_model} is {rec.lifecycle} and {'enabled' if rec.enabled else 'not enabled'}"
        return Decision(None, None, None, eff_mode, sig, expl + [why], why)

    effort = None
    if eff_mode != "manual":
        wanted = _profiles(config).get(chosen, {}).get(eff_mode)
        cap = adapters[chosen].declared().get("reasoning")
        levels = rec.reasoning_levels if rec is not None else None
        if wanted is None:
            expl.append(f"{chosen} has no reasoning profile for {eff_mode}; provider default")
        elif cap is None or cap.status != SUPPORTED or (cap.values and wanted not in cap.values):
            expl.append(f"{chosen} does not declare support for level {wanted!r}; provider default")
        elif levels and wanted not in levels:
            expl.append(f"{chosen}/{chosen_model}: level {wanted!r} not listed by the model; provider default")
        else:
            effort = wanted
    expl.append(
        f"chose {chosen}" + (f" / {chosen_model}" if chosen_model else "") + (f", effort {effort}" if effort else "")
    )
    return Decision(chosen, chosen_model, effort, eff_mode, sig, expl)


ESCALATION_REASONS = ("acceptance_failed", "tests_failed", "missing_capability", "context_exceeded", "history")
_LADDER = ("eco", "fast", "balanced", "deep")


def escalate(decision: Decision, reason: str, prompt: str, config, adapters, registry=None, **kw) -> Decision:
    """One bounded step up: a deeper mode on the same provider first, then another provider only on an approved route.

    Returns a refused Decision (with the reason) when the bound is reached or approval is needed.
    """
    if reason not in ESCALATION_REASONS:
        raise ValueError(f"reason must be one of {', '.join(ESCALATION_REASONS)}")
    policy = config.table("routing_policy") if hasattr(config, "table") else {}
    max_steps = int(policy.get("max_escalations", DEFAULT_MAX_ESCALATIONS))
    steps = decision.escalations + 1
    if steps > max_steps:
        why = f"escalation limit {max_steps} reached"
        return Decision(None, None, None, decision.mode, decision.signals, decision.explanation + [why], why, steps)
    mode = decision.mode if decision.mode in _LADDER else "balanced"
    if mode != "deep" and reason != "missing_capability":
        nxt = _LADDER[_LADDER.index(mode) + 1]
        d = route(prompt, config, adapters, registry, mode=nxt, provider=decision.provider, model=decision.model, **kw)
        d.escalations = steps
        d.explanation.append(f"escalation {steps}/{max_steps} ({reason}): {mode} -> {nxt} on {decision.provider}")
        return d
    approved = [p for p in policy.get("cross_provider", []) if p != decision.provider]
    if not approved:
        why = f"escalating to another provider needs owner approval ({reason})"
        return Decision(None, None, None, decision.mode, decision.signals, decision.explanation + [why], why, steps)
    kw = {k: v for k, v in kw.items() if k != "exclude"}
    for name in approved:
        d = route(prompt, config, adapters, registry, mode="deep", provider=name, **kw)
        if not d.refused:
            d.escalations = steps
            d.explanation.append(f"escalation {steps}/{max_steps} ({reason}): {decision.provider} -> {name} (approved)")
            return d
    why = "no approved provider is eligible for escalation"
    return Decision(None, None, None, decision.mode, decision.signals, decision.explanation + [why], why, steps)
