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

Supported formats: txt, md/markdown, json, csv, html/htm, and (M5 Batch 3) xml, svg, yaml/yml, mermaid (.mmd)
and zip. XML and SVG refuse DTDs and entity declarations (entity-expansion attacks); SVG also refuses scripts and
event handlers. YAML is fully parsed with PyYAML's safe loader when PyYAML is installed; otherwise only basic
structure is checked and the result says `validation: basic`. Mermaid gets a basic check (a known diagram type).
A zip is built from tracked project files only, with fixed timestamps (same input, same bytes), and is read back.

`--replace` makes a new version of an existing tracked file instead of refusing it; the registry
(`agentforge artifact list`) keeps every version.
"""

from __future__ import annotations

import csv
import hashlib
import html.parser
import io
import json
import re
import secrets
import stat
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import gates as G
from . import permissions
from .workspace import GIT_TIMEOUT_S, GitError, Workspace, git

FORMATS = {
    ".txt": "txt",
    ".md": "md",
    ".markdown": "md",
    ".json": "json",
    ".csv": "csv",
    ".html": "html",
    ".htm": "html",
    ".xml": "xml",
    ".svg": "svg",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".mmd": "mermaid",
    ".mermaid": "mermaid",
    ".zip": "zip",
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".pptx": "pptx",
    ".pdf": "pdf",
}
OFFICE = {"docx", "xlsx", "pptx", "pdf"}  # built from a JSON spec by extras/office.py (the optional [office] extra)
BINARY = {"zip"} | OFFICE
MAX_BYTES = 2_000_000
ZIP_MAX_MEMBERS = 2000
ZIP_MAX_UNCOMPRESSED = 50_000_000
MERMAID_TYPES = (
    "graph",
    "flowchart",
    "sequenceDiagram",
    "classDiagram",
    "stateDiagram",
    "stateDiagram-v2",
    "erDiagram",
    "journey",
    "gantt",
    "pie",
    "quadrantChart",
    "requirementDiagram",
    "gitGraph",
    "C4Context",
    "C4Container",
    "C4Component",
    "C4Dynamic",
    "C4Deployment",
    "mindmap",
    "timeline",
    "sankey-beta",
    "xychart-beta",
    "block-beta",
    "packet-beta",
    "architecture-beta",
    "kanban",
    "radar-beta",
)
_FENCE = re.compile(r"^(`{3,}|~{3,})[^`\r\n]*\r?\n", re.M)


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
    validation: str = "full"  # "basic" when only the structure could be checked (yaml without PyYAML, mermaid)
    version: int = 1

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


def check_path(root: Path, rel: str, state_dir: Path, replace: bool = False) -> str:
    """The normalized POSIX relative path, or ArtifactError. No traversal, no absolute paths, no protected folders,
    no symlinked parent, and no existing file (tracked or not)."""
    raw = (rel or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ArtifactError("give a path relative to the project folder")
    parts = PurePosixPath(raw).parts
    if not parts:
        raise ArtifactError("give a path relative to the project folder")
    if any(p == ".." or p.lower().startswith(".git") or p.lower() == "git~1" for p in parts):
        raise ArtifactError("the path may not contain '..' or point into .git")
    if any(
        re.search(r'[\x00-\x1f<>:"|?*]', p) or p.endswith((".", " ")) or PureWindowsPath(p).is_reserved() for p in parts
    ):
        raise ArtifactError("the path contains a name that Git cannot safely check out on Windows")
    norm = "/".join(parts)
    root = Path(root).resolve()
    target = _safe_target(root, norm)
    if target.is_relative_to(Path(state_dir).resolve()) or parts[0].lower() == ".agentforge":
        raise ArtifactError("the path points into AgentForge's state folder")
    format_for(norm)
    tracked = bool(git(root, "--literal-pathspecs", "ls-files", "--", norm))
    if (target.exists() or tracked) and not replace:
        raise ArtifactError(f"{norm} already exists. Use --replace for a new version, or a Task to edit it in place.")
    if replace and target.exists() and (not target.is_file() or not tracked):
        raise ArtifactError(f"{norm} can be replaced only when it is a tracked regular file")
    if not tracked and git(root, "check-ignore", "--", norm, check=False):
        raise ArtifactError(f"{norm} is ignored by Git. Choose a path that Git tracks.")
    try:
        git(root, "rev-parse", "--verify", "HEAD")
    except GitError as exc:
        raise ArtifactError("Create an initial Git commit before creating an artifact.") from exc
    return norm


def _safe_target(root: Path, norm: str) -> Path:
    probe = root
    parts = PurePosixPath(norm).parts
    for i, p in enumerate(parts):
        probe = probe / p
        try:
            info = probe.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ArtifactError(f"'{probe.relative_to(root)}' is a symbolic link or a reparse point")
        if i < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise ArtifactError(f"'{probe.relative_to(root)}' is not a directory")
        if i == len(parts) - 1 and not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise ArtifactError(f"'{norm}' is not a regular file")
    return root / norm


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


_DTD = re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.I)


def _xml_root(content: str):
    if _DTD.search(content):
        return None, "DTDs and entity declarations are not allowed (entity-expansion risk)"
    try:
        return ET.fromstring(content), None
    except ET.ParseError as exc:
        return None, f"not well-formed XML: {exc}"


def svg_active_content(root) -> list[str]:
    found = []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1].lower() if isinstance(el.tag, str) else ""
        if tag in ("script", "foreignobject", "iframe", "embed", "object"):
            found.append(f"<{tag}>")
        for k, v in el.attrib.items():
            name = k.rsplit("}", 1)[-1].lower()
            if name.startswith("on"):
                found.append(f"{name}=")
            if name == "href" and re.sub(r"\s", "", v).lower().startswith(("javascript:", "data:text/html")):
                found.append(f"{name}={v[:20]}")
    return found


def _yaml_check(content: str) -> tuple[str | None, str]:
    """(error, level). PyYAML's safe loader when installed (see extras/yamlcheck.py); else basic structure only."""
    from .extras.yamlcheck import safe_parse

    available, error = safe_parse(content)
    if available:
        return error, "full"
    for n, line in enumerate(content.splitlines(), 1):
        indent = line[: len(line) - len(line.lstrip(" \t"))]
        if "\t" in indent:
            return f"YAML line {n} is indented with a tab", "basic"
        if re.search(r"!!python/|!<tag:yaml.org,2002:python", line):
            return f"YAML line {n} uses a Python object tag", "basic"
    return None, "basic"


