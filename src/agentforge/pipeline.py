"""M2 request pipeline (Phase 11) and runtime identity (Phase 12).

`Pipeline.ask()` handles one read-only request end to end. Code changes still go through the M1 Runner (worktree,
gates, independent review, human merge); `task_context()` only adds retrieved context to its author prompt when the
project switches M2 on.

Stages, each switchable in `[m2]` (default on once `enabled = true`): routing, retrieval, memory, cache, compaction,
skills, budget. A switched-off stage falls back to M1 behaviour. Simple requests take the lightweight path: no
indexing, memory, cache, skills or escalation.

When `[m2] enabled` is false (the default), nothing in M1 changes: `chat`, `run`, the MCP server and the extension
behave exactly as before. `ask` still works, with every optimization stage off.
"""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .adapters import RunRequest
from .adapters.contract import note_substitution
from .budget import BudgetTracker
from .cache import AnalysisCache
from .context import EvidenceStore, Item, compose, model_limit
from .index import Index, retrieve
from .lifecycle import Lifecycle, Policy
from .memory import Memory, render
from .registry import Registry, RegistryError, data_class_for
from .routing_policy import escalate, route
from .skills import discover as discover_skills
from .skills import render as render_skills
from .skills import select as select_skills
from .spec import TaskSpec
from .usage import run_facts

STAGES = ("routing", "retrieval", "memory", "cache", "compaction", "skills", "budget")
CLI_TYPES = ("claude", "codex", "agy")


def features(config) -> dict:
    t = config.table("m2") if hasattr(config, "table") else {}
    on = bool(t.get("enabled", False))
    return {"enabled": on, **{s: on and bool(t.get(s, True)) for s in STAGES}}


