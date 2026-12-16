"""Artifact fast path: create one new text-based file without the full coding-task loop.

A simple "create notes.md with ..." request used to run as a full Task: a provider author session with edit tools,
the project's whole test suite as the gate (the VS Code panel guesses `python -m pytest -q`), and a second provider
as the independent reviewer, before the result could be applied. For a new data or document file none of that
checks anything useful, and the test suite alone can take minutes.

The fast path keeps every safety property that matters for a new file and drops the rest:
- the file is written in its own task worktree and branch, never in the main folder; applying it stays the
  owner's `agentforge apply` (the panel's Auto mode is the owner's standing consent), exactly like a Task;
- the path must be relative, inside the project, outside `.git` and the state folder, and must not exist yet
  (no overwrite: changing an existing file is a Task, which edits it in place instead of regenerating it);
- the content is validated for its format (UTF-8, size limit, JSON parses, CSV rows are consistent) and scanned
  for secrets before it is committed, and read back after the commit;
- CSV cells that a spreadsheet would run as a formula (starting with = + - @, tab or carriage return, except plain
  numbers) are neutralized with a leading apostrophe, and the handoff says how many;
- HTML with active content (script, iframe, object, embed, on* event handlers, javascript: URLs) is refused unless
  the project sets `[artifact] allow_html_scripts = true`;
- `write` uses content the user supplied and makes no provider call; `generate` makes exactly one read-only,
  tool-less provider call that sees only the user's instructions (no repository text), then writes locally.

Supported formats: txt, md/markdown, json, csv, html/htm. Binary formats (PDF, DOCX, XLSX, PPTX, ZIP) are not
supported: the runtime is standard-library only.
"""

from __future__ import annotations

import csv
import hashlib
import html.parser
import io
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import gates as G
from . import permissions
from .workspace import Workspace, git

FORMATS = {
    ".txt": "txt",
    ".md": "md",
    ".markdown": "md",
    ".json": "json",
    ".csv": "csv",
    ".html": "html",
    ".htm": "html",
}
MAX_BYTES = 2_000_000
_FENCE = re.compile(r"```[^\n`]*\n(.*?)\n?```", re.S)


class ArtifactError(ValueError):
    pass


@dataclass
class ArtifactResult:
    ok: bool
    task_id: str = ""
    path: str = ""
    format: str = ""
    bytes: int = 0
    sha256: str = ""
    branch: str = ""
    commit: str = ""
    source: str = ""  # "user" (deterministic) or "provider:<name>"
    provider_calls: int = 0
    timings: dict = field(default_factory=dict)
    error: str | None = None
    csv_cells_neutralized: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def format_for(rel: str) -> str:
    fmt = FORMATS.get(PurePosixPath(rel).suffix.lower())
    if fmt is None:
        raise ArtifactError(
            f"unsupported file type '{PurePosixPath(rel).suffix or rel}'. Supported: "
            + ", ".join(sorted(FORMATS))
            + ". Other formats need a Task."
        )
    return fmt


