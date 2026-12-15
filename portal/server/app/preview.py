"""Предпросмотр документов в портале без скачивания: таблицы (xlsx, csv), тексты (docx, txt, md),
презентации (pptx — текст слайдов). PDF браузер показывает сам."""

import csv
import html
import io
import re
import zipfile
from pathlib import Path

MAX_ROWS, MAX_COLS, MAX_PARAS = 500, 40, 2000
TEXT = {".txt", ".md", ".log", ".json", ".xml", ".yaml", ".yml"}
TABLE = {".csv", ".tsv"}


def kind(filename: str, mime: str = "") -> str | None:
    ext = Path(filename).suffix.lower()
    if ext == ".pdf" or mime == "application/pdf":
        return "pdf"
    if ext in (".xlsx", *TABLE):
        return "table"
    if ext in (".docx", ".pptx", *TEXT):
        return "text"
    return None


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _strip(xml: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _xlsx(z: zipfile.ZipFile) -> list[dict]:
    names = z.namelist()
    shared = []
    if "xl/sharedStrings.xml" in names:
        xml = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
        shared = [_strip(si) for si in re.findall(r"<si>(.*?)</si>", xml, re.S)]
    titles = re.findall(r'<sheet [^>]*name="([^"]*)"', z.read("xl/workbook.xml").decode("utf-8", "replace")) \
        if "xl/workbook.xml" in names else []
    sheets = []
    files = sorted((n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
    for i, name in enumerate(files):
        xml = z.read(name).decode("utf-8", "replace")
        rows = []
        for row in re.findall(r"<row[^>]*>(.*?)</row>", xml, re.S)[:MAX_ROWS]:
            cells: list[str] = []
            for attrs, body in re.findall(r"<c([^>]*?)(?:/>|>(.*?)</c>)", row, re.S):
                ref = re.search(r'r="([A-Z]+)\d+"', attrs)
                col = _col(ref.group(1)) if ref else len(cells)
                if col >= MAX_COLS:
                    continue
                v = re.search(r"<v>(.*?)</v>", body or "", re.S)
                if 't="s"' in attrs and v:
                    k = int(v.group(1))
                    value = shared[k] if k < len(shared) else ""
                elif 't="inlineStr"' in attrs:
                    value = _strip(body or "")
                else:
                    value = html.unescape(v.group(1)) if v else ""
                cells += [""] * (col - len(cells))
                cells.append(value)
            rows.append(cells)
        sheets.append({"name": html.unescape(titles[i]) if i < len(titles) else f"Лист {i + 1}", "rows": rows})
    return sheets


def _docx(z: zipfile.ZipFile) -> list[dict]:
    xml = z.read("word/document.xml").decode("utf-8", "replace")
    paras = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S)[:MAX_PARAS]:
        text = _strip(re.sub(r"<w:tab/>", "\t", re.sub(r"<w:br/>", "\n", p)))
        style = re.search(r'<w:pStyle w:val="([^"]*)"', p)
        heading = bool(style and re.match(r"(Heading|Title|\d)", style.group(1)))
        paras.append({"text": text, "heading": heading})
    return paras


def _pptx(z: zipfile.ZipFile) -> list[dict]:
    slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                    key=lambda n: int(re.findall(r"\d+", n)[-1]))
    out = []
    for i, n in enumerate(slides, 1):
        out.append({"text": f"Слайд {i}", "heading": True})
        xml = z.read(n).decode("utf-8", "replace")
        out += [{"text": _strip(p), "heading": False} for p in re.findall(r"<a:p>(.*?)</a:p>", xml, re.S) if _strip(p).strip()]
    return out


def build(filename: str, data: bytes) -> dict:
    """{"kind": "table", "sheets": [...]} | {"kind": "text", "paragraphs": [...]} | {"kind": "none"}"""
    ext = Path(filename).suffix.lower()
    try:
        if ext in TABLE:
            text = _decode(data)
            dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t") if ext == ".csv" else csv.excel_tab
            rows = [r[:MAX_COLS] for _, r in zip(range(MAX_ROWS), csv.reader(io.StringIO(text), dialect))]
            return {"kind": "table", "sheets": [{"name": Path(filename).stem, "rows": rows}]}
        if ext in TEXT:
            return {"kind": "text", "paragraphs": [{"text": line, "heading": False}
                                                    for line in _decode(data[:400_000]).splitlines()[:MAX_PARAS]]}
        if ext in (".xlsx", ".docx", ".pptx"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if ext == ".xlsx":
                    return {"kind": "table", "sheets": _xlsx(z)}
                return {"kind": "text", "paragraphs": (_docx if ext == ".docx" else _pptx)(z)}
    except Exception:  # noqa: BLE001 — повреждённый файл: предпросмотра нет, скачать можно
        pass
    return {"kind": "none"}