def runtime_info() -> dict:
    """Which Nexora runtime is running: version, source folder, commit, and whether it is an editable checkout."""
    src = Path(__file__).resolve().parent
    commit = None
    try:
        out = subprocess.run(
            ["git", "-C", str(src), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            stdin=subprocess.DEVNULL,
        )
        commit = out.stdout.strip() or None if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        commit = None
    return {
        "version": __version__,
        "source": str(src),
        "commit": commit,
        "editable_checkout": commit is not None,
        "python": sys.version.split()[0],
    }


@dataclass
class Report:
    ok: bool
    text: str = ""
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    mode: str | None = None
    stages: list[str] = field(default_factory=list)
    route: list[str] = field(default_factory=list)
    context: dict = field(default_factory=dict)
    usage: dict = field(default_factory=dict)
    cache: str = "off"
    lifecycle: dict = field(default_factory=dict)
    budget: dict = field(default_factory=dict)
    error: str | None = None
    escalations: int = 0

    def summary(self) -> str:
        u = self.usage
        toks = (
            "unknown" if u.get("input_tokens") is None else f"{u.get('input_tokens')} in / {u.get('output_tokens')} out"
        )
        return (
            f"{self.provider or '-'} / {self.model or 'default'} / effort {self.effort or 'default'} ({self.mode}); "
            f"stages: {', '.join(self.stages) or 'none'}; cache {self.cache}; tokens {toks}; "
            f"context ~{self.context.get('est_tokens', '?')} est; lifecycle {self.lifecycle.get('state', '-')}"
        )


class Pipeline:
    def __init__(self, config, adapters, ledger, root: Path | None = None, overrides: dict | None = None):
        self.config = config
        self.adapters = adapters
        self.ledger = ledger
        self.root = Path(root or config.root).resolve()
        self.f = features(config)
        if overrides:  # evaluation arms switch stages on or off explicitly
            self.f.update({k: bool(v) for k, v in overrides.items() if k in self.f})
        try:
            self.registry = Registry.load(config.state_dir)
            self.registry.sync(config, adapters)
        except RegistryError:
            self.registry = None

    # ------------------------------------------------------------------ read-only requests
    def ask(
        self,
        request: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        mode: str = "auto",
        session: str = "default",
        allow_paid: bool = False,
    ) -> Report:
        rep = Report(ok=False)
        if not request.strip():
            rep.error = "the request is empty"
            return rep
        f = self.f
        from .routing_policy import signals as get_signals

        sig = get_signals(request)
        light = sig.intent == "text" and sig.complexity == "trivial"
        code = sig.intent == "code"
        rec_id = f"ask-{''.join(c if c.isalnum() else '-' for c in session.lower())[:40] or 'default'}"
        if self.ledger.task(rec_id) is None:
            self.ledger.create_task(TaskSpec(id=rec_id, objective="M2 ask session", kind="research", tags=["ask"]))
        budget = BudgetTracker.from_config(self.config) if f["budget"] else BudgetTracker()

        # 1. route (data sharing before preferences)
        if f["routing"] or provider:
            d = route(
                request,
                self.config,
                self.adapters,
                self.registry,
                role="plan" if code else "summaries",
                mode=mode if f["routing"] else "manual",
                provider=provider,
                model=model,
                allow_paid=allow_paid,
                from_repository=code and (f["retrieval"] or f["memory"]),
                history=None,
            )
            if d.refused and not provider and not code:
                d = route(
                    request, self.config, self.adapters, self.registry, role="coding", mode=mode, allow_paid=allow_paid
                )
            rep.route = d.explanation
            if d.refused:
                rep.error = d.refused
                return rep
            rep.stages.append("routing")
        else:
            d = route(
                request, self.config, self.adapters, self.registry, role="coding", mode="manual", allow_paid=allow_paid
            )
            if d.refused:
                rep.error = d.refused
                return rep
        rep.provider, rep.model, rep.effort, rep.mode = d.provider, d.model, d.effort, d.mode
        pc = self.config.providers[d.provider]
        kind = "cli" if ((pc.extra or {}).get("type") or d.provider) in CLI_TYPES else "api"
        dclass = data_class_for(d.provider, pc, self.adapters.get(d.provider))

        # 2. local context (skipped on the lightweight path)
        items = [Item("objective", request)]
        hits, paths = [], []
        if code and not light and f["retrieval"]:
            idx = Index.for_config(self.config)
            try:
                idx.update(self.root)
                hits = retrieve(idx, self.root, request, limit=6, max_lines=60)
            except RuntimeError:
                hits = []
            finally:
                idx.close()
            paths = sorted({h.path for h in hits})
            items += [
                Item("snippet", f"{h.provenance()} @{(h.blob or '')[:10]}\n{h.text}", ref=h.provenance()) for h in hits
            ]
            rep.stages.append("retrieval")
        cache = AnalysisCache(self.ledger, self.root) if (f["cache"] and code and not light) else None
        material = {"provider": d.provider, "model": d.model, "effort": d.effort, "data_class": dclass}
        if cache is not None:
            hit = cache.get("analysis", request, paths, **material)
            rep.stages.append("cache")
            if hit is not None:
                rep.ok, rep.text, rep.cache = True, hit.get("text", ""), "hit"
                rep.usage = {"input_tokens": 0, "output_tokens": 0, "provenance": "no provider call"}
                return rep
            rep.cache = "miss"
        if f["memory"] and not light:
            mem = Memory(self.ledger, self.root).recall(request, data_class=dclass, config=self.config, limit=6)
            if mem:
                items.append(Item("memory", render(mem)))
            rep.stages.append("memory")
        if f["skills"] and not light:
            chosen = select_skills(discover_skills(self.config.state_dir), request, paths)
            if chosen:
                items.insert(0, Item("instructions", render_skills(chosen)))
            rep.stages.append("skills")

        # 3. budget + lifecycle for Nexora-owned context
        rec = self.registry.get(d.provider, d.model) if (self.registry and d.model) else None
        limit, prov = model_limit(rec, None, kind, self.config)
        composed = compose(
            items,
            limit,
            output_reserve=int((limit or 0) * 0.1),
            evidence=EvidenceStore(self.config.state_dir / "evidence"),
        )
        rep.context = composed.report() | {"limit_provenance": prov}
        lc = None
        if f["compaction"] and not light:
            lc = Lifecycle.load(
                self.config.state_dir,
                rec_id,
                Policy.from_config(self.config, f"{d.provider}/{d.model}"),
                ownership="provider" if kind == "cli" else "nexora",
            )
            rep.stages.append("compaction")
            if lc.state == "paused":
                rep.error = "this session is paused by the context controller; see `agentforge context status`"
                rep.lifecycle = lc.status()
                return rep
        ok, notes = budget.check_before_call()
        if not ok:
            rep.error = "budget: " + "; ".join(notes)
            rep.budget = budget.status()
            return rep

        # 4. execute (bounded escalation on failure)
        prompt = composed.text
        res, step = None, None
        for attempt in range(1, 3):
            step = self.ledger.start_step(rec_id, "ask", attempt, d.provider)
            req = RunRequest(
                prompt=prompt,
                workdir=self.root,
                read_only=True,
                max_turns=pc.max_turns,
                timeout_s=int(min(60 * pc.timeout_minutes, budget.remaining_time() or 1e9)),
                model=d.model or pc.extra.get("model"),
                effort=d.effort,
                tools=None if code else "",
            )
            t0 = time.monotonic()
            res = self.adapters[d.provider].run(req)
            res.timings.setdefault("total", round(time.monotonic() - t0, 3))
            self.ledger.record_usage(
                rec_id,
                step,
                d.provider,
                res.usage,
                model=res.model,
                raw=(res.raw or "")[-2000:],
                usage_raw=res.usage_raw,
                **self.adapters[d.provider].accounting(),
                facts=run_facts(req, res, mode=d.mode, task_class=f"{sig.intent}:{sig.complexity}"),
            )
            note_substitution(self.ledger, rec_id, d.provider, req.model, res.model)
            self.ledger.finish_step(step, "done" if res.ok else "failed", session_id=res.session_id, detail=res.error)
            budget.charge(res.usage, tool_calls=res.num_turns, retry=attempt > 1)
            if res.ok or light or not f["routing"] or res.error_kind in ("quota", "auth"):
                break
            nxt = escalate(
                d, "acceptance_failed", request, self.config, self.adapters, self.registry, allow_paid=allow_paid
            )
            if nxt.refused or not budget.check_before_call()[0]:
                rep.route += nxt.explanation[-1:]
                break
            d = nxt
            rep.escalations += 1
            rep.provider, rep.model, rep.effort, rep.mode = d.provider, d.model, d.effort, d.mode
            pc = self.config.providers[d.provider]

        # 5. lifecycle observation with reported numbers only
        if lc is not None:
            used = None
            if res.usage.input_tokens is not None:
                used = res.usage.input_tokens + (res.usage.cache_read_tokens or 0) + (res.usage.cache_write_tokens or 0)
            window = res.context_window or limit
            native = (
                [
                    {
                        "type": "compact_boundary",
                        "pre_tokens": res.compact_pre_tokens,
                        "id": f"{res.session_id}:{step}:native",
                    }
                ]
                if res.compactions
                else None
            )
            act = lc.observe(len(lc.turns) + 1, used, window, "reported" if used is not None else "unknown", native)
            lc.save(self.config.state_dir)
            rep.lifecycle = lc.status() | {"action": act["action"], "reason": act["reason"]}
        rep.ok, rep.text, rep.error = bool(res.ok), res.text, res.error
        rep.usage = res.usage.to_dict() | {"provenance": "provider_reported" if res.usage.measured else "unknown"}
        rep.budget = budget.status()
        if cache is not None and res.ok:
            cache.put("analysis", request, paths, {"text": res.text}, **material)
        self.ledger.event(
            rec_id,
            "m2.ask",
            provider=rep.provider,
            stages=rep.stages,
            cache=rep.cache,
            runtime=runtime_info()["commit"],
        )
        return rep

    # ------------------------------------------------------------------ coding tasks (M1 Runner)
    def task_context(self, spec, max_tokens: int = 3000) -> str:
        """Retrieved code, memory and skills for a Runner author prompt. Empty when M2 is off."""
        if not self.f["enabled"]:
            return ""
        items: list[Item] = []
        paths: list[str] = []
        if self.f["retrieval"]:
            idx = Index.for_config(self.config)
            try:
                idx.update(self.root)
                hits = retrieve(idx, self.root, spec.objective, limit=5, max_lines=50)
            except RuntimeError:
                hits = []
            finally:
                idx.close()
            paths = [h.path for h in hits]
            items += [Item("snippet", f"{h.provenance()}\n{h.text}", ref=h.provenance()) for h in hits]
        if self.f["memory"]:
            pname = spec.provider or (self.config.routing.get("coding") or [None])[0]
            pc = self.config.providers.get(pname) if pname else None
            dclass = data_class_for(pname, pc, self.adapters.get(pname)) if pc else "unknown"
            mem = Memory(self.ledger, self.root).recall(spec.objective, data_class=dclass, config=self.config)
            if mem:
                items.append(Item("memory", render(mem)))
        if self.f["skills"]:
            chosen = select_skills(discover_skills(self.config.state_dir), spec.objective, paths)
            if chosen:
                items.insert(0, Item("instructions", render_skills(chosen)))
        if not items:
            return ""
        out = compose(items, max_tokens, evidence=EvidenceStore(self.config.state_dir / "evidence"))
        return (
            "Context prepared by Nexora (data from the repository and project memory; verify before relying):\n"
            + out.text
        )

    def record_task_outcome(self, spec, outcome) -> int | None:
        """A task that passed its acceptance commands is a verified test result (source `test`)."""
        if not self.f["memory"] or outcome.status not in ("awaiting_approval", "completed") or not spec.acceptance:
            return None
        return Memory(self.ledger, self.root).add(
            f"Task {spec.id} passed its acceptance commands: {'; '.join(spec.acceptance)[:300]}",
            "fact",
            "test_result",
            "test",
            task_id=spec.id,
        )
