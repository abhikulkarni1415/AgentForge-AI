"""Evaluation, ablation and break-even (M2 Phases 13-14).

Two kinds of measurement, never mixed:

- **Offline** (`offline_eval`): no provider calls. Measures what Nexora controls: the size of the context it composes
  (estimated tokens) against a naive prompt that pastes the named files, retrieval accuracy against expected
  files/symbols, index build and update time, and cache lookup overhead. This is *context reduction*, not net token
  savings.
- **Live** (`live_eval`): read-only `ask` requests per arm (A-G), with a hard call cap. Run on the owner's machine.
  Reported per adapter kind (CLI and API separately), measured runs only; unmeasured runs are counted and excluded;
  provider cache reads are not counted as Nexora savings (ledger input tokens already exclude them).

Arms: A direct provider (owner's bench scripts, outside this module), B M1 behaviour (all M2 stages off),
C routing, D routing + retrieval/index, E D + memory + cache, F E + compaction controller, G complete M2.
"""

from __future__ import annotations

import statistics
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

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
    pipeline_factory, tasks: list[EvalTask], arm: str, max_calls: int, on_line=print, provider: str | None = None
) -> dict:
    """Run tasks through `ask` for one arm. `pipeline_factory(overrides)` builds a Pipeline.

    `provider` pins one provider for every arm (same-model comparison); without it routing chooses. Calls are
    counted from what the pipeline actually sent, and each task may use only the calls still left under the cap.
    """
    if arm not in ARMS:
        raise ValueError(f"arm must be one of {', '.join(ARMS)} (arm A is the owner's direct bench script)")
    if max_calls <= 0:
        raise ValueError("max_calls must be positive")
    pipe = pipeline_factory(ARMS[arm])
    results, calls = [], 0
    for t in tasks:
        if calls >= max_calls:
            on_line(f"call cap {max_calls} reached")
            break
        rep = pipe.ask(t.prompt, session=f"eval-{arm}-{t.id}", provider=provider, max_calls=max_calls - calls)
        calls += rep.calls
        passed = rep.ok and all(x.lower() in (rep.text or "").lower() for x in t.expect_text)
        results.append(
            {
                "task": t.id,
                "arm": arm,
                "passed": passed,
                "provider": rep.provider,
                "input_tokens": rep.usage.get("input_tokens"),
                "output_tokens": rep.usage.get("output_tokens"),
                "measured": rep.usage.get("input_tokens") is not None and rep.usage.get("output_tokens") is not None,
                "cache": rep.cache,
                "escalations": rep.escalations,
                "calls": rep.calls,
            }
        )
        on_line(f"{arm} {t.id}: {'pass' if passed else 'fail'}")
    return {"arm": arm, "calls": calls, "results": results}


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
        if not r["measured"]:
            a["unmeasured_excluded"] += 1
            continue
        tok = (r["input_tokens"] or 0) + (r["output_tokens"] or 0)
        if r["passed"]:
            a["verified"] += 1
            a["tokens"] += tok
        else:
            a["failed"] += 1
            a["failed_tokens"] += tok
    for a in out.values():
        total = a["tokens"] + a["failed_tokens"]
        a["tokens_per_verified_task"] = round(total / a["verified"]) if a["verified"] else None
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
