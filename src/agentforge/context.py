"""Context budget and compression (M2 Phase 7). Deterministic; standard library only.

Scope (2A.1): this composes Nexora-owned context. For API-style adapters that is the whole request. For CLI agents it
is only the prompt and handoff Nexora passes; what the agent reads afterwards is not controlled or measured here.

Sizes here are **estimates** (about 4 bytes per token, provenance `estimated`). Provider-reported usage stays in the
ledger and is never replaced by these numbers.

Never dropped or shortened: items whose kind is protected (security policy, user constraints, acceptance criteria,
error messages, required evidence, architecture decisions, approvals). If protected items alone exceed the budget,
`compose` says so instead of cutting them. Anything dropped or shortened keeps a reference to the original evidence,
stored by sha256 under `.agentforge/evidence/`, so it can be expanded later.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

BYTES_PER_TOKEN = 4
PROTECTED = frozenset({"security", "constraint", "acceptance", "error", "evidence", "decision", "approval"})
# Lower number = kept first among unprotected items.
PRIORITY = {
    "objective": 0,
    "instructions": 1,
    "handoff": 2,
    "snippet": 3,
    "memory": 4,
    "review": 4,
    "tool_output": 5,
    "history": 6,
}
DEFAULT_LIMITS = {"api": 32_000, "cli": None}  # tokens; CLI agents own their context, so no Nexora-side limit
_ERROR_LINE = re.compile(r"error|exception|traceback|fail|assert|fatal|panic|denied|refused|timeout", re.I)


def estimate_tokens(text: str) -> int:
    return math.ceil(len((text or "").encode("utf-8")) / BYTES_PER_TOKEN)


@dataclass
class Item:
    kind: str
    text: str
    ref: str | None = None  # where it came from (path:lines, task id, ...)
    priority: int | None = None

    @property
    def protected(self) -> bool:
        return self.kind in PROTECTED

    def rank(self) -> int:
        return -1 if self.protected else (self.priority if self.priority is not None else PRIORITY.get(self.kind, 7))


@dataclass
class Composed:
    text: str
    est_tokens: int
    limit_tokens: int | None
    kept: list[dict] = field(default_factory=list)
    dropped: list[dict] = field(default_factory=list)
    over_budget: bool = False
    provenance: str = "estimated"

    def report(self) -> dict:
        return {
            "est_tokens": self.est_tokens,
            "limit_tokens": self.limit_tokens,
            "provenance": self.provenance,
            "kept": len(self.kept),
            "dropped": self.dropped,
            "over_budget": self.over_budget,
        }


class EvidenceStore:
    """Originals of dropped or shortened context, content-addressed, written atomically."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def put(self, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        path = self.root / f"{digest}.txt"
        if not path.exists():
            self.root.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, path)
        return f"evidence:{digest[:16]}"

    def get(self, ref: str) -> str | None:
        prefix = ref.split(":", 1)[-1]
        if not re.fullmatch(r"[0-9a-f]{8,64}", prefix):
            return None
        for p in self.root.glob(f"{prefix}*.txt"):
            return p.read_text(encoding="utf-8")
        return None


# --- deterministic reductions ---


def filter_log(text: str, max_lines: int = 80, context: int = 2, tail: int = 20) -> str:
    """Error lines with a little context, plus the tail. Never drops a line that looks like an error."""
    lines = (text or "").splitlines()
    if len(lines) <= max_lines:
        return text
    keep = set(range(max(0, len(lines) - tail), len(lines)))
    for i, line in enumerate(lines):
        if _ERROR_LINE.search(line):
            keep.update(range(max(0, i - context), min(len(lines), i + context + 1)))
    out, last = [], -1
    for i in sorted(keep):
        if i != last + 1:
            out.append(f"... [{i - last - 1} lines omitted]")
        out.append(lines[i])
        last = i
    return "\n".join(out)


def paginate(text: str, page: int = 1, page_lines: int = 100) -> tuple[str, int]:
    lines = (text or "").splitlines()
    pages = max(1, math.ceil(len(lines) / page_lines))
    page = min(max(1, page), pages)
    chunk = lines[(page - 1) * page_lines : page * page_lines]
    note = f"\n... [page {page} of {pages}; {len(lines)} lines]" if pages > 1 else ""
    return "\n".join(chunk) + note, pages


