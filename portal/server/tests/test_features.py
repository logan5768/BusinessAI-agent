import io

from PIL import Image
from sqlalchemy import select

from app import db
from app.models import Attachment
from app.storage import storage

from .conftest import register
from .test_auth import group_qr
from .test_chats import main_group, people, topic_id


def png_bytes(w=1200, h=800) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 120, 40)).save(buf, "PNG")
    return buf.getvalue()


async def send_file(client, chat_id, topic, name, data, mime, **form):
    return await client.post(f"/api/chats/{chat_id}/media",
                             data={"topic_id": str(topic) if topic else "", **form},
                             files={"files": (name, data, mime)})


async def test_photo_document_voice(owner, make_client):
    (a, _), (b, _), _ = await people(owner, make_client)
    chat = await main_group(a)
    sklad = await topic_id(a, chat["id"], "Склад")

    r = await send_file(a, chat["id"], sklad, "photo.png", png_bytes(), "image/png", text="Новая партия")
    assert r.status_code == 200, r.text
    att = r.json()["attachments"][0]
    assert att["kind"] == "photo" and (att["width"], att["height"]) == (1200, 800) and att["thumb_url"]
    thumb = await b.get(att["thumb_url"])
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg"
    assert max(Image.open(io.BytesIO(thumb.content)).size) == 480
    assert (await b.get(att["url"])).content == png_bytes()

    r = await send_file(a, chat["id"], sklad, "отчёт.txt", "итого 42".encode(), "text/plain")
    doc = r.json()["attachments"][0]
    assert doc["kind"] == "file" and doc["filename"] == "отчёт.txt"
    got = await b.get(doc["url"])
    assert got.text == "итого 42" and "attachment" in got.headers["content-disposition"]

    r = await send_file(a, chat["id"], sklad, "voice.webm", b"\x1aE\xdf\xa3fake", "audio/webm",
                        voice="true", duration="3.5")
    v = r.json()["attachments"][0]
    assert v["kind"] == "voice" and v["duration"] == 3.5

    # «картинка», которая не картинка, сохраняется как файл
    r = await send_file(a, chat["id"], sklad, "broken.jpg", b"not an image", "image/jpeg")
    assert r.json()["attachments"][0]["kind"] == "file"


