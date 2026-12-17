"""Office files (M5 Batch 4): DOCX, XLSX, PPTX and PDF, built from a small JSON document spec.

This is the optional `[office]` extra (`pip install "agentforge-kernel[office]"`: python-docx, openpyxl, python-pptx,
reportlab). Without it the core still runs and these formats are refused with an install hint. Each library is
imported inside the function that needs it.

Spec shapes (the provider is asked for exactly these, and user files use them too):

    docx / pdf: {"title": "...", "blocks": [{"heading": "...", "level": 1}, {"paragraph": "..."},
                                             {"bullets": ["...", "..."]}, {"table": [["h1", "h2"], ["a", "b"]]}]}
    xlsx:       {"sheets": [{"name": "Sheet1", "rows": [["h1", "h2"], ["a", 1]]}]}
    pptx:       {"title": "...", "slides": [{"title": "...", "bullets": ["...", "..."]}]}

Text is placed as text: no macros, no formulas (an xlsx cell that a spreadsheet would run as a formula gets a leading
apostrophe, as in CSV), no links that run anything, no embedded files.
"""

from __future__ import annotations

import io
import re

OFFICE = ("docx", "xlsx", "pptx", "pdf")
MAX_BLOCKS = 2000
MAX_CELLS = 200_000
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_PLAIN_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
INSTALL = 'install the optional office extra: pip install "agentforge-kernel[office]"'


class OfficeError(ValueError):
    pass


def available(fmt: str) -> bool:
    mod = {"docx": "docx", "xlsx": "openpyxl", "pptx": "pptx", "pdf": "reportlab"}[fmt]
    try:
        __import__(mod)
    except ImportError:
        return False
    return True


def _text(v, field: str, limit: int = 20_000) -> str:
    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
        raise OfficeError(f"{field} must be text")
    s = str(v)
    if len(s) > limit:
        raise OfficeError(f"{field} is longer than {limit} characters")
    return "".join(ch for ch in s if ch in "\n\t" or ord(ch) >= 32)  # XML-illegal control characters dropped


def check_spec(fmt: str, spec) -> dict:
    """The spec validated for one format (OfficeError when it does not fit)."""
    if not isinstance(spec, dict):
        raise OfficeError("the spec must be a JSON object")
    if fmt in ("docx", "pdf"):
        blocks = spec.get("blocks")
        if not isinstance(blocks, list) or not blocks:
            raise OfficeError('a document spec needs a non-empty "blocks" list')
        if len(blocks) > MAX_BLOCKS:
            raise OfficeError(f"more than {MAX_BLOCKS} blocks")
        for i, b in enumerate(blocks):
            if not isinstance(b, dict) or len({"heading", "paragraph", "bullets", "table"} & set(b)) != 1:
                raise OfficeError(f"block {i + 1} needs exactly one of heading, paragraph, bullets, table")
            if "table" in b:
                rows = b["table"]
                if not isinstance(rows, list) or not rows or not all(isinstance(r, list) and r for r in rows):
                    raise OfficeError(f"block {i + 1}: a table is a list of non-empty rows")
                if len({len(r) for r in rows}) != 1:
                    raise OfficeError(f"block {i + 1}: table rows have different lengths")
            if "bullets" in b and not (isinstance(b["bullets"], list) and b["bullets"]):
                raise OfficeError(f"block {i + 1}: bullets is a non-empty list")
    elif fmt == "xlsx":
        sheets = spec.get("sheets")
        if not isinstance(sheets, list) or not sheets:
            raise OfficeError('a workbook spec needs a non-empty "sheets" list')
        names, cells = set(), 0
        for s in sheets:
            if not isinstance(s, dict) or not isinstance(s.get("rows"), list):
                raise OfficeError('each sheet needs "rows" (a list of lists)')
            name = _text(s.get("name") or f"Sheet{len(names) + 1}", "sheet name", 31)
            if re.search(r"[\[\]:*?/\\]", name) or name.lower() in names:
                raise OfficeError(f"invalid or repeated sheet name {name!r}")
            names.add(name.lower())
            for r in s["rows"]:
                if not isinstance(r, list):
                    raise OfficeError("each row is a list of cells")
                cells += len(r)
        if cells > MAX_CELLS:
            raise OfficeError(f"more than {MAX_CELLS} cells")
    elif fmt == "pptx":
        slides = spec.get("slides")
        if not isinstance(slides, list) or not slides:
            raise OfficeError('a presentation spec needs a non-empty "slides" list')
        if len(slides) > 500:
            raise OfficeError("more than 500 slides")
        for i, s in enumerate(slides):
            if not isinstance(s, dict) or not s.get("title"):
                raise OfficeError(f"slide {i + 1} needs a title")
            if "bullets" in s and not isinstance(s["bullets"], list):
                raise OfficeError(f"slide {i + 1}: bullets is a list")
    else:
        raise OfficeError(f"{fmt} is not an office format")
    return spec


