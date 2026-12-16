"""Model benchmark (M2 Phase 4): per provider/model/effort profiles from the ledger, and a capped live harness.

Profiles come from ledger v4 rows only. Token figures follow the ledger's normalized semantics (input excludes cache
reads; output includes reasoning). Rows from different adapter kinds (CLI agents vs HTTP APIs) are never pooled:
a CLI agent's tokens include its own tool loop, an API call's do not.

The harness runs read-only scenarios with a hard call cap, records each call with its conditions (versions, OS,
scenario, effort), and checks success with a deterministic validator (`expect` substrings). It never enables a
paid provider and never runs a provider whose unattended use is not verified unless named.
"""

from __future__ import annotations

import json
import platform
import statistics
import time
import tomllib
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .adapters import RunRequest
from .adapters.contract import SUPPORTED, probe_version
from .registry import RegistryError, data_class_for
from .sensitivity import allowed, classify, project_policy
from .spec import TaskSpec
from .usage import run_facts

CLI_KINDS = ("claude", "codex", "agy")
BENCH_TAG = "benchmark"


def adapter_kind(provider: str, config) -> str:
    pc = config.providers.get(provider)
    ptype = ((pc.extra if pc else {}) or {}).get("type") or provider
    return "cli" if ptype in CLI_KINDS else "api"


def _median(vals):
    vals = [v for v in vals if v is not None]
    return round(statistics.median(vals), 3) if vals else None


def profiles(ledger, config) -> list[dict]:
    """One profile per (adapter kind, provider, model, effort, task class)."""
    rows = ledger.db.execute(
        "SELECT u.*, s.status AS step_status, t.status AS task_status FROM usage u "
        "LEFT JOIN steps s ON s.id = u.step_id LEFT JOIN tasks t ON t.id = u.task_id"
    ).fetchall()
    groups: dict[tuple, list] = {}
    for r in rows:
        key = (adapter_kind(r["provider"], config), r["provider"], r["model"], r["effort"], r["task_class"])
        groups.setdefault(key, []).append(r)
    out = []
    for (kind, prov, model, effort, tclass), rs in sorted(groups.items(), key=lambda kv: [str(x) for x in kv[0]]):
        measured = [r for r in rs if r["measured"]]
        succ = [r for r in rs if r["step_status"] in ("done", "passed")]
        costs = [r["cost_usd"] for r in rs if r["cost_usd"] is not None]
        out.append(
            {
                "adapter_kind": kind,
                "provider": prov,
                "model": model,
                "effort": effort,
                "task_class": tclass,
                "runs": len(rs),
                "measured_runs": len(measured),
                "unmeasured_runs": len(rs) - len(measured),
                "success_rate": round(len(succ) / len(rs), 3) if rs else None,
                "median_input_tokens": _median([r["input_tokens"] for r in measured]),
                "median_output_tokens": _median([r["output_tokens"] for r in measured]),
                "median_cache_read_tokens": _median([r["cache_read_tokens"] for r in measured]),
                "median_reasoning_tokens": _median([r["reasoning_tokens"] for r in measured]),
                "median_ttfo_s": _median([r["ttfo_s"] for r in rs]),
                "median_duration_s": _median([r["duration_s"] for r in rs]),
                "reported_cost_usd": round(sum(costs), 6) if costs else None,
                "cost_known_runs": len(costs),
                "token_semantics": "ledger v3+ normalized; input excludes cache reads",
            }
        )
    return out


def routing_history(ledger, config) -> dict:
    """{(provider, task_class): {"runs", "success"}} for routing_policy; measured rows only (spec 2A.6)."""
    out: dict = {}
    for p in profiles(ledger, config):
        if not p["task_class"] or not p["measured_runs"]:
            continue
        h = out.setdefault((p["provider"], p["task_class"]), {"runs": 0, "success": 0})
        h["runs"] += p["measured_runs"]
        h["success"] += round((p["success_rate"] or 0) * p["measured_runs"])
    return out


