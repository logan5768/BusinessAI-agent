import io
import json
import zipfile

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from kot.connectors import FolderConnector, GoogleDriveConnector, load
from kot.extract import extract
from kot.house import House


def zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def test_extract_office_formats():
    docx = zip_bytes({"word/document.xml": "<w:document><w:p><w:t>Договор поставки</w:t></w:p><w:p><w:t>Срок 30 дней</w:t></w:p></w:document>"})
    assert extract("d.docx", docx) == "Договор поставки\nСрок 30 дней"
    xlsx = zip_bytes({
        "xl/sharedStrings.xml": "<sst><si><t>Товар</t></si><si><t>Поддоны</t></si></sst>",
        "xl/worksheets/sheet1.xml": '<worksheet><sheetData><row><c t="s"><v>0</v></c><c><v>Кол-во</v></c></row>'
                                    '<row><c t="s"><v>1</v></c><c><v>40</v></c></row></sheetData></worksheet>',
    })
    assert "Поддоны\t40" in extract("t.xlsx", xlsx)
    assert extract("a.txt", "привет".encode("cp1251")) == "привет"
    assert extract("broken.docx", b"not a zip") == ""
    assert extract("photo.jpg", b"\xff\xd8") == ""


def test_house_memory_and_files(tmp_path):
    h = House(tmp_path)
    fid = h.store_file(7, "отчёт.txt", "Отгрузка поддонов в пятницу".encode(), "Склад", "Иван", "2026-12-15")
    assert h.store_file(7, "отчёт.txt", b"dup", "Склад", "Иван", "2026-12-15") == fid   # не дублирует
    found = h.search_files("поддоны")
    assert found and found[0]["filename"] == "отчёт.txt" and "поддонов" in found[0]["snippet"]
    h.set_memory("Склад", ["Поставщик фрез — ТехноФреза"])
    assert h.memory("Склад") == ["Поставщик фрез — ТехноФреза"] and h.memory("Офис") == []
    assert (tmp_path / "files").is_dir() and (tmp_path / "secrets").is_dir()


async def test_folder_connector(tmp_path):
    docs = tmp_path / "docs"
    (docs / "Регламенты").mkdir(parents=True)
    (docs / "Регламенты" / "отпуск.txt").write_text("Заявление на отпуск подаётся за две недели", encoding="utf-8")
    c = FolderConnector("Документы", str(docs))
    found = await c.search("отпуск")
    assert found[0]["id"].endswith("отпуск.txt")
    assert "две недели" in await c.read(found[0]["id"])
    try:
        await c.read("../../etc/passwd")
        raise AssertionError("выход за пределы папки")
    except FileNotFoundError:
        pass

    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "connectors.yaml").write_text(f"- type: folder\n  name: Документы\n  path: {docs.as_posix()}\n", encoding="utf-8")
    assert list(load(secrets)) == ["Документы"]
    assert load(tmp_path / "нет") == {}


async def test_google_drive_connector_with_fake_api():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path.endswith("/token"):
            assert b"jwt-bearer" in req.content
            return httpx.Response(200, json={"access_token": "abc", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer abc"
        if req.url.path.endswith("/files"):
            assert "fullText contains 'отпуск'" in req.url.params["q"]
            return httpx.Response(200, json={"files": [{"id": "f1", "name": "Регламент", "modifiedTime": "2026-12-01T00:00:00Z"}]})
        if req.url.path.endswith("/export"):
            return httpx.Response(200, text="Текст регламента")
        return httpx.Response(200, json={"name": "Регламент", "mimeType": "application/vnd.google-apps.document"})

    account = {"client_email": "bot@example.iam.gserviceaccount.com", "private_key": pem,
               "token_uri": "https://oauth2.googleapis.com/token"}
    c = GoogleDriveConnector("Диск", account, transport=httpx.MockTransport(handler))
    assert (await c.search("отпуск"))[0]["title"] == "Регламент"
    assert await c.read("f1") == "Текст регламента"
    jwt = seen[0].content.decode().split("assertion=")[1]
    header = json.loads(__import__("base64").urlsafe_b64decode(jwt.split(".")[0] + "=="))
    assert header["alg"] == "RS256"