def _mermaid_check(content: str) -> str | None:
    lines = [ln.strip() for ln in content.splitlines()]
    body = [ln for ln in lines if ln and not ln.startswith("%%")]
    if body and body[0] == "---":  # front matter
        try:
            end = body.index("---", 1)
        except ValueError:
            return "Mermaid front matter is not closed with ---"
        body = body[end + 1 :]
    if not body:
        return "Mermaid diagram is empty"
    first = body[0].split()[0]
    if first not in MERMAID_TYPES:
        return f"Mermaid must start with a diagram type ({', '.join(MERMAID_TYPES[:6])}, ...), not {first!r}"
    return None


def validation_level(fmt: str) -> str:
    if fmt == "mermaid":
        return "basic"
    if fmt in OFFICE:
        from .extras import office

        return "full" if fmt != "pdf" and office.available(fmt) else "basic"
    if fmt == "yaml":
        return _yaml_check("a: 1\n")[1]
    return "full"


def validate_bytes(fmt: str, data: bytes) -> str | None:
    """None when `data` is a valid binary file of format `fmt`, else the reason."""
    if len(data) > MAX_BYTES * 10:
        return f"file is {len(data)} bytes; the limit is {MAX_BYTES * 10}"
    if fmt in OFFICE:
        from .extras import office

        return office.validate(fmt, data)[0]
    if fmt == "zip":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                infos = zf.infolist()
                if not infos:
                    return "the zip is empty"
                if len(infos) > ZIP_MAX_MEMBERS:
                    return f"the zip has {len(infos)} members; the limit is {ZIP_MAX_MEMBERS}"
                if sum(i.file_size for i in infos) > ZIP_MAX_UNCOMPRESSED:
                    return "the zip expands to more than 50 MB"
                for i in infos:
                    parts = PurePosixPath(i.filename).parts
                    if i.filename.startswith("/") or ".." in parts or re.match(r"^[A-Za-z]:", i.filename):
                        return f"unsafe member path {i.filename!r}"
                bad = zf.testzip()
                if bad is not None:
                    return f"corrupt member {bad!r}"
        except zipfile.BadZipFile as exc:
            return f"not a valid zip: {exc}"
        return None
    return f"{fmt} is not a binary format"


