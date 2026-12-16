"""Документы, которые помощник делает по просьбе: таблица (xlsx), документ (docx), PDF.

Содержимое одно на все форматы: заголовок, абзацы и таблица (первая строка — шапка).
"""

import io
from datetime import datetime
from pathlib import Path

FORMATS = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}
MAX_ROWS = 2000
MAX_COLS = 30

# шрифт с кириллицей для PDF: в контейнере — DejaVu (fonts-dejavu-core), локально — системный
FONTS = [Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("C:/Windows/Fonts/arial.ttf"),
         Path("/Library/Fonts/Arial Unicode.ttf")]


class DocError(ValueError):
    pass


def _cells(table) -> list[list[str]]:
    rows = []
    for row in (table or [])[:MAX_ROWS]:
        if not isinstance(row, (list, tuple)):
            row = [row]
        rows.append(["" if c is None else str(c) for c in row[:MAX_COLS]])
    width = max((len(r) for r in rows), default=0)
    return [r + [""] * (width - len(r)) for r in rows]


def _xlsx(title: str, paragraphs: list[str], rows: list[list[str]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    ws = wb.active
    ws.title = (title or "Лист")[:31].translate(str.maketrans({c: " " for c in "[]:*?/\\"}))
    r = 1
    if title:
        ws.cell(r, 1, title).font = Font(bold=True, size=14)
        r += 1
    for p in paragraphs:
        ws.cell(r, 1, p)
        r += 1
    if title or paragraphs:
        r += 1
    head = r
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            c = ws.cell(r + i, j + 1, _number(v))
            if i == 0:
                c.font = Font(bold=True)
            c.alignment = Alignment(wrap_text=True, vertical="top")
    if rows:
        ws.freeze_panes = ws.cell(head + 1, 1)
        for j in range(len(rows[0])):
            width = max(len(str(rows[i][j])) for i in range(len(rows)))
            ws.column_dimensions[ws.cell(head, j + 1).column_letter].width = min(max(width + 2, 8), 60)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _number(v: str):
    """Числа в таблице — числами (чтобы считались), остальное — текстом. Телефоны и коды с ведущим 0 — текст."""
    s = v.strip().replace(" ", "").replace(",", ".")
    if s and not s.startswith(("0", "+")) and s.replace(".", "", 1).lstrip("-").isdigit() and len(s) < 15:
        return float(s) if "." in s else int(s)
    return v


def _docx(title: str, paragraphs: list[str], rows: list[list[str]]) -> bytes:
    from docx import Document

    d = Document()
    if title:
        d.add_heading(title, level=1)
    for p in paragraphs:
        d.add_paragraph(p)
    if rows:
        t = d.add_table(rows=len(rows), cols=len(rows[0]))
        t.style = "Table Grid"
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                cell = t.cell(i, j)
                cell.text = v
                if i == 0:
                    for run in cell.paragraphs[0].runs:
                        run.bold = True
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _pdf(title: str, paragraphs: list[str], rows: list[list[str]]) -> bytes:
    from fpdf import FPDF

    font = next((f for f in FONTS if f.exists()), None)
    if font is None:
        raise DocError("Нет шрифта с кириллицей для PDF")
    pdf = FPDF(orientation="L" if rows and len(rows[0]) > 5 else "P")
    pdf.set_auto_page_break(True, margin=12)
    pdf.add_font("Main", "", str(font))
    bold = font.with_name(font.stem + "-Bold" + font.suffix) if "DejaVu" in font.name else font.with_name("arialbd.ttf")
    pdf.add_font("Main", "B", str(bold if bold.exists() else font))   # шапка таблицы — жирным (или тем же шрифтом)
    pdf.add_page()
    if title:
        pdf.set_font("Main", size=16)
        pdf.multi_cell(0, 9, title, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
    pdf.set_font("Main", size=11)
    for p in paragraphs:
        pdf.multi_cell(0, 6, p, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)
    if rows:
        pdf.ln(2)
        pdf.set_font("Main", size=10)
        with pdf.table(first_row_as_headings=True, line_height=6) as table:
            for row in rows:
                r = table.row()
                for v in row:
                    r.cell(v)
    return bytes(pdf.output())


def make(fmt: str, title: str = "", paragraphs: list | None = None, table: list | None = None) -> tuple[bytes, str]:
    """(данные, mime) документа нужного формата."""
    fmt = (fmt or "").lower().lstrip(".")
    if fmt not in FORMATS:
        raise DocError(f"Формат: {', '.join(FORMATS)}")
    paras = [str(p) for p in (paragraphs or []) if str(p).strip()][:200]
    rows = _cells(table)
    if not (title or paras or rows):
        raise DocError("Пустой документ: нужен заголовок, текст или таблица")
    build = {"xlsx": _xlsx, "docx": _docx, "pdf": _pdf}[fmt]
    return build(" ".join(str(title or "").split())[:200], paras, rows), FORMATS[fmt]


def filename(name: str, fmt: str) -> str:
    clean = "".join(ch for ch in (name or "") if ch.isalnum() or ch in " -_.,()").strip(" .")[:80]
    return f"{clean or 'Документ ' + datetime.now().strftime('%d.%m.%Y')}.{fmt}"
