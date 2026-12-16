"""Helpers for M4 tests: ledger tasks shaped like real M1 runner output. Synthetic data, clearly labelled."""

from __future__ import annotations

from conftest import make_config

from agentforge.spec import TaskSpec
from agentforge.usage import Usage


def project(tmp_path, extra=""):
    root = tmp_path / "proj"
    root.mkdir(parents=True, exist_ok=True)
    return (root, *make_config(root, extra))


def add_task(
    led,
    tid,
    *,
    objective="fix the add function in src/calc.py",
    gates=(True,),
    review="done",
    status="awaiting_approval",
    provider="author",
    model="m1",
    effort="medium",
    task_class="code:normal",
    tokens=(100, 50),
    attempts=1,
    error="",
    kind="coding",
):
    led.create_task(TaskSpec(id=tid, objective=objective, kind=kind, acceptance=["pytest -q"]))
    sid = None
    for a in range(1, attempts + 1):
        sid = led.start_step(tid, "author", a, provider)
        last = a == attempts
        led.finish_step(sid, "done" if (last and not error) else "failed", detail=None if last and not error else error)
        led.record_usage(
            tid,
            sid,
            provider,
            Usage(*tokens),
            model=model,
            facts={"effort": effort, "task_class": task_class, "duration_s": 2.0},
        )
    if gates is not None:
        gid = led.start_step(tid, "gates", attempts)
        for i, ok in enumerate(gates):
            led.record_gate(tid, gid, f"g{i}", "pytest -q", 0 if ok else 1, "" if ok else "AssertionError", 0.1)
        led.finish_step(gid, "done" if all(gates) else "failed")
    if review is not None:
        rid = led.start_step(tid, "review", attempts, "reviewer")
        led.finish_step(rid, review, detail="approve" if review == "done" else "request changes: wrong result")
    led.update_task(tid, status=status)
    return tid