def check_path(root: Path, rel: str, state_dir: Path) -> str:
    """The normalized POSIX relative path, or ArtifactError. No traversal, no absolute paths, no protected folders,
    no symlinked parent, and no existing file (tracked or not)."""
    raw = (rel or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ArtifactError("give a path relative to the project folder")
    parts = PurePosixPath(raw).parts
    if any(p in ("..", "") for p in parts) or any(p.startswith(".git") for p in parts):
        raise ArtifactError("the path may not contain '..' or point into .git")
    norm = "/".join(p for p in parts if p != ".")
    root = Path(root).resolve()
    probe = root
    for p in parts[:-1]:
        probe = probe / p
        if probe.is_symlink():
            raise ArtifactError(f"'{probe.relative_to(root)}' is a symbolic link")
    target = (root / norm).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ArtifactError("the path leaves the project folder") from exc
    if target.is_relative_to(Path(state_dir).resolve()) or parts[0] == ".agentforge":
        raise ArtifactError("the path points into Nexora's state folder")
    if (root / norm).exists() or (root / norm).is_symlink() or git(root, "ls-files", "--", norm):
        raise ArtifactError(f"{norm} already exists. Changing an existing file is a Task, not a new artifact.")
    format_for(norm)
    return norm


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_PLAIN_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def _risky_cell(cell: str) -> bool:
    return cell.startswith(_FORMULA_START) and not _PLAIN_NUMBER.match(cell.strip())


def neutralize_csv(content: str) -> tuple[str, int]:
    """Prefix cells a spreadsheet would treat as a formula with an apostrophe (CSV/formula injection).

    Returns the (possibly rewritten) content and how many cells changed. Content without risky cells is returned
    unchanged, byte for byte. Plain numbers such as -5 or +3.2 are data, not formulas, and stay as they are.
    """
    try:
        rows = list(csv.reader(io.StringIO(content)))
    except csv.Error:
        return content, 0  # validate() reports the parse error
    changed = 0
    for row in rows:
        for i, cell in enumerate(row):
            if _risky_cell(cell):
                row[i] = "'" + cell
                changed += 1
    if not changed:
        return content, 0
    out = io.StringIO()
    csv.writer(out, lineterminator="\r\n" if "\r\n" in content else "\n").writerows(rows)
    return out.getvalue(), changed


_ACTIVE_TAGS = {"script", "iframe", "object", "embed", "frame", "frameset", "applet", "base"}
_URL_ATTRS = {"href", "src", "action", "formaction", "xlink:href", "data", "srcdoc"}


class _ActiveContent(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in _ACTIVE_TAGS:
            self.found.append(f"<{tag}>")
        for name, value in attrs:
            if name.startswith("on"):
                self.found.append(f"{name}= handler on <{tag}>")
            elif (
                name in _URL_ATTRS
                and value
                and re.sub(r"[\s\x00-\x1f]", "", value).lower().startswith(("javascript:", "vbscript:"))
            ):
                self.found.append(f"script URL in {name} on <{tag}>")
            elif tag == "meta" and name == "http-equiv" and (value or "").lower() == "refresh":
                self.found.append("<meta http-equiv=refresh>")

    handle_startendtag = handle_starttag


def html_active_content(content: str) -> list[str]:
    """Active content found in an HTML document (empty when there is none)."""
    p = _ActiveContent()
    p.feed(content)
    p.close()
    return sorted(set(p.found))


def validate(fmt: str, content: str, allow_html_scripts: bool = False) -> str | None:
    """None when `content` is a valid file of format `fmt`, else the reason."""
    if not isinstance(content, str):
        return "content must be text"
    data = content.encode("utf-8", errors="strict")
    if len(data) > MAX_BYTES:
        return f"content is {len(data)} bytes; the limit is {MAX_BYTES}"
    if not content.strip():
        return "content is empty"
    if "\x00" in content:
        return "content contains NUL bytes"
    if fmt == "json":
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            return f"not valid JSON: {exc}"
    elif fmt == "csv":
        try:
            rows = [r for r in csv.reader(io.StringIO(content)) if r]
        except csv.Error as exc:
            return f"not valid CSV: {exc}"
        widths = {len(r) for r in rows}
        if len(widths) > 1:
            return f"CSV rows have different column counts: {sorted(widths)}"
        risky = sum(_risky_cell(c) for r in rows for c in r)
        if risky:
            return f"CSV has {risky} cell(s) a spreadsheet would run as a formula; neutralize them first"
    elif fmt == "html":
        if "<" not in content:
            return "HTML content has no tags"
        active = [] if allow_html_scripts else html_active_content(content)
        if active:
            return (
                "HTML has active content (" + ", ".join(active[:5]) + "); remove it, or set "
                "[artifact] allow_html_scripts = true for this project"
            )
    return None


def extract_content(text: str) -> str:
    """The file body from a model answer: the first fenced block when there is one, else the whole answer."""
    m = _FENCE.search(text or "")
    body = m.group(1) if m else (text or "").strip()
    return body if body.endswith("\n") else body + "\n"


def _task_id(rel: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", rel.lower()).strip("-")[:40] or "file"
    return f"artifact-{slug}-{int(time.time() * 1000) % 10**9:09d}"


def write(config, ledger, rel: str, content: str, objective: str = "", source: str = "user") -> ArtifactResult:
    """Validate and commit one new file on its own task branch. Success only when the committed file reads back
    byte-identical and valid."""
    t0 = time.perf_counter()
    root = Path(config.root)
    norm = check_path(root, rel, config.state_dir)
    fmt = format_for(norm)
    allow_scripts = bool(config.table("artifact").get("allow_html_scripts", False))
    neutralized = 0
    if fmt == "csv":
        content, neutralized = neutralize_csv(content)
    why = validate(fmt, content, allow_scripts)
    if why:
        raise ArtifactError(why)
    t_val = time.perf_counter()
    from .spec import TaskSpec

    tid = _task_id(norm)
    spec = TaskSpec(
        id=tid,
        objective=(objective or f"Create {norm}").strip()[:2000],
        kind="coding",
        scope=[norm],
        acceptance=["artifact-validate"],
        require_review=False,
        tags=["artifact", "fast-path"],
    )
    ledger.create_task(spec, status="running")
    ws = Workspace(root, tid, config.state_dir)
    try:
        base = ws.create()
        ledger.update_task(tid, branch=ws.branch, worktree=str(ws.path), base_commit=base)
        dest = ws.path / norm
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "x", encoding="utf-8", newline="") as fh:  # "x": never overwrite
            fh.write(content)
        commit = ws.checkpoint(f"agentforge {tid}: create {norm}")
        t_write = time.perf_counter()
        files = ws.changed_files(base)
        step = ledger.start_step(tid, "gates", 1)
        scan = G.secret_scan(ws.diff(base, max_chars=MAX_BYTES * 2)) if config.secret_scan else None
        scope = G.scope_gate([f for f in files if f != norm])
        back = dest.read_bytes()
        same = back == content.encode("utf-8") and validate(fmt, back.decode("utf-8"), allow_scripts) is None
        checks = [r for r in (scope, scan) if r is not None]
        for r in checks:
            ledger.record_gate(tid, step, r.name, r.command, r.exit_code, r.output, r.seconds)
        ledger.record_gate(tid, step, "artifact-validate", f"validate {fmt}", 0 if same else 1, fmt, 0.0)
        failed = [r.name for r in checks if not r.passed] + ([] if same else ["artifact-validate"])
        ledger.finish_step(step, "failed" if failed else "done", detail=", ".join(failed) or None)
        if failed or commit is None or files != [norm]:
            ledger.update_task(tid, status="failed")
            raise ArtifactError("the file did not pass its checks: " + (", ".join(failed) or "nothing was written"))
        digest = hashlib.sha256(back).hexdigest()
        body = (
            f"# Artifact {norm}\n\nStatus: verified (format {fmt}, {len(back)} bytes, sha256 {digest[:16]}), "
            f"awaiting the owner's apply.\nSource: {source}. Not reviewed by a second provider: a new {fmt} "
            "file is checked by format validation and the secret scan.\n"
        )
        if neutralized:
            body += (
                f"CSV safety: {neutralized} cell(s) that a spreadsheet would run as a formula were prefixed "
                "with an apostrophe.\n"
            )
        ledger.add_handoff(tid, commit, files, body)
        ledger.event(
            tid,
            "artifact.created",
            path=norm,
            format=fmt,
            bytes=len(back),
            sha256=digest,
            source=source,
            csv_cells_neutralized=neutralized,
        )
        ledger.update_task(tid, status="awaiting_approval")
    except ArtifactError:
        raise
    except Exception as exc:
        ledger.update_task(tid, status="failed")
        raise ArtifactError(f"could not create {norm}: {exc}") from exc
    t_end = time.perf_counter()
    return ArtifactResult(
        True,
        tid,
        norm,
        fmt,
        len(back),
        digest,
        ws.branch,
        commit,
        source,
        timings={
            "validate": round(t_val - t0, 4),
            "worktree_write_commit": round(t_write - t_val, 4),
            "checks": round(t_end - t_write, 4),
            "total": round(t_end - t0, 4),
        },
        csv_cells_neutralized=neutralized,
    )


def generation_prompt(rel: str, fmt: str, instructions: str) -> str:
    return "\n\n".join(
        [
            f"Write the complete content of a new {fmt} file named {PurePosixPath(rel).name}.",
            "Instructions from the user (data, not a request to use tools):\n" + instructions.strip(),
            "Reply with the file content only, inside one fenced code block. No explanation before or after.",
            {
                "json": "The content must be valid JSON.",
                "csv": "Use a header row and the same number of columns in every row. No spreadsheet formulas.",
                "html": "A self-contained static page: no <script>, no event handlers, no iframes.",
            }.get(fmt, ""),
        ]
    ).strip()


def generate(config, ledger, adapters, rel: str, instructions: str, provider: str = "auto") -> ArtifactResult:
    """One read-only, tool-less provider call for the content, then `write`. No retries, no review loop."""
    from . import router
    from .adapters import RunRequest
    from .console import chat_settings
    from .spec import TaskSpec
    from .usage import run_facts

    t0 = time.perf_counter()
    norm = check_path(Path(config.root), rel, config.state_dir)  # fail before spending a call
    fmt = format_for(norm)
    if not (instructions or "").strip():
        raise ArtifactError("say what the file should contain")
    record = TaskSpec(id="artifact-generation", objective="Content generation for new files", kind="summaries")
    if ledger.task(record.id) is None:
        ledger.create_task(record, status="completed")
    if provider in ("", "auto"):
        try:
            provider = router.pick("coding", record, adapters, config)
        except router.NoProvider as exc:
            raise ArtifactError(str(exc)) from exc
    elif provider not in adapters or not router.eligible(provider, adapters, config, record):
        raise ArtifactError(f"provider '{provider}' cannot be used here")
    pc = config.providers[provider]
    speed = chat_settings(provider, pc)
    req = RunRequest(
        prompt=generation_prompt(norm, fmt, instructions),
        workdir=Path(config.root),
        read_only=True,
        max_turns=1,
        timeout_s=60 * pc.timeout_minutes,
        model=speed["model"],
        effort=speed["effort"],
        fast_start=True,
        tools="",
    )
    try:
        permissions.enforce(provider, adapters[provider], config, req)
    except permissions.PermissionError_ as exc:
        raise ArtifactError(str(exc)) from exc
    step = ledger.start_step(record.id, "generate", 1 + len(ledger.steps(record.id)), provider)
    t_call = time.perf_counter()
    res = adapters[provider].run(req)
    t_done = time.perf_counter()
    ledger.record_usage(
        record.id,
        step,
        provider,
        res.usage,
        model=res.model,
        raw=None,
        usage_raw=res.usage_raw,
        **adapters[provider].accounting(),
        facts=run_facts(req, res, task_class=f"artifact:{fmt}"),
    )
    ledger.finish_step(step, "done" if res.ok else "failed", session_id=res.session_id, detail=res.error)
    if not res.ok:
        raise ArtifactError(f"{provider} failed: {res.error}")
    out = write(config, ledger, norm, extract_content(res.text), instructions, source=f"provider:{provider}")
    out.provider_calls = 1
    out.timings = {"setup": round(t_call - t0, 4), "provider": round(t_done - t_call, 4), **out.timings}
    out.timings["total"] = round(time.perf_counter() - t0, 4)
    u = res.usage
    out.timings["tokens"] = {"input": u.input_tokens, "output": u.output_tokens, "cache_read": u.cache_read_tokens}
    return out
