"""Incremental local repository index and retrieval (M2 Phases 5 and 6). Standard library only.

Storage: `.agentforge/index.sqlite3` (a derived cache; delete it and `index rebuild` recreates it).

- Files come from `git ls-files --cached --others --exclude-standard`, so ignored files are never indexed.
- A file is re-read only when its size or mtime changed; its git blob hash (SHA-1 of "blob <len>\\0<data>") decides
  whether its content really changed. Additions, modifications, deletions and renames (same hash, new path) are
  detected on every update; uncommitted changes count because the working tree is what is indexed.
- Each worktree has its own rows (key: resolved worktree path), so task worktrees never mix. Branch switches show up
  as content changes.
- Symbols: Python through `ast` (complete for syntax it parses); JavaScript/TypeScript, Go, Rust, Java, C# and C/C++
  through line patterns, marked `partial`. Other text files: `none`. Static analysis never claims to find every
  runtime dependency.
- Never indexed: likely secret files (.env, keys, certificates, credential files) and any file whose content matches
  a secret pattern; binaries; files over `max_bytes`. Lock files are indexed as metadata only unless configured.
- Retrieval returns provenance: worktree, path, line range or symbol, blob hash and the HEAD at index time.
"""

from __future__ import annotations

import ast
import fnmatch
import hashlib
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from .gates import SECRET_PATTERNS
from .sqlite_open import is_corruption, open_with_retry
from .workspace import GitError, git

INDEX_VERSION = 1
PARSER_VERSION = 1
CHUNK_LINES = 40
DEFAULT_MAX_BYTES = 512_000
DEFAULT_EXCLUDE = ["node_modules/*", "vendor/*", "dist/*", "build/*", ".venv/*", "*/__pycache__/*", ".agentforge/*"]
SENSITIVE = [
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "*credentials*",
    "*.keystore",
    "*secret*.json",
    ".npmrc",
    ".pypirc",
    ".netrc",
]
LOCK_FILES = ["*.lock", "package-lock.json", "pnpm-lock.yaml", "poetry.lock", "Cargo.lock", "go.sum"]
CONFIG_FILES = [
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "package.json",
    "tsconfig.json",
    "*.toml",
    "*.ini",
    "*.yaml",
    "*.yml",
    "Makefile",
    "Dockerfile",
    "*.cfg",
    ".github/workflows/*",
]

LANGS = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".cs": "csharp",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cc": "cpp",
    ".md": "markdown",
    ".toml": "toml",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".ps1": "powershell",
    ".sh": "shell",
}

_PATTERNS = {
    "javascript": [
        (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)"), "function"),
        (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?class\s+([A-Za-z_$][\w$]*)"), "class"),
        (
            re.compile(
                r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[\w$]+)\s*=>"
            ),
            "function",
        ),
    ],
    "go": [
        (re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)"), "function"),
        (re.compile(r"^type\s+([A-Za-z_]\w*)\s+(?:struct|interface)"), "class"),
    ],
    "rust": [
        (re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)"), "function"),
        (re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait)\s+([A-Za-z_]\w*)"), "class"),
    ],
    "java": [
        (
            re.compile(
                r"^\s*(?:public|private|protected)?\s*(?:static\s+)?(?:final\s+)?(?:class|interface|enum|record)\s+([A-Za-z_]\w*)"
            ),
            "class",
        ),
        (
            re.compile(r"^\s+(?:public|private|protected)\s+(?:static\s+)?[\w<>\[\],\s]+\s+([A-Za-z_]\w*)\s*\("),
            "function",
        ),
    ],
    "c": [
        (re.compile(r"^[A-Za-z_][\w\s\*]*\s\**([A-Za-z_]\w*)\s*\([^;]*$"), "function"),
        (re.compile(r"^\s*(?:typedef\s+)?struct\s+([A-Za-z_]\w*)"), "class"),
    ],
}
_PATTERNS["typescript"] = _PATTERNS["javascript"] + [
    (re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+([A-Za-z_$][\w$]*)"), "class")
]
_PATTERNS["csharp"] = _PATTERNS["java"]
_PATTERNS["cpp"] = _PATTERNS["c"] + [(re.compile(r"^\s*class\s+([A-Za-z_]\w*)"), "class")]
_IMPORT = {
    "javascript": re.compile(r"""(?:import\s.*?from\s+|require\()\s*['"]([^'"]+)['"]"""),
    "go": re.compile(r'^\s*(?:import\s+)?"([^"]+)"'),
    "rust": re.compile(r"^\s*use\s+([\w:]+)"),
    "java": re.compile(r"^\s*import\s+([\w.]+)"),
}
_IMPORT["typescript"] = _IMPORT["javascript"]

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY, worktree TEXT NOT NULL, path TEXT NOT NULL, blob TEXT, size INTEGER, mtime_ns INTEGER,
  lang TEXT, analysis TEXT, status TEXT, head TEXT, indexed_at REAL, UNIQUE(worktree, path));
