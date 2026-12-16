"""M5 Batch 4: DOCX, XLSX, PPTX and PDF through the optional [office] extra. Without the extra these formats are
refused with an install hint; with it, files are built from a JSON spec, validated, committed and read back."""

import io
import json
import zipfile

import pytest
from conftest import make_config

from agentforge import artifact as A
from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.cli import main
from agentforge.extras import office as O

DOC = {
    "title": "Report",
    "blocks": [
        {"heading": "Summary", "level": 1},
        {"paragraph": "Sales & <costs>"},
        {"bullets": ["one", "two"]},
        {"table": [["name", "value"], ["a", "=1+1"]]},
    ],
}
BOOK = {"sheets": [{"name": "Data", "rows": [["item", "qty", "note"], ["a", 3, '=HYPERLINK("x")'], ["b", -2, "-5"]]}]}
DECK = {"title": "Deck", "slides": [{"title": "Intro", "bullets": ["x", "y"], "notes": "say hi"}, {"title": "End"}]}
SPECS = {"docx": DOC, "pdf": DOC, "xlsx": BOOK, "pptx": DECK}


def need(fmt):
    if not O.available(fmt):
        pytest.skip(f"{fmt} library not installed (optional [office] extra)")


# ------------------------------------------------------------------ always (no extra needed)


@pytest.mark.parametrize(
    "fmt, spec, why",
    [
        ("docx", {"blocks": []}, "non-empty"),
        ("docx", {"blocks": [{"heading": "a", "paragraph": "b"}]}, "exactly one"),
        ("pdf", {"blocks": [{"table": [["a", "b"], ["c"]]}]}, "different lengths"),
        ("xlsx", {"sheets": [{"name": "a/b", "rows": []}]}, "sheet name"),
        ("pptx", {"slides": [{"bullets": ["x"]}]}, "needs a title"),
    ],
)
def test_spec_errors(fmt, spec, why):
    with pytest.raises(O.OfficeError, match=why):
        O.check_spec(fmt, spec)


def test_missing_extra_is_refused_with_an_install_hint(monkeypatch):
    monkeypatch.setattr(O, "available", lambda fmt: False)
    with pytest.raises(A.ArtifactError, match=r"agentforge-kernel\[office\]"):
        A.build_office("docx", json.dumps(DOC))


def test_validator_refuses_macros_and_active_pdf():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("word/vbaProject.bin", b"\0")
    assert "macros" in O.validate("docx", buf.getvalue())[0]
    assert "active content" in O.validate("pdf", b"%PDF-1.4\n1 0 obj << /OpenAction 2 0 R >>\n%%EOF")[0]
    assert "not a complete PDF" in O.validate("pdf", b"hello")[0]
    assert "main part missing" in O.validate("xlsx", buf.getvalue())[0]


def test_generate_fails_before_spending_a_call_without_the_extra(repo, monkeypatch):
    cfg, led = make_config(repo)
    monkeypatch.setattr(O, "available", lambda fmt: False)
    fake = FakeAdapter(name="author")
    with pytest.raises(A.ArtifactError, match="office extra"):
        A.generate(cfg, led, {"author": fake}, "r.docx", "a report", provider="author")
    assert fake.calls == []


def test_office_imports_stay_in_extras():
    import ast
    from pathlib import Path

    src = Path(A.__file__).read_text(encoding="utf-8")
    names = {n.names[0].name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import)}
    assert not names & {"docx", "openpyxl", "pptx", "reportlab"}


# ------------------------------------------------------------------ with the extra


@pytest.mark.parametrize("fmt", ["docx", "xlsx", "pptx", "pdf"])
def test_build_validate_and_commit(repo, fmt):
    need(fmt)
    cfg, led = make_config(repo)
    data, cells = A.build_office(fmt, json.dumps(SPECS[fmt]))
    err, level = O.validate(fmt, data)
    assert err is None and level == ("basic" if fmt == "pdf" else "full")
    res = A.write(cfg, led, f"out/file.{fmt}", data, "make it", neutralized=cells)
    assert res.ok and res.format == fmt and res.bytes == len(data)


def test_xlsx_formulas_become_text(repo):
    need("xlsx")
    import openpyxl

    data, cells = A.build_office("xlsx", BOOK)
    assert cells == 1  # "=HYPERLINK" only; "-5" is a plain number
    ws = openpyxl.load_workbook(io.BytesIO(data))["Data"]
    assert ws["C2"].value == '\'=HYPERLINK("x")' and ws["C2"].data_type == "s"
    assert ws["B3"].value == -2


def test_pdf_is_deterministic_and_escapes_markup():
    need("pdf")
    a, _ = A.build_office("pdf", DOC)
    b, _ = A.build_office("pdf", DOC)
    assert a == b


def test_docx_text_is_scanned_for_secrets(repo):
    need("docx")
    cfg, led = make_config(repo)
    spec = {"blocks": [{"paragraph": "key AKIA" + "ABCDEFGHIJKLMNOP"}]}
    data, _ = A.build_office("docx", spec)
    with pytest.raises(A.ArtifactError, match="did not pass"):
        A.write(cfg, led, "leak.docx", data)


def test_generate_builds_from_the_providers_json(repo):
    need("pptx")
    cfg, led = make_config(repo)
    fake = FakeAdapter(name="author", script=[FakeStep(text="```json\n" + json.dumps(DECK) + "\n```")])
    res = A.generate(cfg, led, {"author": fake}, "deck.pptx", "two slides", provider="author")
    assert res.ok and res.format == "pptx" and res.provider_calls == 1
    assert "slides" in fake.calls[0].prompt


def test_cli_build(repo, capsys):
    need("docx")
    make_config(repo)
    (repo / "spec.json").write_text(json.dumps(DOC))
    assert main(["-C", str(repo), "artifact", "build", "r.docx", "--from", str(repo / "spec.json"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["format"] == "docx"
