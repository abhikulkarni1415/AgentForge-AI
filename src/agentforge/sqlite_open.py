"""Open a SQLite store safely when several processes or threads open it at the same time.

A busy or locked database (for example two worktrees creating the same graph file and switching it to WAL at once)
raises ``sqlite3.OperationalError``, which is a subclass of ``sqlite3.DatabaseError``. It must be retried, never
treated as corruption: treating it as corruption renamed a healthy file and deleted its -wal/-shm files while other
connections still used them (lost data, "disk I/O error", even a crash).
"""

from __future__ import annotations

import sqlite3
import time

# Primary result codes (https://www.sqlite.org/rescode.html). Extended codes keep the primary code in the low byte.
SQLITE_BUSY = 5
SQLITE_LOCKED = 6
SQLITE_CORRUPT = 11
SQLITE_NOTADB = 26


def _primary(exc: BaseException) -> int | None:
    code = getattr(exc, "sqlite_errorcode", None)
    return None if code is None else code & 0xFF


def is_corruption(exc: BaseException) -> bool:
    """True only for errors that mean the file itself is damaged or is not a database."""
    return isinstance(exc, sqlite3.DatabaseError) and _primary(exc) in (SQLITE_CORRUPT, SQLITE_NOTADB)


def is_contention(exc: BaseException) -> bool:
    """True for a busy or locked database, which another connection will release."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    if _primary(exc) in (SQLITE_BUSY, SQLITE_LOCKED):
        return True
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def open_with_retry(open_fn, close_fn, timeout_s: float = 30.0) -> None:
    """Call ``open_fn`` until it succeeds; retry contention until ``timeout_s``.

    ``close_fn`` closes a half-opened connection before each retry. Corruption and every other error propagate to
    the caller unchanged, so the caller decides about recovery only for real corruption.
    """
    deadline = time.monotonic() + timeout_s
    delay = 0.02
    while True:
        try:
            open_fn()
            return
        except sqlite3.OperationalError as exc:
            if not is_contention(exc) or time.monotonic() >= deadline:
                raise
            try:
                close_fn()
            except Exception:  # noqa: BLE001 - the connection may not exist yet
                pass
            time.sleep(delay)
            delay = min(delay * 2, 0.5)
