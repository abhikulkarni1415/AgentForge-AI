"""Adaptive context and knowledge retrieval (M4 Phase 6): evidence-based retrieval recommendations.

Builds on M2 retrieval (`index.retrieve`, `context.compose`) and M3 GraphRAG. Experience rows record which
strategy was used (`retrieval_strategy`: lexical, symbol, graph, memory, hybrid, none), the context size, and
optional per-task context feedback (`context_feedback`: references marked irrelevant or missing, from the owner or a
reviewer). From that this module recommends:

- a strategy per task class (falls back to `hybrid`, the M3 default, without enough evidence);
- a context budget (median size of verified successes, never below `MIN_BUDGET_CHARS`);
- references that were repeatedly irrelevant (to rank lower, never to delete) and repeatedly missing (to add);
- a task-specific context template that always keeps the protected kinds (security, constraints, acceptance,
  errors, evidence, decisions, approvals) whatever the budget;
- stale-evidence rejection: items marked stale by GraphRAG are dropped from the recommendation.

Nothing here deletes original evidence or edits M2/M3 retrieval code. Deeper token work is M5 (see the backlog).
"""

from __future__ import annotations

from collections import Counter

from .context import PROTECTED
from .experience import RETRIEVAL_STRATEGIES
from .learnstats import DEFAULT_MIN_SAMPLES, Tally, better, wilson

DEFAULT_STRATEGY = "hybrid"
MIN_BUDGET_CHARS = 1500
MAX_BUDGET_CHARS = 12_000
REPEAT = 3
TEMPLATES = {
    "code": ["symbol", "graph", "lexical", "memory"],
    "text": ["memory", "lexical"],
}


def strategy_stats(store, task_class: str | None = None) -> dict[str, Tally]:
    out: dict[str, Tally] = {}
    for e in store.eligible(task_class=task_class):
        if e.retrieval_strategy in RETRIEVAL_STRATEGIES:
            out.setdefault(e.retrieval_strategy, Tally()).add(e)
    return out


def recommend_strategy(store, task_class: str, min_samples: int = DEFAULT_MIN_SAMPLES) -> dict:
    stats = strategy_stats(store, task_class)
    ev = {s: t.to_dict(min_samples) for s, t in stats.items()}
    enough = [s for s, t in stats.items() if t.n >= min_samples]
    if not enough:
        return {"task_class": task_class, "strategy": DEFAULT_STRATEGY, "fallback": True, "evidence": ev}
    best = max(enough, key=lambda s: wilson(stats[s].successes, stats[s].n)[0])
    base = stats.get(DEFAULT_STRATEGY)
    if best != DEFAULT_STRATEGY and (base is None or base.n < min_samples):
        return {
            "task_class": task_class,
            "strategy": DEFAULT_STRATEGY,
            "fallback": True,
            "candidate": best,
            "why": f"{best} can't be compared: {DEFAULT_STRATEGY} has too few verified outcomes",
            "evidence": ev,
        }
    if best != DEFAULT_STRATEGY and not better(stats[best], base, min_samples):
        return {
            "task_class": task_class,
            "strategy": DEFAULT_STRATEGY,
            "fallback": True,
            "why": f"{best} is not clearly better than {DEFAULT_STRATEGY}",
            "evidence": ev,
        }
    return {"task_class": task_class, "strategy": best, "fallback": False, "evidence": ev}


def recommend_budget(store, task_class: str, strategy: str | None = None, min_samples=DEFAULT_MIN_SAMPLES) -> dict:
    """Context budget from verified successes of this task class (and strategy, when given)."""
    sizes = sorted(
        e.context_chars
        for e in store.eligible(task_class=task_class)
        if e.outcome == "verified_success"
        and e.context_chars is not None
        and (strategy is None or e.retrieval_strategy == strategy)
    )
    if len(sizes) < min_samples:
        return {"task_class": task_class, "budget_chars": None, "fallback": True, "samples": len(sizes)}
    med = sizes[len(sizes) // 2]
    p90 = sizes[min(len(sizes) - 1, int(len(sizes) * 0.9))]
    budget = max(MIN_BUDGET_CHARS, min(MAX_BUDGET_CHARS, p90))
    return {
        "task_class": task_class,
        "budget_chars": budget,
        "median_success_chars": med,
        "p90_success_chars": p90,
        "fallback": False,
        "samples": len(sizes),
        "note": "protected items are always kept, even above this budget",
    }


def context_signals(store, task_class: str | None = None) -> dict:
    """References repeatedly marked irrelevant or missing in this project's eligible experience."""
    irrelevant, missing = Counter(), Counter()
    for e in store.eligible(task_class=task_class):
        fb = e.context_feedback or {}
        irrelevant.update(set(fb.get("irrelevant", [])))
        missing.update(set(fb.get("missing", [])))
    return {
        "rank_lower": sorted(r for r, n in irrelevant.items() if n >= REPEAT),
        "always_include": sorted(r for r, n in missing.items() if n >= REPEAT),
        "note": "irrelevant references are ranked lower, never deleted",
    }


def template(task_class: str, store=None) -> dict:
    intent = (task_class or "text:normal").split(":")[0]
    order = list(TEMPLATES.get(intent, TEMPLATES["text"]))
    rec = recommend_strategy(store, task_class) if store is not None else {"strategy": DEFAULT_STRATEGY}
    return {
        "task_class": task_class,
        "strategy": rec["strategy"],
        "source_order": order,
        "protected_kinds": sorted(PROTECTED),
        "fallback": "M2 lexical retrieval when the graph or index is unavailable",
    }


def apply_signals(items: list[dict], signals: dict) -> list[dict]:
    """Reorder retrieved items: stale ones are dropped, repeatedly irrelevant ones go last, protected stay first.

    `items` are dicts with at least `ref` and optionally `kind` and `status`. Returns a new list; input untouched.
    """
    low = set(signals.get("rank_lower", []))
    keep = [dict(i) for i in items if i.get("status") != "stale" or i.get("kind") in PROTECTED]
    for i in keep:
        i["rank"] = 0 if i.get("kind") in PROTECTED else (2 if i.get("ref") in low else 1)
    return sorted(keep, key=lambda i: i["rank"])


def missing_required(evidence_refs: list[str], signals: dict) -> list[str]:
    have = set(evidence_refs)
    return [r for r in signals.get("always_include", []) if r not in have]