def build(fmt: str, spec: dict) -> tuple[bytes, int]:
    """(file bytes, cells neutralized) for a validated spec. OfficeError when the extra is missing."""
    check_spec(fmt, spec)
    if not available(fmt):
        raise OfficeError(f"{fmt} needs the office extra: {INSTALL}")
    if fmt == "docx":
        return _docx(spec), 0
    if fmt == "xlsx":
        return _xlsx(spec)
    if fmt == "pptx":
        return _pptx(spec), 0
    return _pdf(spec), 0


def _docx(spec) -> bytes:
    import docx

    d = docx.Document()
    if spec.get("title"):
        d.core_properties.title = _text(spec["title"], "title", 500)
        d.add_heading(_text(spec["title"], "title", 500), level=0)
    for b in spec["blocks"]:
        if "heading" in b:
            d.add_heading(_text(b["heading"], "heading", 500), level=min(max(int(b.get("level", 1)), 1), 6))
        elif "paragraph" in b:
            d.add_paragraph(_text(b["paragraph"], "paragraph"))
        elif "bullets" in b:
            for item in b["bullets"]:
                d.add_paragraph(_text(item, "bullet"), style="List Bullet")
        else:
            rows = b["table"]
            t = d.add_table(rows=len(rows), cols=len(rows[0]))
            t.style = "Table Grid"
            for r, row in enumerate(rows):
                for c, v in enumerate(row):
                    t.cell(r, c).text = _text(v, "table cell", 2000)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _cell(v):
    """A number stays a number; text that a spreadsheet would run as a formula gets a leading apostrophe."""
    if isinstance(v, bool) or v is None:
        return ("" if v is None else str(v)), False
    if isinstance(v, (int, float)):
        return v, False
    s = _text(v, "cell", 32_000)
    if s and s.startswith(_FORMULA_START) and not _PLAIN_NUMBER.match(s):
        return "'" + s, True
    return s, False


def _xlsx(spec) -> tuple[bytes, int]:
    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    neutralized = 0
    for i, s in enumerate(spec["sheets"]):
        ws = wb.create_sheet(_text(s.get("name") or f"Sheet{i + 1}", "sheet name", 31))
        for row in s["rows"]:
            out = []
            for v in row:
                value, changed = _cell(v)
                neutralized += changed
                out.append(value)
            ws.append(out)
        for row in ws.iter_rows():  # openpyxl treats a string starting with "=" as a formula: force text
            for c in row:
                if isinstance(c.value, str):
                    c.data_type = "s"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), neutralized


def _pptx(spec) -> bytes:
    from pptx import Presentation

    p = Presentation()
    if spec.get("title"):
        p.core_properties.title = _text(spec["title"], "title", 500)
    for s in spec["slides"]:
        bullets = s.get("bullets") or []
        layout = p.slide_layouts[1] if bullets else p.slide_layouts[5]
        slide = p.slides.add_slide(layout)
        slide.shapes.title.text = _text(s["title"], "slide title", 500)
        if bullets:
            body = slide.placeholders[1].text_frame
            body.text = _text(bullets[0], "bullet")
            for item in bullets[1:]:
                body.add_paragraph().text = _text(item, "bullet")
        if s.get("notes"):
            slide.notes_slide.notes_text_frame.text = _text(s["notes"], "notes")
    buf = io.BytesIO()
    p.save(buf)
    return buf.getvalue()


