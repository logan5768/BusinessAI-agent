"""Текст из документов для поиска: txt/csv/md/json/html, PDF, DOCX, XLSX, PPTX."""

import io
import re
import zipfile
from pathlib import Path

LIMIT = 200_000   # символов текста на файл
TEXT_EXT = {".txt", ".md", ".csv", ".json", ".xml", ".html", ".htm", ".log", ".yaml", ".yml", ".tsv"}


def _xml_text(xml: str) -> str:
    xml = re.sub(r"</w:p>|</a:p>|<w:tab/>|<w:br/>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml)


def _decode(data: bytes) -> str:
    for enc in ("utf-8", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages[:300])


def _docx(z: zipfile.ZipFile) -> str:
    return _xml_text(z.read("word/document.xml").decode("utf-8", "replace"))


def _pptx(z: zipfile.ZipFile) -> str:
    slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                    key=lambda n: int(re.findall(r"\d+", n)[-1]))
    return "\n\n".join(_xml_text(z.read(n).decode("utf-8", "replace")) for n in slides)


def _xlsx(z: zipfile.ZipFile) -> str:
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        xml = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
        shared = [re.sub(r"<[^>]+>", "", si) for si in re.findall(r"<si>(.*?)</si>", xml, re.S)]
    out = []
    for name in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
        xml = z.read(name).decode("utf-8", "replace")
        rows = []
        for row in re.findall(r"<row[^>]*>(.*?)</row>", xml, re.S):
            cells = []
            for attrs, body in re.findall(r"<c([^>]*)>(.*?)</c>", row, re.S):
                v = re.search(r"<v>(.*?)</v>", body, re.S)
                t = re.search(r"<t[^>]*>(.*?)</t>", body, re.S)
                if 't="s"' in attrs and v:
                    i = int(v.group(1))
                    cells.append(shared[i] if i < len(shared) else "")
                else:
                    cells.append((t or v).group(1) if (t or v) else "")
            rows.append("\t".join(cells))
        out.append(f"# {Path(name).stem}\n" + "\n".join(rows))
    return "\n\n".join(out)


def extract(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    try:
        if ext in TEXT_EXT:
            text = _decode(data)
        elif ext == ".pdf":
            text = _pdf(data)
        elif ext in (".docx", ".xlsx", ".pptx"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                text = {".docx": _docx, ".xlsx": _xlsx, ".pptx": _pptx}[ext](z)
        else:
            return ""
    except Exception:  # noqa: BLE001 — повреждённый файл: ищем только по имени
        return ""
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:LIMIT]
