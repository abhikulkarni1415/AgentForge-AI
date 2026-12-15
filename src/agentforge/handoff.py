"""Compact handoffs between runs, and the managed block in agent instruction files."""

from __future__ import annotations

from pathlib import Path

BEGIN = "<!-- agentforge:begin (managed by `agentforge enable`; removed by `agentforge disable`) -->"
END = "<!-- agentforge:end -->"
INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")

MANAGED_BLOCK = """## AgentForge Kernel
This project uses the AgentForge Kernel. Before re-analysing an area, read the latest handoff for it:
`agentforge handoff search "<topic>"`. Run the acceptance commands before declaring a change done.
Never commit secrets. Never merge to the main branch yourself."""


def build_handoff(spec, outcome: str, files: list[str], gates: list, review: str | None, notes: str) -> str:
    gate_line = "; ".join(f"{g.name}={'pass' if g.passed else 'fail'}" for g in gates) or "none run"
    body = [
        f"Task {spec.id} ({spec.kind}, risk {spec.risk}): {outcome}.",
        f"Objective: {spec.objective.strip()[:400]}",
        f"Files changed: {', '.join(files[:30]) or 'none'}",
        f"Gates: {gate_line}",
    ]
    if review:
        body.append(f"Review: {review.strip()[:400]}")
    if notes.strip():
        body.append(f"Agent summary: {notes.strip()[:800]}")
    return "\n".join(body)


def _block(sep: str) -> str:
    return f"{sep}\n{BEGIN}\n{MANAGED_BLOCK}\n{END}\n"


def install_block(root: Path) -> dict[str, str | None]:
    """Add the managed block to each instruction file.

    Returns, per file, the exact separator used (to undo byte-for-byte) or None if the file was created.
    """
    state: dict[str, str | None] = {}
    for name in INSTRUCTION_FILES:
        path = root / name
        if path.exists():
            text = path.read_text()
            if BEGIN in text:
                continue
            sep = "" if text.endswith("\n") or not text else "\n"
            path.write_text(text + _block(sep))
            state[name] = sep
        else:
            path.write_text(f"{BEGIN}\n{MANAGED_BLOCK}\n{END}\n")
            state[name] = None
    return state


def remove_block(root: Path, state: dict[str, str | None]) -> None:
    for name, sep in state.items():
        path = root / name
        if not path.exists():
            continue
        text = path.read_text()
        if sep is None:
            if text == f"{BEGIN}\n{MANAGED_BLOCK}\n{END}\n":
                path.unlink()
            else:  # someone added content around the block: keep their content
                path.write_text(_strip_markers(text))
            continue
        exact = _block(sep)
        if exact in text:
            idx = text.rindex(exact)
            path.write_text(text[:idx] + text[idx + len(exact) :])
        elif BEGIN in text:
            path.write_text(_strip_markers(text))


def _strip_markers(text: str) -> str:
    head, _, rest = text.partition(BEGIN)
    _, _, tail = rest.partition(END)
    return head.rstrip("\n") + ("\n" if head.strip() else "") + tail.lstrip("\n")
