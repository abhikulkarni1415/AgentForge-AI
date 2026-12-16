"""Budgets (M2 Phase 4): separate dimensions, each hard or advisory, with honest enforcement.

Dimensions: `tokens` (observable input + output), `cost_usd`, `time_s`, `retries`, `tool_calls`, `quota`.

- Hard limits are checked **between** calls. No provider used here exposes exact token use before a call, so a
  token or cost limit can stop the next call but cannot cut a running one; `status()` says so.
- `time_s` is also passed to the provider call as a timeout, which is enforced.
- Unknown usage (None) is never counted as zero: the dimension becomes `unknown` and a hard limit on it blocks the
  next call only when the owner set `block_on_unknown = true`.
- Quota is never fabricated: it is `unknown` unless a provider reports it.
- Budgets never authorize spending money: paid providers still need `allow_paid` (M1 rule).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

DIMENSIONS = ("tokens", "cost_usd", "time_s", "retries", "tool_calls")


@dataclass
class Limit:
    value: float
    hard: bool = True


@dataclass
class BudgetTracker:
    limits: dict[str, Limit] = field(default_factory=dict)
    block_on_unknown: bool = False
    used: dict = field(default_factory=lambda: {d: 0 for d in DIMENSIONS})
    unknown: set = field(default_factory=set)
    started: float = field(default_factory=time.monotonic)
    calls: int = 0

    @classmethod
    def from_config(cls, config, overrides: dict | None = None) -> "BudgetTracker":
        table = config.table("budget") if hasattr(config, "table") else {}
        table = {**table, **(overrides or {})}
        advisory = set(table.get("advisory", []))
        limits = {}
        for d in DIMENSIONS:
            if table.get(d) is not None:
                limits[d] = Limit(float(table[d]), hard=d not in advisory)
        return cls(limits, bool(table.get("block_on_unknown", False)))

    def charge(self, usage=None, tool_calls: int | None = None, retry: bool = False) -> None:
        self.calls += 1
        if usage is not None:
            if usage.input_tokens is None or usage.output_tokens is None:
                self.unknown.add("tokens")
            self.used["tokens"] += (usage.input_tokens or 0) + (usage.output_tokens or 0)
            if usage.cost_usd is None:
                self.unknown.add("cost_usd")
            else:
                self.used["cost_usd"] += usage.cost_usd
        if tool_calls is None:
            self.unknown.add("tool_calls")
        else:
            self.used["tool_calls"] += tool_calls
        if retry:
            self.used["retries"] += 1

    def _used(self, d: str) -> float:
        return time.monotonic() - self.started if d == "time_s" else self.used[d]

    def check_before_call(self) -> tuple[bool, list[str]]:
        """Whether another call may start. Advisory limits only add warnings."""
        blocked, notes = False, []
        for d, lim in self.limits.items():
            used = self._used(d)
            unknown = d in self.unknown
            if used >= lim.value:
                notes.append(f"{d}: {used:g} of {lim.value:g} used ({'hard' if lim.hard else 'advisory'})")
                blocked = blocked or lim.hard
            elif unknown and lim.hard and self.block_on_unknown:
                notes.append(f"{d}: usage partly unknown; blocked because block_on_unknown is set")
                blocked = True
            elif unknown:
                notes.append(f"{d}: usage partly unknown; the {used:g} counted is a lower bound")
        return not blocked, notes

    def remaining_time(self) -> float | None:
        lim = self.limits.get("time_s")
        return None if lim is None else max(0.0, lim.value - self._used("time_s"))

    def status(self) -> dict:
        out = {}
        for d in DIMENSIONS:
            lim = self.limits.get(d)
            out[d] = {
                "used": round(self._used(d), 4),
                "known": d not in self.unknown,
                "limit": lim.value if lim else None,
                "kind": (("hard" if lim.hard else "advisory") if lim else None),
                "enforcement": "timeout per call" if d == "time_s" else "between calls",
            }
        out["quota"] = {"used": None, "known": False, "limit": None, "note": "no provider reports remaining quota"}
        return out
