"""Adaptive model intelligence (M4 Phase 5): evidence-based routing recommendations on top of M2 routing.

`profiles()` keeps runs apart by provider, model version, reasoning level, task class, domain and billing
mode, so runs under different conditions are never pooled there. Provider *ordering* (`recommend_provider`) compares
providers within one task class across that provider's models and levels (the decision being made is which provider
to ask); `recommend_effort` then compares levels within one provider. Only eligible experiences count
(ledger-derived and verified, with owner feedback applied); unverified results are not evidence either way.

How this reaches routing: `routing_policy.route()` (M2) already accepts a `history` that may reorder the eligible
providers. `history_for_route()` builds it from experience, but only entries with enough decided outcomes and a
statistically clear lead. Everything else falls back to the configured M2 order. route() keeps its own checks:
an explicit provider or model is never overridden, paid use still needs `allow_paid`, and the data-sharing rule
still filters providers before any reordering, so experience can't route private data to an unapproved provider.

The adaptive input is used by `ask` only when an *active*, owner-approved `model_routing` policy enables it (see
`m4.py`); otherwise the recommendation is shown as a shadow explanation and not applied.
"""

from __future__ import annotations

from .learnstats import DEFAULT_MIN_SAMPLES, Tally, better, wilson

PROFILE_KEYS = ("provider", "model", "effort", "task_class", "domain", "billing_mode")
_LADDER = ("low", "medium", "high")


def _key(e) -> tuple:
    return tuple(getattr(e, k) or "unknown" for k in PROFILE_KEYS)


def profiles(store, min_samples: int = DEFAULT_MIN_SAMPLES) -> list[dict]:
    groups: dict[tuple, Tally] = {}
    usage: dict[tuple, list] = {}
    for e in store.eligible():
        k = _key(e)
        groups.setdefault(k, Tally()).add(e)
        u = store.usage(e)
        if u.input_tokens is not None:
            usage.setdefault(k, []).append((u.input_tokens or 0) + (u.output_tokens or 0))
    out = []
    for k, t in sorted(groups.items()):
        toks = sorted(usage.get(k, []))
        out.append(
            dict(zip(PROFILE_KEYS, k, strict=True))
            | t.to_dict(min_samples)
            | {"median_tokens": toks[len(toks) // 2] if toks else None, "token_source": "ledger usage rows"}
        )
    return out


def _by(store, task_class: str, field_: str, **match) -> dict[str, Tally]:
    out: dict[str, Tally] = {}
    for e in store.eligible(task_class=task_class):
        if any(getattr(e, k) != v for k, v in match.items()):
            continue
        out.setdefault(getattr(e, field_) or "unknown", Tally()).add(e)
    return out


def recommend_provider(store, task_class: str, candidates: list[str], min_samples: int = DEFAULT_MIN_SAMPLES) -> dict:
    """Order `candidates` by verified experience for one task class, or say why the M2 order stays."""
    tallies = _by(store, task_class, "provider")
    stats = {c: tallies.get(c, Tally()) for c in candidates}
    short = [c for c, t in stats.items() if t.n < min_samples]
    base = {
        "task_class": task_class,
        "candidates": candidates,
        "evidence": {c: t.to_dict(min_samples) for c, t in stats.items()},
    }
    if len(candidates) < 2:
        return base | {"order": candidates, "applied_rule": "single candidate", "fallback": True}
    if short:
        return base | {
            "order": candidates,
            "fallback": True,
            "why": f"insufficient evidence for {', '.join(short)} (need {min_samples} decided outcomes each)",
        }
    # Start from the configured order; a provider moves ahead of another only when it is clearly better than
    # that provider (adjacent swaps), so any provider that ends up ahead of an earlier one has beaten it directly.
    # This keeps the order valid after route() filters some providers out.
    order = list(candidates)
    passes = []
    changed = True
    while changed:
        changed = False
        for i in range(len(order) - 1):
            a, b = order[i], order[i + 1]
            if better(stats[b], stats[a], min_samples):
                order[i], order[i + 1] = b, a
                passes.append(f"{b} lower bound {wilson(stats[b].successes, stats[b].n)[0]:.2f} > "
                              f"{a} rate {stats[a].successes / stats[a].n:.2f}")  # fmt: skip
                changed = True
    if order == candidates:
        return base | {"order": candidates, "fallback": True, "why": "no clear, statistically supported lead"}
    return base | {"order": order, "fallback": False, "why": "; ".join(dict.fromkeys(passes))}


def history_for_route(store, task_class: str, candidates: list[str], min_samples: int = DEFAULT_MIN_SAMPLES):
    """A `history` dict for routing_policy.route(), or None to keep the M2 order."""
    rec = recommend_provider(store, task_class, candidates, min_samples)
    if rec["fallback"]:
        return None, rec
    # route() sorts by success/runs; strictly decreasing values make it keep exactly the recommended order
    # (also among the providers that remain after its eligibility and data-sharing filters).
    hist = {(c, task_class): {"runs": 1000, "success": 1000 - i} for i, c in enumerate(rec["order"])}
    return hist, rec


def recommend_effort(store, task_class: str, provider: str, min_samples: int = DEFAULT_MIN_SAMPLES) -> dict:
    """Recommend a reasoning level for one provider: the lowest level whose verified record is not worse."""
    tallies = _by(store, task_class, "effort", provider=provider)
    known = [lv for lv in _LADDER if lv in tallies and tallies[lv].n >= min_samples]
    ev = {lv: t.to_dict(min_samples) for lv, t in tallies.items()}
    if not known:
        return {"provider": provider, "task_class": task_class, "effort": None, "fallback": True, "evidence": ev}
    best = max(known, key=lambda lv: wilson(tallies[lv].successes, tallies[lv].n)[0])
    for lv in known:  # cheapest level that isn't clearly worse than the best
        if not better(tallies[best], tallies[lv], min_samples):
            best = lv
            break
    return {"provider": provider, "task_class": task_class, "effort": best, "fallback": False, "evidence": ev}


def escalation_hint(store, task_class: str, provider: str, effort: str, min_samples=DEFAULT_MIN_SAMPLES) -> dict:
    """Suggest starting one level higher when the current level fails clearly more often than the next one."""
    if effort not in _LADDER or effort == _LADDER[-1]:
        return {"start_higher": False, "why": "no higher level"}
    nxt = _LADDER[_LADDER.index(effort) + 1]
    t = _by(store, task_class, "effort", provider=provider)
    a, b = t.get(nxt, Tally()), t.get(effort, Tally())
    if better(a, b, min_samples):
        return {"start_higher": True, "level": nxt, "why": f"{nxt} is clearly more reliable than {effort}"}
    return {"start_higher": False, "why": "insufficient or unclear evidence"}


def expectations(store, task_class: str, provider: str, model: str | None = None) -> dict:
    """Expected reliability, latency and usage for a choice, from verified experience only (None when unknown)."""
    rows = [p for p in profiles(store) if p["task_class"] == task_class and p["provider"] == provider]
    if model:
        rows = [p for p in rows if p["model"] == model]
    if not rows:
        return {"reliability": None, "median_duration_s": None, "median_tokens": None, "decided": 0}
    best = max(rows, key=lambda p: p["decided"])
    return {
        "reliability": best["success_rate"],
        "interval95": best["interval95"],
        "median_duration_s": best["median_duration_s"],
        "median_tokens": best["median_tokens"],
        "decided": best["decided"],
    }