@dataclass
class Scenario:
    id: str
    prompt: str
    expect: list[str] = field(default_factory=list)
    task_class: str = "chat:text"
    effort: str | None = None


def load_scenarios(path: Path) -> list[Scenario]:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    out = []
    for raw in data.get("scenario", []):
        out.append(
            Scenario(
                id=str(raw["id"]),
                prompt=str(raw["prompt"]),
                expect=[str(x) for x in raw.get("expect", [])],
                task_class=str(raw.get("task_class", "chat:text")),
                effort=raw.get("effort"),
            )
        )
    if not out:
        raise ValueError(f"{path}: no [[scenario]] entries")
    return out


def run_benchmark(
    ledger, config, adapters, scenarios, providers, runs: int, max_calls: int, named: bool = False, on_line=print
) -> dict:
    """Run each scenario `runs` times per provider, read-only, never more than `max_calls` calls in total."""
    if max_calls <= 0:
        raise ValueError("max_calls must be positive")
    bench_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    rec = TaskSpec(id=f"bench-{bench_id}", objective="Benchmark run", kind="research", tags=[BENCH_TAG])
    ledger.create_task(rec, status="completed")
    calls, results, skipped = 0, [], []
    for prov in providers:
        ad = adapters.get(prov)
        pc = config.providers.get(prov)
        if ad is None or pc is None:
            skipped.append(f"{prov}: not configured")
            continue
        if not pc.enabled:
            skipped.append(f"{prov}: switched off")
            continue
        try:
            dclass = data_class_for(prov, pc, ad)
        except RegistryError as exc:
            skipped.append(f"{prov}: {exc}")
            continue
        if pc.paid or ad.paid or dclass == "paid_api":
            skipped.append(f"{prov}: paid providers are never benchmarked automatically")
            continue
        un = ad.declared().get("unattended")
        if not named and (un is None or un.status != SUPPORTED):
            skipped.append(f"{prov}: unattended use not verified")
            continue
        if not ad.available():
            skipped.append(f"{prov}: not available")
            continue
        conditions = {
            "version": probe_version(ad.binary),
            "os": platform.platform(),
            "python": platform.python_version(),
            "kind": adapter_kind(prov, config),
        }
        for sc in scenarios:
            ok, why = allowed(classify(sc.prompt).level, dclass, project_policy(config))
            if not ok:
                skipped.append(f"{prov} {sc.id}: {why}")
                continue
            for i in range(runs):
                if calls >= max_calls:
                    skipped.append(f"call cap {max_calls} reached")
                    return _summary(bench_id, results, skipped, calls)
                calls += 1
                step = ledger.start_step(rec.id, f"bench:{sc.id}", i + 1, prov)
                req = RunRequest(
                    prompt=sc.prompt,
                    workdir=config.root,
                    read_only=True,
                    max_turns=1,
                    timeout_s=60 * pc.timeout_minutes,
                    model=pc.extra.get("model"),
                    effort=sc.effort,
                    tools="",
                )
                res = ad.run(req)
                passed = bool(res.ok) and all(e.lower() in (res.text or "").lower() for e in sc.expect)
                ledger.record_usage(
                    rec.id,
                    step,
                    prov,
                    res.usage,
                    model=res.model,
                    usage_raw=res.usage_raw,
                    **ad.accounting(),
                    facts=run_facts(req, res, mode="benchmark", task_class=sc.task_class),
                )
                ledger.finish_step(step, "done" if passed else "failed", detail=res.error)
                ledger.event(rec.id, "benchmark.call", scenario=sc.id, provider=prov, passed=passed, **conditions)
                results.append({"scenario": sc.id, "provider": prov, "run": i + 1, "passed": passed})
                on_line(f"{prov} {sc.id} #{i + 1}: {'pass' if passed else 'fail'}")
    return _summary(bench_id, results, skipped, calls)


def _summary(bench_id, results, skipped, calls) -> dict:
    return {"bench_id": bench_id, "calls": calls, "results": results, "skipped": skipped}


def dumps(obj) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, default=str)