CREATE TABLE IF NOT EXISTS symbols(
  file_id INTEGER NOT NULL, name TEXT NOT NULL, kind TEXT, parent TEXT, line_start INTEGER, line_end INTEGER);
CREATE INDEX IF NOT EXISTS symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS symbols_file ON symbols(file_id);
CREATE TABLE IF NOT EXISTS refs(file_id INTEGER NOT NULL, target TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS refs_target ON refs(target);
CREATE INDEX IF NOT EXISTS refs_file ON refs(file_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(file_id UNINDEXED, line_start UNINDEXED, body);
"""


def blob_hash(data: bytes) -> str:
    """Git's object id for these exact bytes (as `git hash-object --no-filters`). Working-tree bytes are hashed, so
    with core.autocrlf it can differ from the committed blob id; it is only compared with other blob_hash values."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 - git's object id, not security


def dependency_hash(root: Path, path: str) -> str | None:
    """Hash a bounded project file. Reject paths that could read outside the index's data policy."""
    rel = Path(path)
    private_dirs = {".git", ".agentforge", ".aws", ".ssh", ".codex"}
    if (
        rel.is_absolute()
        or any(part.casefold() in private_dirs or part == ".." for part in rel.parts)
        or _match(rel.as_posix(), SENSITIVE + DEFAULT_EXCLUDE)
    ):
        raise ValueError("dependency must name a non-sensitive project file")
    target = root / rel
    if target.resolve() != target or target.is_symlink():
        raise ValueError("dependency must name a project file without symlinks")
    if not target.is_file():
        return None
    try:
        with target.open("rb") as stream:
            data = stream.read(DEFAULT_MAX_BYTES + 1)
    except (FileNotFoundError, IsADirectoryError):
        return None
    if len(data) > DEFAULT_MAX_BYTES:
        raise ValueError("dependency exceeds the hashing limit")
    return blob_hash(data)


def _match(path: str, patterns) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(name, p) for p in patterns)


@dataclass
class Policy:
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    include_locks: bool = False
    max_bytes: int = DEFAULT_MAX_BYTES

    @classmethod
    def from_config(cls, config) -> "Policy":
        t = config.table("index") if hasattr(config, "table") else {}
        return cls(
            exclude=list(DEFAULT_EXCLUDE) + [str(x) for x in t.get("exclude", [])],
            include_locks=bool(t.get("include_locks", False)),
            max_bytes=int(t.get("max_bytes", DEFAULT_MAX_BYTES)),
        )


@dataclass
class Hit:
    path: str
    line_start: int
    line_end: int
    kind: str
    symbol: str | None = None
    text: str = ""
    blob: str | None = None
    head: str | None = None
    worktree: str | None = None
    score: float = 0.0

    def provenance(self) -> str:
        loc = f"{self.path}:{self.line_start}-{self.line_end}"
        return f"{loc} ({self.symbol})" if self.symbol else loc


def python_symbols(text: str) -> tuple[list[tuple], list[str], str]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return [], [], "failed"
    syms, refs = [], []

    def visit(node, parent=None):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(child, ast.ClassDef) else ("method" if parent else "function")
                syms.append((child.name, kind, parent, child.lineno, getattr(child, "end_lineno", child.lineno)))
                visit(child, child.name if isinstance(child, ast.ClassDef) else parent)
            elif isinstance(child, ast.Import):
                refs.extend(a.name for a in child.names)
            elif isinstance(child, ast.ImportFrom) and child.module:
                refs.append(child.module)
            elif isinstance(child, (ast.If, ast.Try)):
                visit(child, parent)  # conditional definitions and imports

    visit(tree)
    return syms, refs, "complete"


def pattern_symbols(lang: str, lines: list[str]) -> tuple[list[tuple], list[str], str]:
    pats = _PATTERNS.get(lang)
    if not pats:
        return [], [], "none"
    starts = []
    for i, line in enumerate(lines, 1):
        for pat, kind in pats:
            m = pat.match(line)
            if m:
                starts.append((m.group(1), kind, None, i))
                break
    syms = []
    for j, (name, kind, parent, start) in enumerate(starts):
        end = (starts[j + 1][3] - 1) if j + 1 < len(starts) else len(lines)
        syms.append((name, kind, parent, start, max(start, end)))
    imp = _IMPORT.get(lang)
    refs = [m.group(1) for line in lines if imp and (m := imp.search(line))]
    return syms, refs, "partial"


class Index:
    def __init__(self, path: Path, policy: Policy | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.policy = policy or Policy()
        self.recovered = False
        try:
            open_with_retry(self._open, self._close_quietly)
        except sqlite3.DatabaseError as exc:
            if not is_corruption(exc):
                raise
            # A corrupted index is only a cache: keep the bad file for inspection and start a fresh one.
            self.db.close()
            self.path.replace(self.path.with_name(self.path.name + f".corrupt-{int(time.time())}"))
            for extra in ("-wal", "-shm"):
                Path(str(self.path) + extra).unlink(missing_ok=True)
            open_with_retry(self._open, self._close_quietly)
            self.recovered = True
        ver = self.db.execute("SELECT value FROM meta WHERE key='index_version'").fetchone()
        if ver is not None and int(ver[0]) != INDEX_VERSION:
            self.clear()
        self._set_meta()

    def _close_quietly(self) -> None:
        db = getattr(self, "db", None)
        if db is not None:
            db.close()

    def _open(self) -> None:
        self.db = sqlite3.connect(self.path, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.execute("SELECT COUNT(*) FROM files").fetchone()

    @classmethod
    def for_config(cls, config) -> "Index":
        return cls(config.state_dir / "index.sqlite3", Policy.from_config(config))

    def _set_meta(self):
        for k, v in (("index_version", INDEX_VERSION), ("parser_version", PARSER_VERSION)):
            self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (k, str(v)))

    def close(self):
        self.db.close()

    def clear(self, worktree: str | None = None) -> None:
        ids = "SELECT id FROM files" + (" WHERE worktree=?" if worktree else "")
        args = (worktree,) if worktree else ()
        self.db.execute("BEGIN")
        for table, col in (("symbols", "file_id"), ("refs", "file_id"), ("chunks", "file_id")):
            self.db.execute(f"DELETE FROM {table} WHERE {col} IN ({ids})", args)
        self.db.execute("DELETE FROM files" + (" WHERE worktree=?" if worktree else ""), args)
        self.db.execute("COMMIT")

    # --- update ---

    def update(self, worktree: Path, full: bool = False) -> dict:
        """Index a worktree incrementally. Returns counts and timing."""
        t0 = time.monotonic()
        wt = str(Path(worktree).resolve())
        if full:
            self.clear(wt)
        try:
            listed = git(Path(wt), "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
            head = git(Path(wt), "rev-parse", "HEAD").strip()
        except GitError as exc:
            raise RuntimeError(f"cannot list files in {wt}: {exc}") from exc
        # A tracked file deleted in the working tree is still listed by git: it counts as deleted here.
        paths = sorted(p for p in {p for p in listed if p} if (Path(wt) / p).is_file())
        known = {r["path"]: r for r in self.db.execute("SELECT * FROM files WHERE worktree=?", (wt,))}
        stats = {"added": 0, "modified": 0, "deleted": 0, "renamed": 0, "unchanged": 0, "skipped": 0}
        gone = set(known) - set(paths)
        changed = set(gone)
        gone_by_blob = {known[p]["blob"]: p for p in gone if known[p]["blob"]}
        self.db.execute("BEGIN")
        try:
            for rel in paths:
                abs_path = Path(wt) / rel
                try:
                    st = abs_path.lstat()  # never follow a link: its target may be outside the worktree
                except OSError:
                    continue  # listed but deleted from disk: an uncommitted deletion
                row = known.get(rel)
                if row is not None and row["size"] == st.st_size and row["mtime_ns"] == st.st_mtime_ns:
                    stats["unchanged"] += 1
                    continue
                status = self._index_file(wt, rel, abs_path, st, head, row)
                if status != "same" and (not status.startswith("skipped") or (row and row["status"] == "ok")):
                    changed.add(rel)
                if status == "same":
                    stats["unchanged"] += 1
                elif status.startswith("skipped"):
                    stats["skipped"] += 1
                elif row is None:
                    new_blob = self.db.execute(
                        "SELECT blob FROM files WHERE worktree=? AND path=?", (wt, rel)
                    ).fetchone()[0]
                    if new_blob in gone_by_blob:
                        stats["renamed"] += 1
                        gone_by_blob.pop(new_blob)
                    else:
                        stats["added"] += 1
                else:
                    stats["modified"] += 1
            for rel in gone:
                self._delete(known[rel]["id"])
            stats["deleted"] = len(gone) - stats["renamed"]
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        stats["files"] = len(paths)
        stats["seconds"] = round(time.monotonic() - t0, 3)
        stats["db_bytes"] = sum(q.stat().st_size for q in (self.path, Path(str(self.path) + "-wal")) if q.exists())
        stats["head"] = head
        stats["changed_paths"] = sorted(changed)
        return stats

    @staticmethod
    def _contained(wt, rel: str) -> bool:
        """True for a regular file inside the worktree reached without any symbolic link on its path."""
        root = Path(wt).resolve()
        p = root
        for part in Path(rel).parts:
            p = p / part
            if p.is_symlink():
                return False
        try:
            return p.is_file() and p.resolve().is_relative_to(root)
        except OSError:
            return False

    def _delete(self, file_id: int) -> None:
        for table in ("symbols", "refs", "chunks"):
            self.db.execute(f"DELETE FROM {table} WHERE file_id=?", (file_id,))
        self.db.execute("DELETE FROM files WHERE id=?", (file_id,))

    def _index_file(self, wt, rel, abs_path, st, head, row) -> str:
        lang = LANGS.get(os.path.splitext(rel)[1].lower())
        status, analysis, data = "ok", "none", b""
        if not self._contained(wt, rel):
            status = "skipped:symlink"
        elif _match(rel, self.policy.exclude):
            status = "skipped:excluded"
        elif _match(rel, SENSITIVE):
            status = "skipped:sensitive"
        elif st.st_size > self.policy.max_bytes:
            status = "skipped:too_large"
        else:
            try:
                data = abs_path.read_bytes()
            except OSError:
                status = "skipped:unreadable"
            if b"\0" in data[:8192]:
                status = "skipped:binary"
        blob = blob_hash(data) if status == "ok" else None
        if row is not None and blob is not None and row["blob"] == blob and row["status"] == "ok":
            self.db.execute("UPDATE files SET size=?, mtime_ns=? WHERE id=?", (st.st_size, st.st_mtime_ns, row["id"]))
            return "same"
        text = data.decode("utf-8", errors="replace") if status == "ok" else ""
        if status == "ok" and any(p.search(text) for _, p in SECRET_PATTERNS):
            status, text, blob = "skipped:secret", "", None
        metadata_only = status == "ok" and _match(rel, LOCK_FILES) and not self.policy.include_locks
        if row is not None:
            self._delete(row["id"])
        cur = self.db.execute(
            "INSERT INTO files(worktree,path,blob,size,mtime_ns,lang,analysis,status,head,indexed_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (wt, rel, blob, st.st_size, st.st_mtime_ns, lang, analysis, status, head, time.time()),
        )
        fid = cur.lastrowid
        if status != "ok" or metadata_only:
            if metadata_only:
                self.db.execute("UPDATE files SET analysis='metadata_only' WHERE id=?", (fid,))
            return status
        lines = text.splitlines()
        if lang == "python":
            syms, refs, analysis = python_symbols(text)
        else:
            syms, refs, analysis = pattern_symbols(lang or "", lines)
        self.db.execute("UPDATE files SET analysis=? WHERE id=?", (analysis, fid))
        self.db.executemany(
            "INSERT INTO symbols(file_id,name,kind,parent,line_start,line_end) VALUES(?,?,?,?,?,?)",
            [(fid, *s) for s in syms],
        )
        self.db.executemany("INSERT INTO refs(file_id,target) VALUES(?,?)", [(fid, r) for r in dict.fromkeys(refs)])
        self.db.executemany(
            "INSERT INTO chunks(file_id,line_start,body) VALUES(?,?,?)",
            [(fid, i + 1, "\n".join(lines[i : i + CHUNK_LINES])) for i in range(0, len(lines), CHUNK_LINES)],
        )
        return status

    # --- freshness ---

    def stale(self, worktree: Path) -> list[str]:
        """Indexed paths whose file changed on disk since indexing (cheap stat check, no hashing)."""
        wt = str(Path(worktree).resolve())
        out = []
        for r in self.db.execute("SELECT path,size,mtime_ns FROM files WHERE worktree=?", (wt,)):
            try:
                st = (Path(wt) / r["path"]).stat()
            except OSError:
                out.append(r["path"])
                continue
            if st.st_size != r["size"] or st.st_mtime_ns != r["mtime_ns"]:
                out.append(r["path"])
        return out

    def summary(self, worktree: Path) -> dict:
        wt = str(Path(worktree).resolve())
        rows = self.db.execute(
            "SELECT status, analysis, COUNT(*) n FROM files WHERE worktree=? GROUP BY status, analysis", (wt,)
        ).fetchall()
        return {f"{r['status']}/{r['analysis']}": r["n"] for r in rows}

    # --- retrieval ---

    def _hit(self, row, kind, symbol=None, start=1, end=None, text="", score=0.0) -> Hit:
        return Hit(
            row["path"], start, end or start, kind, symbol, text, row["blob"], row["head"], row["worktree"], score
        )

    def find_files(self, worktree: Path, pattern: str, limit: int = 20) -> list[Hit]:
        wt = str(Path(worktree).resolve())
        rows = self.db.execute("SELECT * FROM files WHERE worktree=? AND status='ok'", (wt,)).fetchall()
        return [self._hit(r, "file") for r in rows if _match(r["path"], [pattern]) or pattern in r["path"]][:limit]

    def find_symbol(self, worktree: Path, name: str, kind: str | None = None, limit: int = 20) -> list[Hit]:
        wt = str(Path(worktree).resolve())
        q = (
            "SELECT f.*, s.name sname, s.kind skind, s.parent, s.line_start ls, s.line_end le FROM symbols s"
            " JOIN files f ON f.id=s.file_id WHERE f.worktree=? AND (s.name=? OR s.name LIKE ?)"
        )
        args = [wt, name, f"%{name}%"]
        if kind:
            q += " AND s.kind=?"
            args.append(kind)
        rows = self.db.execute(q + " ORDER BY (s.name=?) DESC LIMIT ?", (*args, name, limit)).fetchall()
        out = []
        for r in rows:
            label = f"{r['parent']}.{r['sname']}" if r["parent"] else r["sname"]
            out.append(self._hit(r, r["skind"], label, r["ls"], r["le"], score=1.0 if r["sname"] == name else 0.5))
        return out

    def find_refs(self, worktree: Path, target: str, limit: int = 20) -> list[Hit]:
        wt = str(Path(worktree).resolve())
        rows = self.db.execute(
            "SELECT DISTINCT f.* FROM refs r JOIN files f ON f.id=r.file_id WHERE f.worktree=? AND "
            "(r.target=? OR r.target LIKE ? OR r.target LIKE ?) LIMIT ?",
            (wt, target, f"%.{target}", f"%/{target}", limit),
        ).fetchall()
        return [self._hit(r, "reference") for r in rows]

    def search_text(self, worktree: Path, query: str, limit: int = 10) -> list[Hit]:
        wt = str(Path(worktree).resolve())
        terms = [t for t in re.findall(r"[A-Za-z0-9_]{3,}", query)][:12]
        if not terms:
            return []
        fts = " OR ".join(f'"{t}"' for t in terms)
        rows = self.db.execute(
            "SELECT f.*, c.line_start cls, c.body, bm25(chunks) rank FROM chunks c JOIN files f ON f.id=c.file_id"
            " WHERE chunks MATCH ? AND f.worktree=? ORDER BY rank LIMIT ?",
            (fts, wt, limit),
        ).fetchall()
        out = []
        for r in rows:
            n = r["body"].count("\n") + 1
            out.append(self._hit(r, "text", None, r["cls"], r["cls"] + n - 1, r["body"], -r["rank"]))
        return out

    def find_tests(self, worktree: Path, name: str, limit: int = 10) -> list[Hit]:
        hits = [h for h in self.search_text(worktree, name, limit * 3) if _is_test(h.path)]
        hits += [h for h in self.find_files(worktree, name, limit * 3) if _is_test(h.path)]
        seen, out = set(), []
        for h in hits:
            if h.path not in seen:
                seen.add(h.path)
                out.append(h)
        return out[:limit]

    def find_config(self, worktree: Path, limit: int = 20) -> list[Hit]:
        wt = str(Path(worktree).resolve())
        rows = self.db.execute("SELECT * FROM files WHERE worktree=? AND status='ok'", (wt,)).fetchall()
        return [self._hit(r, "config") for r in rows if _match(r["path"], CONFIG_FILES)][:limit]

    def recent_changes(self, worktree: Path, commits: int = 5) -> list[Hit]:
        wt = Path(worktree).resolve()
        names: list[str] = []
        try:
            names += git(wt, "diff", "--name-only", "-z", "HEAD").split("\0")
            names += git(wt, "log", f"-{int(commits)}", "--name-only", "-z", "--pretty=format:").split("\0")
        except GitError:
            pass
        out, seen = [], set()
        for n in (x.strip() for x in names):
            if n and n not in seen:
                seen.add(n)
                rows = self.db.execute("SELECT * FROM files WHERE worktree=? AND path=?", (str(wt), n)).fetchall()
                out += [self._hit(r, "recent") for r in rows]
        return out

    def snippet(self, hit: Hit, max_lines: int = 60, context: int = 2) -> Hit:
        """Bounded text for a hit: the symbol or range plus a little context, never more than max_lines.

        The live file is read again only when it is still exactly what was indexed: same blob, status `ok`, not
        metadata-only, inside the worktree without links, not excluded, and free of secret patterns. Otherwise the
        hit comes back with no text, so nothing unvetted can reach a prompt.
        """
        wt = str(Path(hit.worktree or ".").resolve())
        empty = Hit(hit.path, hit.line_start, hit.line_end, hit.kind, hit.symbol, "", hit.blob, hit.head, wt, hit.score)
        row = self.db.execute("SELECT blob, status, analysis FROM files WHERE worktree=? AND path=?", (wt, hit.path))
        row = row.fetchone()
        if row is None or row["status"] != "ok" or row["analysis"] == "metadata_only" or not row["blob"]:
            return empty
        if hit.blob and hit.blob != row["blob"]:
            return empty
        if not self._contained(wt, hit.path) or _match(hit.path, self.policy.exclude) or _match(hit.path, SENSITIVE):
            return empty
        try:
            data = (Path(wt) / hit.path).read_bytes()
        except OSError:
            return empty
        if blob_hash(data) != row["blob"]:
            return empty  # changed since indexing: update the index first
        full = data.decode("utf-8", errors="replace")
        if any(p.search(full) for _, p in SECRET_PATTERNS):
            return empty
        lines = full.splitlines()
        start = max(1, hit.line_start - context)
        end = min(len(lines), max(hit.line_end, hit.line_start) + context, start + max_lines - 1)
        text = "\n".join(lines[start - 1 : end])
        omitted = max(0, hit.line_end + context - end)
        if omitted:
            text += f"\n... [{omitted} more lines omitted; expand with {hit.path}:{end + 1}-{hit.line_end}]"
        return Hit(hit.path, start, end, hit.kind, hit.symbol, text, row["blob"], hit.head, wt, hit.score)


def _is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{path}"
        or "/test/" in f"/{path}"
        or name.startswith("test_")
        or ".test." in name
        or name.endswith("_test.py")
        or ".spec." in name
    )


def retrieve(index: Index, worktree: Path, query: str, limit: int = 8, max_lines: int = 60) -> list[Hit]:
    """Combined retrieval for a request: exact symbols first, then files, then text; bounded snippets."""
    words = [w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query)]
    paths = re.findall(r"[\w./\\-]+\.[a-z0-9]{1,5}\b", query)
    hits: list[Hit] = []
    for p in paths:
        hits += index.find_files(worktree, p.replace("\\", "/"), 3)
    for w in dict.fromkeys(words):
        hits += [h for h in index.find_symbol(worktree, w, limit=3) if h.score >= 1.0]
    hits += index.search_text(worktree, query, limit)
    seen, out = set(), []
    for h in hits:
        key = (h.path, h.line_start)
        if key in seen:
            continue
        seen.add(key)
        if h.kind == "file":
            h = Hit(h.path, 1, max_lines, "file", None, "", h.blob, h.head, h.worktree)
        h = index.snippet(h, max_lines=max_lines)
        if not h.text:
            continue  # not safe to quote (changed, excluded, metadata-only, linked or secret)
        out.append(h)
        if len(out) >= limit:
            break
    return out
