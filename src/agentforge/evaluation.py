"""Evaluation, ablation and break-even (M2 Phases 13-14).

Two kinds of measurement, never mixed:

- **Offline** (`offline_eval`): no provider calls. Measures what Nexora controls: the size of the context it composes
  (estimated tokens) against a naive prompt that pastes the named files, retrieval accuracy against expected
  files/symbols, index build and update time, and cache lookup overhead. This is *context reduction*, not net token
  savings.
- **Live** (`live_eval`): direct provider execution or read-only `ask` with a hard call cap. The report keeps
  per-attempt provider usage, including cache traffic, and records the time of local answer validation.

Arms: A direct provider adapter with the unmodified prompt, B M1 behaviour (all M2 stages off),
C routing, D routing + retrieval/index, E D + memory + cache, F E + compaction controller, G complete M2.
"""

from __future__ import annotations

import statistics
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from .cache import AnalysisCache
from .context import estimate_tokens
from .index import Index, Policy, retrieve

ARMS = {
    "B": {"routing": False, "retrieval": False, "memory": False, "cache": False, "compaction": False, "skills": False},
    "C": {"routing": True, "retrieval": False, "memory": False, "cache": False, "compaction": False, "skills": False},
    "D": {"routing": True, "retrieval": True, "memory": False, "cache": False, "compaction": False, "skills": False},
    "E": {"routing": True, "retrieval": True, "memory": True, "cache": True, "compaction": False, "skills": False},
    "F": {"routing": True, "retrieval": True, "memory": True, "cache": True, "compaction": True, "skills": False},
    "G": {"routing": True, "retrieval": True, "memory": True, "cache": True, "compaction": True, "skills": True},
}


@dataclass
class EvalTask:
    id: str
    prompt: str
    category: str = "explanation"
    files: list[str] = field(default_factory=list)  # files a naive prompt would paste
    expect_files: list[str] = field(default_factory=list)  # retrieval must find these
    expect_text: list[str] = field(default_factory=list)  # live answers must contain these


def load_tasks(path: Path) -> list[EvalTask]:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    tasks = []
    for t in data.get("task", []):
        tasks.append(
            EvalTask(
                id=str(t["id"]),
                prompt=str(t["prompt"]),
                category=str(t.get("category", "explanation")),
                files=[str(x) for x in t.get("files", [])],
                expect_files=[str(x) for x in t.get("expect_files", [])],
                expect_text=[str(x) for x in t.get("expect_text", [])],
            )
        )
    if not tasks:
        raise ValueError(f"{path}: no [[task]] entries")
    return tasks