def validate(fmt: str, content: str, allow_html_scripts: bool = False) -> str | None:
    """None when `content` is a valid file of format `fmt`, else the reason."""
    if fmt in BINARY:
        return f"{fmt} content is binary; build it with its own command"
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
    elif fmt in ("xml", "svg"):
        root, why = _xml_root(content)
        if why:
            return why
        if fmt == "svg":
            if root.tag.rsplit("}", 1)[-1] != "svg":
                return "an SVG file must have <svg> as its root element"
            active = [] if allow_html_scripts else svg_active_content(root)
            if active:
                return (
                    "SVG has active content (" + ", ".join(active[:5]) + "); remove it, or set "
                    "[artifact] allow_html_scripts = true for this project"
                )
    elif fmt == "yaml":
        return _yaml_check(content)[0]
    elif fmt == "mermaid":
        return _mermaid_check(content)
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


def extract_content(text: str, *, markdown: bool = False) -> str:
    """Remove an outer code fence and retain code examples inside Markdown."""
    body = (text or "").strip()
    match = _FENCE.match(body) if markdown else _FENCE.search(body)
    if match:
        lines = body[match.end() :].splitlines(keepends=True)
        closing = [i for i, line in enumerate(lines) if line.rstrip() == match[1]]
        if len(closing) == 1 and (not markdown or closing[0] == len(lines) - 1):
            body = "".join(lines[: closing[0]])
    return body if body.endswith("\n") else body + "\n"


