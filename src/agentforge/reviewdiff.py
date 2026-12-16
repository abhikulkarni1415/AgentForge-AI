"""Review diff budget: what of a change the reviewer prompt inlines.

A small diff is sent whole. A large one is sent as a ``--stat`` summary plus the hunks of the files that matter,
within a character budget, followed by an explicit list of the files that were left out so the reviewer can open
them in the worktree. Security-relevant files are always inlined; lock files and generated or vendored files are
never inlined unless they are security-relevant. The secret scan does not use this: it reads the full diff.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass

SMALL_DIFF = 8_000
REVIEW_BUDGET = 60_000
SENSITIVE_HARD_MAX = 200_000

_SENSITIVE_WORDS = re.compile(
    r"auth|secret|credential|token|crypt|permission|security|passw|oauth|private|cert|ssh|sudo|policy|"
    r"acl|sandbox|gate|safety|signing|keystore|keychain"
)
_SENSITIVE_GLOBS = (
    ".github/*",
    ".gitlab-ci*",
    ".circleci/*",
    "azure-pipelines*",
    "jenkinsfile",
    "*/jenkinsfile",
    "dockerfile*",
    "*/dockerfile*",
    "docker-compose*",
    "*/docker-compose*",
    ".env*",
    "*/.env*",
    ".npmrc",
    ".pypirc",
    "*/.npmrc",
    "pyproject.toml",
    "*/pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements*.txt",
    "*/requirements*.txt",
    "package.json",
    "*/package.json",
    "cargo.toml",
    "*/cargo.toml",
    "go.mod",
    "*/go.mod",
    "gemfile",
    "*/gemfile",
    "*.pem",
    "*.key",
    "*.toml.example",
)
_LOCK_GLOBS = (
    "*.lock",
    "*.lockb",
    "package-lock.json",
    "*/package-lock.json",
    "npm-shrinkwrap.json",
    "*/npm-shrinkwrap.json",
    "pnpm-lock.yaml",
    "*/pnpm-lock.yaml",
    "packages.lock.json",
    "*/packages.lock.json",
    "go.sum",
    "*/go.sum",
)
_GENERATED_GLOBS = (
    "*.min.js",
    "*.min.css",
    "*.map",
    "*_pb2.py",
    "*_pb2_grpc.py",
    "*.pb.go",
    "*.generated.*",
    "*.pyc",
)
_GENERATED_DIRS = ("dist", "build", "vendor", "node_modules", "__pycache__", "third_party", ".venv", "site-packages")


@dataclass
class FileDiff:
    path: str
    text: str
    added: int
    removed: int


def _unquote(name: str) -> str:
    name = name.rstrip("\t")
    if len(name) >= 2 and name[0] == name[-1] == '"':
        name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return name


def _section_path(lines: list[str]) -> str:
    for marker, prefix in (("+++ ", "b/"), ("--- ", "a/")):
        for line in lines:
            if line.startswith("@@"):
                break
            if line.startswith(marker):
                name = _unquote(line[len(marker) :])
                if name != "/dev/null":
                    return name[len(prefix) :] if name.startswith(prefix) else name
    for line in lines[1:]:
        if line.startswith("@@"):
            break
        for marker in ("rename to ", "copy to "):
            if line.startswith(marker):
                return _unquote(line[len(marker) :])
    rest = lines[0][len("diff --git ") :]
    if rest.startswith('"') and '"' in rest[1:]:
        rest = rest[1 : rest.index('"', 1)]
        return rest[2:] if rest.startswith("a/") else rest
    half = (len(rest) - 1) // 2
    return rest[2:half] if rest.startswith("a/") else rest[:half]


def split_diff(diff: str) -> list[FileDiff]:
    """Split a ``git diff`` into one section per file, keeping the original text of each section."""
    sections: list[list[str]] = []
    for line in diff.splitlines():
        if line.startswith("diff --git ") or not sections:
            sections.append([])
        sections[-1].append(line)
    files = []
    for lines in sections:
        if not lines[0].startswith("diff --git "):
            files.append(FileDiff("(preamble)", "\n".join(lines), 0, 0))
            continue
        added = removed = 0
        in_hunk = False
        for line in lines[1:]:
            if line.startswith("@@"):
                in_hunk = True
            elif in_hunk and line.startswith("+"):
                added += 1
            elif in_hunk and line.startswith("-"):
                removed += 1
        files.append(FileDiff(_section_path(lines), "\n".join(lines), added, removed))
    return files


def _matches(path: str, globs: tuple[str, ...]) -> bool:
    low = path.lower()
    base = low.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(low, g) or fnmatch.fnmatchcase(base, g) for g in globs)


def is_sensitive(path: str) -> bool:
    low = path.lower()
    return bool(_SENSITIVE_WORDS.search(low)) or _matches(path, _SENSITIVE_GLOBS)


def skip_reason(path: str) -> str | None:
    """Why a non-sensitive file is never inlined, or None when it is ordinary source."""
    if is_sensitive(path):
        return None
    if _matches(path, _LOCK_GLOBS):
        return "lock file"
    parts = path.lower().split("/")[:-1]
    if _matches(path, _GENERATED_GLOBS) or any(p in _GENERATED_DIRS for p in parts):
        return "generated or vendored"
    return None


def budget_diff(
    diff: str,
    stat: str = "",
    *,
    small: int = SMALL_DIFF,
    budget: int = REVIEW_BUDGET,
    where: str = "the worktree",
) -> str:
    """The review text for ``diff``: whole when small, otherwise stat + chosen hunks + a list of omitted files."""
    if len(diff) <= small:
        return f"```diff\n{diff}\n```"
    files = split_diff(diff)
    keep: set[int] = set()
    omitted: dict[int, str] = {}
    sensitive_used = 0
    for i, f in enumerate(files):
        if is_sensitive(f.path):
            if sensitive_used + len(f.text) <= SENSITIVE_HARD_MAX:
                keep.add(i)
                sensitive_used += len(f.text)
            else:
                omitted[i] = "security-relevant but too large to inline: review it in full"
    used = sum(len(files[i].text) for i in keep)
    for i, f in enumerate(files):
        if i in keep or i in omitted:
            continue
        reason = skip_reason(f.path)
        if reason:
            omitted[i] = reason
        elif used + len(f.text) <= budget:
            keep.add(i)
            used += len(f.text)
        else:
            omitted[i] = "over the review budget"
    shown = [files[i].text for i in sorted(keep)]
    parts = [
        f"This diff is {len(diff):,} characters, more than the {small:,}-character limit for inlining it whole. "
        f"Below are the --stat summary and the full hunks of {len(keep)} of {len(files)} files. "
        f"Security-relevant files are always inlined. Open every file listed under 'Not inlined' in {where} "
        "(read-only) before you give a verdict."
    ]
    if stat:
        parts.append(f"Summary (git diff --stat):\n```\n{stat}\n```")
    if shown:
        parts.append("```diff\n" + "\n".join(shown) + "\n```")
    if omitted:
        parts.append(
            "Not inlined:\n"
            + "\n".join(
                f"- {files[i].path} ({reason}; +{files[i].added} -{files[i].removed} lines)"
                for i, reason in sorted(omitted.items())
            )
        )
    return "\n\n".join(parts)