def offline_eval(root: Path, tasks: list[EvalTask], state_dir: Path, ledger=None, exclude=()) -> dict:
    """`exclude`: paths kept out of the index, such as the tasks file itself (no answer leakage)."""
    root = Path(root).resolve()
    policy = Policy()
    policy.exclude += list(exclude)
    idx = Index(Path(state_dir) / "eval-index.sqlite3", policy)
    try:
        t0 = time.monotonic()
        idx.clear()
        initial = idx.update(root)
        initial_s = time.monotonic() - t0
        t1 = time.monotonic()
        idx.update(root)
        incremental_s = time.monotonic() - t1
        rows, found, wanted = [], 0, 0
        for t in tasks:
            naive = t.prompt + "\n\n" + "\n\n".join(_read(root / f) for f in t.files)
            hits = retrieve(idx, root, t.prompt, limit=6, max_lines=60)
            composed = t.prompt + "\n\n" + "\n\n".join(f"{h.provenance()}\n{h.text}" for h in hits)
            got = {h.path for h in hits}
            ok = [f for f in t.expect_files if f in got]
            found += len(ok)
            wanted += len(t.expect_files)
            n_tok, c_tok = estimate_tokens(naive), estimate_tokens(composed)
            rows.append(
                {
                    "task": t.id,
                    "category": t.category,
                    "naive_est_tokens": n_tok,
                    "m2_est_tokens": c_tok,
                    "reduction": round(1 - c_tok / n_tok, 3) if n_tok and t.files else None,
                    "retrieval_recall": round(len(ok) / len(t.expect_files), 3) if t.expect_files else None,
                    "missed": [f for f in t.expect_files if f not in got],
                }
            )
    finally:
        idx.close()
    cache_overhead = None
    if ledger is not None:
        c = AnalysisCache(ledger, root)
        t2 = time.monotonic()
        for t in tasks:
            c.get("analysis", t.prompt, t.files, eval="offline")
        cache_overhead = round((time.monotonic() - t2) / max(1, len(tasks)) * 1000, 2)
    reductions = [r["reduction"] for r in rows if r["reduction"] is not None]
    return {
        "kind": "offline context reduction (estimated tokens; not net token savings)",
        "tasks": rows,
        "median_reduction": round(statistics.median(reductions), 3) if reductions else None,
        "retrieval_recall": round(found / wanted, 3) if wanted else None,
        "index": {
            "files": initial["files"],
            "initial_s": round(initial_s, 3),
            "incremental_s": round(incremental_s, 3),
            "db_bytes": initial["db_bytes"],
        },
        "cache_lookup_ms": cache_overhead,
    }


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def live_eval(
    pipeline_factory,
    tasks: list[EvalTask],
    arm: str,
    max_calls: int,
    on_line=print,
    provider: str | None = None,
    model: str | None = None,
    mode: str = "auto",
) -> dict:
    """Run one arm with a hard call cap. Pin a provider and model and use manual mode to hold routing fixed."""
    if arm != "A" and arm not in ARMS:
        raise ValueError(f"arm must be one of A, {', '.join(ARMS)}")
    if arm == "A" and not provider:
        raise ValueError("the direct arm needs --provider")
    if max_calls <= 0:
        raise ValueError("max_calls must be positive")
    pipe = pipeline_factory(ARMS.get(arm, ARMS["B"]))
    if arm not in ("A", "G"):
        pipe.f3["graph"] = False
    session = f"eval-{arm}-{uuid4().hex[:12]}"
    results, calls = [], 0
    for t in tasks:
        if calls >= max_calls:
            on_line(f"call cap {max_calls} reached")
            break
        started = time.perf_counter()
        if arm == "A":
            rep = _direct(pipe, t.prompt, provider, model)
        else:
            rep = pipe.ask(t.prompt, session=session, provider=provider, model=model, mode=mode, max_calls=1)
        validation_started = time.perf_counter()
        passed = rep.ok and bool(t.expect_text) and all(x.lower() in (rep.text or "").lower() for x in t.expect_text)
        validation_s = time.perf_counter() - validation_started
        calls += rep.calls
        usages = [a["usage"] for a in rep.attempts]

        totals = {}
        for token_field in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
            values = [u.get(token_field) for u in usages]
            complete = len(values) == rep.calls and all(v is not None for v in values)
            totals[token_field] = sum(values) if complete else None
        input_tokens, output_tokens = totals["input_tokens"], totals["output_tokens"]
        measured = input_tokens is not None and output_tokens is not None and rep.calls > 0
        results.append(
            {
                "task": t.id,
                "arm": arm,
                "passed": passed,
                "provider": rep.provider,
                "model": rep.model,
                "input_tokens": input_tokens if rep.calls or rep.cache == "hit" else None,
                "output_tokens": output_tokens if rep.calls or rep.cache == "hit" else None,
                "cache_read_tokens": totals["cache_read_tokens"] if measured else None,
                "cache_write_tokens": totals["cache_write_tokens"] if measured else None,
                "measured": measured,
                "cache": rep.cache,
                "escalations": rep.escalations,
                "calls": rep.calls,
                "attempts": rep.attempts,
                "seconds": round(validation_started - started, 6),
                "validation_seconds": round(validation_s, 6),
                "checks": len(t.expect_text),
                "error": rep.error,
                "index": rep.context.get("index"),
                "graph": rep.context.get("graph"),
            }
        )
        on_line(f"{arm} {t.id}: {'pass' if passed else 'fail'}")
    return {"arm": arm, "calls": calls, "results": results}