async def test_file_access_and_storage_levels(owner, make_client):
    (a, _), (b, _), (d, _) = await people(owner, make_client)
    chat = await main_group(a)
    docs = await topic_id(a, chat["id"], "Документы")
    r = await send_file(a, chat["id"], docs, "скан.png", png_bytes(100, 100), "image/png")
    url = r.json()["attachments"][0]["url"]
    assert (await b.get(url)).status_code == 404      # чужой приём документов
    assert (await d.get(url)).status_code == 200      # получатель документов

    level2 = next(c for c in (await owner.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 2)
    general2 = await topic_id(owner, level2["id"], "Общий")
    r = await send_file(owner, level2["id"], general2, "секрет.png", png_bytes(50, 50), "image/png")
    att2 = r.json()["attachments"][0]
    secret_id = r.json()["id"]
    assert (await a.get(att2["url"])).status_code == 404
    async with db.Session() as s:
        stored = await s.get(Attachment, att2["id"])
        assert stored.level == 2 and storage.path(2, stored.key).exists()

    # пересылка в группу первого уровня копирует файл в хранилище первого уровня
    sklad = await topic_id(owner, chat["id"], "Склад")
    r = await owner.post(f"/api/messages/{secret_id}/forward", json={"chat_id": chat["id"], "topic_id": sklad})
    assert r.status_code == 200 and r.json()["forward"]["chat"] == level2["title"]
    fwd_att = r.json()["attachments"][0]
    async with db.Session() as s:
        copied = await s.get(Attachment, fwd_att["id"])
        assert copied.level == 1 and storage.path(1, copied.key).exists()
    assert (await a.get(fwd_att["url"])).status_code == 200
    # сотрудник первого уровня не может переслать то, чего не видит
    assert (await a.post(f"/api/messages/{secret_id}/forward", json={"chat_id": chat["id"], "topic_id": sklad})).status_code == 404


async def test_reactions(owner, make_client):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    chat = await main_group(a)
    sklad = await topic_id(a, chat["id"], "Склад")
    assert "👍" in (await a.get("/api/reactions")).json()["reactions"]
    r = await a.post(f"/api/chats/{chat['id']}/messages", json={"text": "Привезли плиты", "topic_id": sklad})

    mid = r.json()["id"]
    await b.post(f"/api/messages/{mid}/react", json={"emoji": "👍"})
    r = await a.post(f"/api/messages/{mid}/react", json={"emoji": "👍"})
    assert r.json()["reactions"] == [{"emoji": "👍", "count": 2, "user_ids": [mb["id"], ma["id"]]}]
    r = await b.post(f"/api/messages/{mid}/react", json={"emoji": "👍"})   # повторно — снять
    assert r.json()["reactions"][0]["count"] == 1
    assert (await b.post(f"/api/messages/{mid}/react", json={"emoji": "🤡"})).status_code == 422   # нет в наборе
    assert (await b.post(f"/api/messages/{mid}/react", json={"emoji": "привет"})).status_code == 422
    r = await b.post(f"/api/messages/{mid}/react", json={"emoji": "🍕"})   # через «+» — любое из набора
    assert "🍕" in [x["emoji"] for x in r.json()["reactions"]]


async def test_polls(owner, make_client):
    (a, _), (b, _), _ = await people(owner, make_client)
    chat = await main_group(a)
    t = await topic_id(a, chat["id"], "Общий")
    r = await a.post(f"/api/chats/{chat['id']}/polls",
                     json={"topic_id": t, "question": "Сколько детей?", "options": ["0", "1", "2", "3+"]})
    poll = r.json()
    assert poll["kind"] == "poll" and poll["poll"]["total_voters"] == 0
    assert (await b.post(f"/api/messages/{poll['id']}/vote", json={"options": [1, 2]})).status_code == 422
    r = await b.post(f"/api/messages/{poll['id']}/vote", json={"options": [2]})
    p = r.json()["poll"]
    assert p["my"] == [2] and p["options"][2]["count"] == 1 and p["options"][2]["voters"] == ["Анна Сидорова"]
    assert (await b.post(f"/api/messages/{poll['id']}/close-poll")).status_code == 403
    assert (await a.post(f"/api/messages/{poll['id']}/close-poll")).json()["poll"]["closed"] is True
    assert (await b.post(f"/api/messages/{poll['id']}/vote", json={"options": [0]})).status_code == 400

    r = await a.post(f"/api/chats/{chat['id']}/polls", json={"topic_id": t, "question": "Анонимно?",
                                                            "options": ["да", "нет"], "anonymous": True})
    r = await b.post(f"/api/messages/{r.json()['id']}/vote", json={"options": [0]})
    assert r.json()["poll"]["options"][0]["voters"] is None and r.json()["poll"]["options"][0]["count"] == 1


async def test_pins(owner, make_client):
    (a, _), (b, mb), _ = await people(owner, make_client)
    chat = await main_group(a)
    t = await topic_id(a, chat["id"], "Общий")
    mid = (await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": t, "text": "Важно"})).json()["id"]
    assert (await a.post(f"/api/messages/{mid}/pin")).status_code == 403
    assert (await owner.post(f"/api/messages/{mid}/pin")).status_code == 200
    pins = (await b.get(f"/api/chats/{chat['id']}/pins", params={"topic_id": t})).json()
    assert [p["text"] for p in pins] == ["Важно"]
    dm = (await a.post(f"/api/dm/{mb['id']}")).json()["chat_id"]
    dmid = (await a.post(f"/api/chats/{dm}/messages", json={"text": "Наш адрес"})).json()["id"]
    assert (await b.post(f"/api/messages/{dmid}/pin")).status_code == 200


async def test_search_respects_visibility(owner, make_client):
    (a, _), (b, _), _ = await people(owner, make_client)
    chat = await main_group(a)
    sklad = await topic_id(a, chat["id"], "Склад")
    docs = await topic_id(a, chat["id"], "Документы")
    await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": sklad, "text": "Поддоны приехали"})
    await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": docs, "text": "Поддоны счёт личный"})
    assert len((await a.get("/api/search", params={"q": "Поддоны"})).json()) == 2
    found = (await b.get("/api/search", params={"q": "Поддоны"})).json()
    assert [m["text"] for m in found] == ["Поддоны приехали"]
    level2 = next(c for c in (await owner.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 2)
    g2 = await topic_id(owner, level2["id"], "Общий")
    await owner.post(f"/api/chats/{level2['id']}/messages", json={"topic_id": g2, "text": "Поддоны бюджет"})
    assert [m["text"] for m in (await b.get("/api/search", params={"q": "Поддоны"})).json()] == ["Поддоны приехали"]