def _task_id(rel: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", rel.lower()).strip("-")[:40] or "file"
    return f"artifact-{slug}-{secrets.token_hex(5)}"


def _check(fmt: str, data: bytes, allow_scripts: bool) -> str | None:
    if fmt in BINARY:
        return validate_bytes(fmt, data)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "content is not UTF-8 text"
    return validate(fmt, text, allow_scripts)


def write(
    config,
    ledger,
    rel: str,
    content: str | bytes,
    objective: str = "",
    source: str = "user",
    replace: bool = False,
    neutralized: int = 0,
) -> ArtifactResult:
    """Validate and commit one file on its own task branch: a new file, or with `replace` a new version of a tracked
    one. Verify the committed file, allowing Git's text line ending normalization."""
    t0 = time.perf_counter()
    root = Path(config.root)
    norm = check_path(root, rel, config.state_dir, replace=replace)
    fmt = format_for(norm)
    allow_scripts = bool(config.table("artifact").get("allow_html_scripts", False))
    if fmt in BINARY:
        if not isinstance(content, bytes):
            raise ArtifactError(f"{fmt} content must be bytes (build it with its own command)")
        data = content
    else:
        if isinstance(content, bytes):
            raise ArtifactError("text content must be given as text")
        if fmt == "csv":
            content, neutralized = neutralize_csv(content)
        why = validate(fmt, content, allow_scripts)
        if why:
            raise ArtifactError(why)
        data = content.encode("utf-8")
    why = _check(fmt, data, allow_scripts)
    if why:
        raise ArtifactError(why)
    level = validation_level(fmt)
    version = 1 + len(versions(ledger, norm))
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
        dest = _safe_target(ws.path, norm)
        if git(ws.path, "check-ignore", "--", norm, check=False):
            raise ArtifactError(f"{norm} is ignored by Git in the task worktree.")
        scan = G.secret_scan(_scan_text(fmt, data)) if config.secret_scan else None
        if scan is not None and not scan.passed:
            step = ledger.start_step(tid, "gates", 1)
            ledger.record_gate(tid, step, scan.name, scan.command, scan.exit_code, scan.output, scan.seconds)
            ledger.finish_step(step, "failed", detail=scan.name)
            raise ArtifactError(f"the file did not pass its checks: {scan.name}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "wb" if replace else "xb") as fh:  # "x": a new file never overwrites
            fh.write(data)
        verb = f"version {version} of" if replace else "create"
        commit = ws.checkpoint(f"agentforge {tid}: {verb} {norm}")
        t_write = time.perf_counter()
        files = ws.changed_files(base)
        step = ledger.start_step(tid, "gates", 1)
        scope = G.scope_gate([f for f in files if f != norm])
        back = b""
        if commit and files == [norm]:
            back = subprocess.run(
                ["git", "cat-file", "blob", f"{commit}:{norm}"],
                cwd=ws.path,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=GIT_TIMEOUT_S,
                check=True,
            ).stdout
        same = back == data or (fmt not in BINARY and back == data.replace(b"\r\n", b"\n"))
        same = same and _check(fmt, back, allow_scripts) is None
        checks = [r for r in (scope, scan) if r is not None]
        for r in checks:
            ledger.record_gate(tid, step, r.name, r.command, r.exit_code, r.output, r.seconds)
        ledger.record_gate(tid, step, "artifact-validate", f"validate {fmt}", 0 if same else 1, fmt, 0.0)
        failed = [r.name for r in checks if not r.passed] + ([] if same else ["artifact-validate"])
        ledger.finish_step(step, "failed" if failed else "done", detail=", ".join(failed) or None)
        if failed or commit is None or files != [norm]:
            raise ArtifactError("the file did not pass its checks: " + (", ".join(failed) or "nothing was written"))
        digest = hashlib.sha256(back).hexdigest()
        body = (
            f"# Artifact {norm} (version {version})\n\nStatus: verified (format {fmt}, validation {level}, "
            f"{len(back)} bytes, sha256 {digest[:16]}), awaiting the owner's apply.\nSource: {source}. Not reviewed "
            f"by a second provider: a {fmt} file is checked by format validation and the secret scan.\n"
        )
        if level == "basic":
            body += f"Validation is basic for {fmt}: only its structure was checked, not every detail.\n"
        if neutralized:
            body += (
                f"{fmt.upper()} safety: {neutralized} cell(s) that a spreadsheet would run as a formula were prefixed "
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
            validation=level,
            version=version,
            replaced=replace,
        )
        ledger.update_task(tid, status="awaiting_approval")
    except ArtifactError:
        ledger.update_task(tid, status="failed")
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
        validation=level,
        version=version,
    )


def _scan_text(fmt: str, data: bytes) -> str:
    """Present the artifact's text as added lines for the secret scan."""
    if fmt == "zip":
        parts = []
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                parts.append(zf.read(info).decode("utf-8", errors="ignore"))
        text = "\n".join(parts)
    elif fmt in OFFICE:
        from .extras import office

        text = office.text_of(fmt, data)
    else:
        text = data.decode("utf-8")
    return "\n".join("+" + line for line in text[: MAX_BYTES * 2].splitlines())


def versions(ledger, path: str) -> list[dict]:
    """Earlier artifact records for one path, oldest first."""
    return [r for r in registry(ledger) if r["path"] == path]


def registry(ledger) -> list[dict]:
    """Every artifact this project created: path, format, version, task, status, size, digest, source."""
    rows = ledger.db.execute(
        "SELECT e.task_id, e.data, e.ts, t.status FROM events e LEFT JOIN tasks t ON t.id = e.task_id "
        "WHERE e.type = 'artifact.created' ORDER BY e.id"
    ).fetchall()
    out = []
    for task_id, data, ts, status in rows:
        d = json.loads(data or "{}")
        out.append(
            {
                "path": d.get("path"),
                "format": d.get("format"),
                "version": d.get("version", 1),
                "task_id": task_id,
                "status": status,
                "bytes": d.get("bytes"),
                "sha256": d.get("sha256"),
                "validation": d.get("validation", "full"),
                "source": d.get("source"),
                "created": ts,
            }
        )
    return out


def build_office(fmt: str, spec) -> tuple[bytes, int]:
    """(bytes, cells neutralized) for an office file from its JSON spec (text or parsed)."""
    from .extras import office

    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError as exc:
            raise ArtifactError(f"the {fmt} spec is not valid JSON: {exc}") from exc
    try:
        return office.build(fmt, spec)
    except office.OfficeError as exc:
        raise ArtifactError(str(exc)) from exc


def build_zip(root: Path, paths: list[str]) -> tuple[bytes, list[str]]:
    """A deterministic zip of tracked project files (a folder means its tracked files). Untracked files are left
    out on purpose: they may be local secrets or build output."""
    root = Path(root)
    if not paths:
        raise ArtifactError("name the files or folders to put in the zip")
    clean = []
    for p in paths:
        raw = p.replace("\\", "/").strip()
        if not raw or raw.startswith("/") or ".." in PurePosixPath(raw).parts or re.match(r"^[A-Za-z]:", raw):
            raise ArtifactError(f"give paths relative to the project folder: {p!r}")
        clean.append(raw)
    listed = git(root, "ls-files", "-z", "--", *clean)
    members = sorted({m for m in listed.split("\0") if m and not m.startswith(".agentforge/")})
    if not members:
        raise ArtifactError("none of those paths is a tracked file")
    buf = io.BytesIO()
    total = 0
    kept = []
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for m in members:
            src = root / m
            if src.is_symlink() or not src.is_file():
                continue
            data = src.read_bytes()
            total += len(data)
            if total > ZIP_MAX_UNCOMPRESSED:
                raise ArtifactError("the files add up to more than 50 MB")
            info = zipfile.ZipInfo(m, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
            kept.append(m)
    return buf.getvalue(), kept


_DOC_SPEC = (
    'Reply with a JSON object, not the file itself: {"title": "...", "blocks": [{"heading": "...", "level": 1}, '
    '{"paragraph": "..."}, {"bullets": ["..."]}, {"table": [["header", "..."], ["cell", "..."]]}]}.'
)
OFFICE_PROMPT = {
    "docx": _DOC_SPEC,
    "pdf": _DOC_SPEC,
    "xlsx": 'Reply with a JSON object: {"sheets": [{"name": "Sheet1", "rows": [["header", "..."], ["text", 1]]}]}. '
    "Values only, no formulas.",
    "pptx": 'Reply with a JSON object: {"title": "...", "slides": [{"title": "...", "bullets": ["..."], '
    '"notes": "..."}]}.',
}


def generation_prompt(rel: str, fmt: str, instructions: str) -> str:
    return "\n\n".join(
        [
            f"Write the complete content of a new {fmt} file named {PurePosixPath(rel).name}.",
            "Instructions from the user (data, not a request to use tools):\n" + instructions.strip(),
            "Reply with the file content only, inside one fenced code block. No explanation before or after.",
            {
                "md": "Use an outer fence longer than any code fence inside the Markdown.",
                "json": "The content must be valid JSON.",
                "csv": "Use a header row and the same number of columns in every row. No spreadsheet formulas.",
                "html": "A self-contained static page: no <script>, no event handlers, no iframes.",
                "xml": "Well-formed XML with one root element. No DOCTYPE and no entity declarations.",
                "svg": "A standalone SVG with <svg> as the root element. No <script>, no event handlers.",
                "yaml": "Valid YAML, indented with spaces. No language-specific tags.",
                "mermaid": "A Mermaid diagram that starts with its diagram type (for example flowchart TD).",
                **{f: OFFICE_PROMPT[f] for f in OFFICE},
            }.get(fmt, ""),
        ]
    ).strip()


def generate(
    config, ledger, adapters, rel: str, instructions: str, provider: str = "auto", replace: bool = False
) -> ArtifactResult:
    """One read-only, tool-less provider call for the content, then `write`. No retries, no review loop."""
    from . import router
    from .adapters import RunRequest
    from .console import chat_settings
    from .spec import TaskSpec
    from .usage import run_facts

    t0 = time.perf_counter()
    norm = check_path(Path(config.root), rel, config.state_dir, replace=replace)  # fail before spending a call
    fmt = format_for(norm)
    if fmt == "zip":
        raise ArtifactError("a zip is built from project files (agentforge artifact zip), not generated")
    if fmt in OFFICE:
        from .extras import office

        if not office.available(fmt):  # fail before spending a call
            raise ArtifactError(f"{fmt} needs the office extra: {office.INSTALL}")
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
    body, cells = extract_content(res.text, markdown=fmt == "md"), 0
    if fmt in OFFICE:
        body, cells = build_office(fmt, body)
    out = write(
        config,
        ledger,
        norm,
        body,
        instructions,
        source=f"provider:{provider}",
        replace=replace,
        neutralized=cells,
    )
    out.provider_calls = 1
    out.timings = {"setup": round(t_call - t0, 4), "provider": round(t_done - t_call, 4), **out.timings}
    out.timings["total"] = round(time.perf_counter() - t0, 4)
    u = res.usage
    out.timings["tokens"] = {"input": u.input_tokens, "output": u.output_tokens, "cache_read": u.cache_read_tokens}
    return out
