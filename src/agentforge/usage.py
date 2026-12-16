"""Token usage with explicit unknowns: None means "not reported", never zero."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields


@dataclass
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: float | None = None

    def __add__(self, other: "Usage") -> "Usage":
        out = Usage()
        for f in fields(self):
            a, b = getattr(self, f.name), getattr(other, f.name)
            setattr(out, f.name, None if a is None and b is None else (a or 0) + (b or 0))
        return out

    @property
    def measured(self) -> bool:
        return self.input_tokens is not None and self.output_tokens is not None

    def to_dict(self) -> dict:
        return asdict(self)


def as_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    return None


# Usage fields mean the same thing for every provider after an adapter normalises them:
#   input_tokens        uncached input only
#   cache_read_tokens   input served from the provider's prompt cache
#   cache_write_tokens  input written to the cache (Anthropic reports this separately)
#   output_tokens       all output, reasoning included
#   reasoning_tokens    the reasoning part of output_tokens ("of which"), never added on top
# The provider's own numbers are kept verbatim next to them (usage_raw in the ledger).
# Version 3 adds per-row metadata in the ledger: attempt_id (unique per provider call), auth_mode and
# billing_mode (as the adapter declares them; unknown stays NULL), provenance and completeness (below).
USAGE_VERSION = 4


def provenance(usage: Usage) -> str:
    """Where the numbers came from. Only providers report usage today; the Kernel never estimates it."""
    return "provider_reported" if any(getattr(usage, f.name) is not None for f in fields(usage)) else "none"


def completeness(usage: Usage) -> str:
    """complete: input and output known. partial: some figure known. missing: nothing reported."""
    if usage.measured:
        return "complete"
    return "partial" if provenance(usage) != "none" else "missing"


def from_openai_style(u: dict) -> Usage:
    """OpenAI-style usage (Codex, OpenAI-compatible APIs) counts cached tokens inside the input total."""
    total_in = as_int(u.get("input_tokens", u.get("prompt_tokens")))
    details = u.get("prompt_tokens_details") or u.get("input_tokens_details") or {}
    cached = as_int(u.get("cached_input_tokens", details.get("cached_tokens") if isinstance(details, dict) else None))
    out_details = u.get("completion_tokens_details") or u.get("output_tokens_details") or {}
    reasoning = as_int(
        u.get("reasoning_output_tokens", out_details.get("reasoning_tokens") if isinstance(out_details, dict) else None)
    )
    uncached = total_in - cached if total_in is not None and cached is not None else total_in
    return Usage(
        input_tokens=uncached,
        output_tokens=as_int(u.get("output_tokens", u.get("completion_tokens"))),
        cache_read_tokens=cached,
        reasoning_tokens=reasoning,
    )


def run_facts(req, res, mode: str | None = None, task_class: str | None = None) -> dict:
    """Ledger v4 facts for one provider call. Only what the request or the provider reported; None stays None."""
    timings = getattr(res, "timings", None) or {}
    return {
        "effort": getattr(req, "effort", None),
        "mode": mode,
        "task_class": task_class,
        "ttfo_s": timings.get("first_token") or timings.get("connected"),
        "duration_s": timings.get("total"),
        "context_window": getattr(res, "context_window", None),
        "num_turns": getattr(res, "num_turns", None),
        "compactions": getattr(res, "compactions", None),
        "compact_pre_tokens": getattr(res, "compact_pre_tokens", None),
    }