def _pdf(spec) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    buf = io.BytesIO()
    title = _text(spec.get("title") or "", "title", 500)
    doc = SimpleDocTemplate(buf, pagesize=A4, title=title, invariant=1)  # invariant: same input, same bytes
    flow = []
    if title:
        flow += [Paragraph(escape(title), styles["Title"]), Spacer(1, 8)]
    for b in spec["blocks"]:
        if "heading" in b:
            level = min(max(int(b.get("level", 1)), 1), 3)
            flow.append(Paragraph(escape(_text(b["heading"], "heading", 500)), styles[f"Heading{level}"]))
        elif "paragraph" in b:
            text = escape(_text(b["paragraph"], "paragraph")).replace("\n", "<br/>")
            flow += [Paragraph(text, styles["BodyText"]), Spacer(1, 4)]
        elif "bullets" in b:
            items = [ListItem(Paragraph(escape(_text(i, "bullet")), styles["BodyText"])) for i in b["bullets"]]
            flow.append(ListFlowable(items, bulletType="bullet"))
        else:
            rows = [
                [Paragraph(escape(_text(v, "table cell", 2000)), styles["BodyText"]) for v in r] for r in b["table"]
            ]
            t = Table(rows, repeatRows=1)
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey)]))
            flow += [t, Spacer(1, 6)]
    doc.build(flow)
    return buf.getvalue()


# ---------------------------------------------------------------- validation (standard library only)

_PARTS = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}
_PDF_ACTIVE = re.compile(rb"/(JavaScript|JS|Launch|OpenAction|AA|EmbeddedFile|RichMedia|SubmitForm)\b")


def validate(fmt: str, data: bytes) -> tuple[str | None, str]:
    """(error, level) for a built file. OOXML: a valid package with its main part and no macros, reopened by its
    library when installed ("full"). PDF: header, trailer and no active content ("basic": no PDF parser here)."""
    import zipfile

    if fmt == "pdf":
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
            return "not a complete PDF (header or end marker missing)", "basic"
        m = _PDF_ACTIVE.search(data)
        if m:
            return f"PDF has active content (/{m.group(1).decode()})", "basic"
        return None, "basic"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "[Content_Types].xml" not in names or _PARTS[fmt] not in names:
                return f"not a {fmt} package (main part missing)", "basic"
            risky = [
                n for n in names if re.search(r"vbaproject\.bin$|/embeddings/|/activex/|\.(exe|dll|js|vbs)$", n.lower())
            ]
            if risky:
                return f"{fmt} contains macros or embedded objects ({risky[0]})", "basic"
            if zf.testzip() is not None:
                return f"{fmt} package is corrupt", "basic"
    except zipfile.BadZipFile as exc:
        return f"not a {fmt} file: {exc}", "basic"
    if not available(fmt):
        return None, "basic"
    try:
        if fmt == "docx":
            import docx

            docx.Document(io.BytesIO(data))
        elif fmt == "xlsx":
            import openpyxl

            openpyxl.load_workbook(io.BytesIO(data), read_only=True).close()
        else:
            from pptx import Presentation

            Presentation(io.BytesIO(data))
    except Exception as exc:  # the library's own reader is the check
        return f"{fmt} does not open: {exc}", "full"
    return None, "full"


def text_of(fmt: str, data: bytes) -> str:
    """Plain text of an OOXML file's XML parts, for the secret scan (PDF: the raw bytes as text)."""
    import zipfile

    if fmt == "pdf":
        return data.decode("latin-1", errors="ignore")
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for n in zf.namelist():
            if n.endswith(".xml"):
                out.append(re.sub(r"<[^>]+>", " ", zf.read(n).decode("utf-8", errors="ignore")))
    return "\n".join(out)