def _direct(pipe, prompt, provider, model):
    from . import permissions
    from .adapters import RunRequest
    from .pipeline import Report
    from .routing_policy import route, signals
    from .sensitivity import redact

    rules = permissions.policy(pipe.config)
    decision = route(
        prompt,
        pipe.config,
        pipe.adapters,
        pipe.registry,
        mode="manual",
        provider=provider,
        model=model,
        from_repository=True,
        requires=permissions.requires(rules, read_only=True),
    )
    if decision.refused:
        return Report(False, provider=provider, error=decision.refused)
    adapter = pipe.adapters[provider]
    if not adapter.enforces_read_only:
        return Report(False, provider=provider, error="the provider cannot enforce read-only operation")
    pc = pipe.config.providers[provider]
    req = RunRequest(
        prompt,
        pipe.root,
        read_only=True,
        model=decision.model,
        effort=decision.effort,
        tools=None if signals(prompt).intent == "code" else "",
        max_turns=pc.max_turns,
        timeout_s=60 * pc.timeout_minutes,
    )
    permissions.apply(req, rules)
    started = time.perf_counter()
    res = adapter.run(req)
    return Report(
        res.ok,
        text=res.text,
        provider=provider,
        model=res.model or decision.model,
        error=redact(res.error),
        calls=1,
        attempts=[
            {
                "provider": provider,
                "model": res.model,
                "requested_model": req.model,
                "effort": req.effort,
                "ok": res.ok,
                "seconds": time.perf_counter() - started,
                "usage": res.usage.to_dict(),
            }
        ],
    )


def summarize(results: list[dict], adapter_kind_of) -> dict:
    """Per arm and adapter kind: verified tasks, measured tokens per verified task, failures and their cost."""
    out: dict = {}
    for r in results:
        prov = r["provider"] or "none"
        key = f"{r['arm']}/{adapter_kind_of(r['provider']) if r['provider'] else 'none'}/{prov}"
        a = out.setdefault(
            key, {"tasks": 0, "verified": 0, "failed": 0, "tokens": 0, "failed_tokens": 0, "unmeasured_excluded": 0}
        )
        a["tasks"] += 1
        a["verified" if r["passed"] else "failed"] += 1
        if not r["measured"]:
            a["unmeasured_excluded"] += 1
            continue
        tok = sum(r.get(k) or 0 for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"))
        if r["passed"]:
            a["tokens"] += tok
        else:
            a["failed_tokens"] += tok
    for a in out.values():
        total = a["tokens"] + a["failed_tokens"]
        a["tokens_per_verified_task"] = (
            round(total / a["verified"]) if a["verified"] and not a["unmeasured_excluded"] else None
        )
    return out


def break_even(investment_tokens: int | None, baseline_per_task: float | None, m2_per_task: float | None) -> dict:
    """Break-even tasks = investment / positive average net saving per task. Refuses when it is not meaningful."""
    if investment_tokens is None:
        return {"break_even_tasks": None, "reason": "M2 token investment is unknown (development usage not measured)"}
    if baseline_per_task is None or m2_per_task is None:
        return {"break_even_tasks": None, "reason": "no comparable measured runs"}
    saving = baseline_per_task - m2_per_task
    if saving <= 0:
        return {"break_even_tasks": None, "reason": f"no positive saving ({saving:+.0f} tokens per task)"}
    return {
        "break_even_tasks": round(investment_tokens / saving, 1),
        "saving_per_task": round(saving, 1),
        "saving_pct": round(saving / baseline_per_task * 100, 1),
    }