def bounded_read(path: Path, start: int = 1, max_lines: int = 200, max_bytes: int = 32_000) -> dict:
    """Read part of a file with line and byte caps; says what was left out and how to get it."""
    data = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, start)
    out, size = [], 0
    for i in range(start - 1, min(len(data), start - 1 + max_lines)):
        b = len(data[i].encode("utf-8")) + 1
        if size + b > max_bytes:
            break
        out.append(data[i])
        size += b
    end = start + len(out) - 1
    return {
        "path": str(path),
        "start": start,
        "end": end,
        "total_lines": len(data),
        "text": "\n".join(out),
        "truncated": end < len(data),
        "next": f"{path}:{end + 1}" if end < len(data) else None,
    }


def dedupe_paragraphs(items: list[Item]) -> list[Item]:
    """Remove paragraphs already present earlier (instructions repeated across sources). Protected text stays."""
    seen: set[str] = set()
    out = []
    for it in items:
        if it.protected:
            out.append(it)
            seen.update(_norm(p) for p in re.split(r"\n\s*\n", it.text) if p.strip())
            continue
        paras = [p for p in re.split(r"\n\s*\n", it.text) if p.strip()]
        kept = []
        for p in paras:
            key = _norm(p)
            if key in seen:
                continue
            seen.add(key)
            kept.append(p)
        if kept:
            out.append(Item(it.kind, "\n\n".join(kept), it.ref, it.priority))
    return out


def _norm(p: str) -> str:
    return hashlib.sha1(" ".join(p.split()).lower().encode()).hexdigest()  # noqa: S324 - dedup key only


def compose(
    items: list[Item],
    limit_tokens: int | None,
    output_reserve: int = 0,
    evidence: EvidenceStore | None = None,
    log_max_lines: int = 80,
) -> Composed:
    """Fit items into `limit_tokens - output_reserve`: dedupe, filter logs, then drop lowest-priority items whole.

    Order in the output follows the input order, so the caller decides the layout."""
    work = dedupe_paragraphs(items)
    reduced = []
    for it in work:
        if it.kind == "tool_output" and it.text.count("\n") > log_max_lines:
            short = filter_log(it.text, max_lines=log_max_lines)
            ref = evidence.put(it.text) if evidence else None
            note = f"\n[full output: {ref}]" if ref else ""
            reduced.append(Item(it.kind, short + note, it.ref, it.priority))
        else:
            reduced.append(it)
    budget = None if limit_tokens is None else max(0, limit_tokens - output_reserve)
    sizes = [estimate_tokens(it.text) for it in reduced]
    keep = [True] * len(reduced)
    dropped = []
    if budget is not None:
        total = sum(sizes)
        for idx in sorted(range(len(reduced)), key=lambda i: (-reduced[i].rank(), -i)):
            if total <= budget:
                break
            if reduced[idx].protected:
                continue
            keep[idx] = False
            total -= sizes[idx]
            ref = evidence.put(reduced[idx].text) if evidence else None
            dropped.append(
                {"kind": reduced[idx].kind, "ref": reduced[idx].ref, "evidence": ref, "est_tokens": sizes[idx]}
            )
    kept_items = [it for it, k in zip(reduced, keep, strict=True) if k]
    text = "\n\n".join(it.text for it in kept_items)
    est = estimate_tokens(text)
    return Composed(
        text=text,
        est_tokens=est,
        limit_tokens=limit_tokens,
        kept=[{"kind": it.kind, "ref": it.ref} for it in kept_items],
        dropped=dropped,
        over_budget=budget is not None and est > budget,
    )


def contributors(items: list[Item], adapter_kind: str = "api") -> dict:
    """Estimated size by kind of what Nexora sends; for CLI agents their own reads are listed as unknown."""
    out: dict = {}
    for it in items:
        out[it.kind] = out.get(it.kind, 0) + estimate_tokens(it.text)
    result = {k: {"est_tokens": v, "provenance": "estimated"} for k, v in out.items()}
    if adapter_kind == "cli":
        for k in ("agent_file_reads", "agent_tool_output", "mcp_definitions", "subagent_output", "agent_history"):
            result[k] = {"est_tokens": None, "provenance": "unknown (inside the CLI agent)"}
    return result


def model_limit(registry_record=None, observed_window: int | None = None, adapter_kind: str = "api", config=None):
    """Context limit with provenance: provider-reported > registry > configured default > none."""
    if observed_window:
        return observed_window, "provider_reported"
    if registry_record is not None and getattr(registry_record, "context_limit", None):
        return registry_record.context_limit, "registry"
    table = config.table("context") if config is not None and hasattr(config, "table") else {}
    if table.get(f"default_limit_{adapter_kind}"):
        return int(table[f"default_limit_{adapter_kind}"]), "configured"
    lim = DEFAULT_LIMITS.get(adapter_kind)
    return lim, ("default" if lim else "unknown")
