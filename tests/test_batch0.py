"""M5 Batch 0: safe concurrent opening of SQLite stores, CSV formula neutralization, HTML active-content check."""

import sqlite3
import threading

import pytest
from conftest import make_config, sh

from agentforge import artifact as A
from agentforge import sqlite_open as S
from agentforge.graph import KnowledgeGraph
from agentforge.index import Index

# ------------------------------------------------------------------ concurrent open (was: false "corruption")


def _err(cls, msg, code):
    exc = cls(msg)
    exc.sqlite_errorcode = code
    return exc


def test_lock_and_busy_are_contention_not_corruption():
    locked = _err(sqlite3.OperationalError, "database is locked", S.SQLITE_BUSY)
    assert S.is_contention(locked) and not S.is_corruption(locked)
    assert S.is_contention(sqlite3.OperationalError("database table is locked"))  # no code: message decides
    notadb = _err(sqlite3.DatabaseError, "file is not a database", S.SQLITE_NOTADB)
    assert S.is_corruption(notadb) and not S.is_contention(notadb)
    assert S.is_corruption(_err(sqlite3.DatabaseError, "malformed", S.SQLITE_CORRUPT | 0x100))  # extended code
    assert not S.is_corruption(_err(sqlite3.OperationalError, "disk I/O error", 10))


def test_open_with_retry_retries_contention_then_succeeds():
    calls, closes = [], []

    def open_fn():
        calls.append(1)
        if len(calls) < 3:
            raise sqlite3.OperationalError("database is locked")

    S.open_with_retry(open_fn, lambda: closes.append(1), timeout_s=5)
    assert len(calls) == 3 and len(closes) == 2


def test_open_with_retry_gives_up_and_never_hides_other_errors():
    def locked():
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError, match="locked"):
        S.open_with_retry(locked, lambda: None, timeout_s=0.1)

    def other():
        raise sqlite3.OperationalError("no such table: x")

    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        S.open_with_retry(other, lambda: None, timeout_s=5)


@pytest.mark.parametrize("cls,name", [(KnowledgeGraph, "graph.sqlite3"), (Index, "index.sqlite3")])
def test_concurrent_first_open_never_treats_a_healthy_store_as_corrupt(tmp_path, cls, name):
    # Before the fix, a "database is locked" while two threads created the file was handled as corruption: the
    # healthy file was renamed *.corrupt-* and its -wal/-shm deleted under the other connection.
    for i in range(100):
        d = tmp_path / str(i)
        d.mkdir()
        recovered, errors = [], []

        def go(d=d, recovered=recovered, errors=errors):
            try:
                store = cls(d / name)
                recovered.append(store.recovered)
                store.close()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=go) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors and not any(recovered)
        assert not list(d.glob("*.corrupt-*"))


@pytest.mark.parametrize("cls,name", [(KnowledgeGraph, "graph.sqlite3"), (Index, "index.sqlite3")])
def test_a_really_corrupt_store_is_still_recovered(tmp_path, cls, name):
    (tmp_path / name).write_bytes(b"this is not a sqlite database" * 100)
    store = cls(tmp_path / name)
    assert store.recovered
    store.close()
    assert list(tmp_path.glob(f"{name}.corrupt-*"))


# ------------------------------------------------------------------ CSV formula injection


@pytest.mark.parametrize(
    "cell,risky",
    [
        ("=1+2", True),
        ("+cmd|' /C calc'!A0", True),
        ("-2+3", True),
        ("@SUM(A1)", True),
        ("\tx", True),
        ("-5", False),
        ("+3.25", False),
        ("-1e3", False),
        ("hello", False),
        ("a=b", False),
        ("", False),
    ],
)
def test_risky_cells(cell, risky):
    assert A._risky_cell(cell) is risky


def test_neutralize_keeps_safe_content_byte_identical_and_fixes_risky_cells():
    safe = "name,delta\r\nx,-5\r\n"
    assert A.neutralize_csv(safe) == (safe, 0)
    out, n = A.neutralize_csv('name,f\nx,=HYPERLINK("http://e.x")\ny,@A1\n')
    assert n == 2
    assert out == 'name,f\nx,"\'=HYPERLINK(""http://e.x"")"\ny,\'@A1\n'
    assert A.validate("csv", out) is None
    assert "formula" in A.validate("csv", "a\n=1+1\n")


def test_write_neutralizes_csv_formulas_and_reports_it(repo):
    cfg, led = make_config(repo)
    res = A.write(cfg, led, "data/f.csv", "a,b\n1,=2+3\n-4,ok\n")
    assert res.ok and res.csv_cells_neutralized == 1
    assert sh(repo, "git", "show", f"{res.branch}:data/f.csv") == "a,b\n1,'=2+3\n-4,ok\n"
    body = led.db.execute("SELECT body FROM handoffs WHERE task_id=?", (res.task_id,)).fetchone()[0]
    assert "CSV safety: 1 cell(s)" in body


# ------------------------------------------------------------------ HTML active content


@pytest.mark.parametrize(
    "doc",
    [
        "<p>x</p><script>alert(1)</script>",
        '<img src="x.png" onerror="alert(1)">',
        '<a href=" JaVaScRiPt:alert(1)">x</a>',
        '<iframe src="https://example.com"></iframe>',
        '<meta http-equiv="refresh" content="0;url=https://example.com">',
        '<svg><a xlink:href="javascript:alert(1)">x</a></svg>',
    ],
)
def test_html_with_active_content_is_refused_unless_allowed(doc):
    assert "active content" in A.validate("html", doc)
    assert A.validate("html", doc, allow_html_scripts=True) is None


def test_static_html_passes():
    assert A.validate("html", '<!doctype html><h1>T</h1><a href="https://example.com">x</a><img src="a.png">') is None


def test_write_refuses_script_html_and_project_can_opt_in(repo, tmp_path):
    cfg, led = make_config(repo)
    with pytest.raises(A.ArtifactError, match="active content"):
        A.write(cfg, led, "site/a.html", "<p>x</p><script>1</script>\n")
    cfg2, led2 = make_config(repo, "\n[artifact]\nallow_html_scripts = true\n")
    assert A.write(cfg2, led2, "site/b.html", "<p>x</p><script>1</script>\n").ok


def test_generation_prompt_asks_for_static_html_and_no_formulas():
    assert "no <script>" in A.generation_prompt("a.html", "html", "x")
    assert "No spreadsheet formulas" in A.generation_prompt("a.csv", "csv", "x")
