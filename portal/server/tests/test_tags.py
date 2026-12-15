"""Теги: отдел = тег с названием топика и тем же цветом шарика; создание, переименование, удаление."""
from .test_chats import main_group, people


async def tags_of(client):
    return {t["name"]: t for t in (await client.get("/api/company")).json()["tags"]}


async def test_department_tag_colors_match_topics(owner, make_client):
    (a, _), _, _ = await people(owner, make_client)
    tags = await tags_of(a)
    assert {"Продажи", "Склад"} <= set(tags) and tags["Руководитель"]["special"]
    g = await main_group(a)
    topics = {t["title"]: t for t in (await a.get(f"/api/chats/{g['id']}")).json()["topics"]}
    assert topics["Склад"]["dept"] == tags["Склад"]["color"]
    assert topics["Общий"]["dept"] is None


async def test_create_rename_delete_tags(owner, make_client):
    (a, ma), _, _ = await people(owner, make_client)      # a — Склад
    g = await main_group(a)
    # тег без топика — можно; сотрудник выбирает его сам
    assert (await owner.post("/api/admin/tags", json={"name": "Логистика"})).status_code == 200
    assert (await owner.post("/api/admin/tags", json={"name": "логистика"})).status_code == 409
    assert (await a.post("/api/admin/tags", json={"name": "Х"})).status_code == 403
    assert (await a.patch("/api/me", json={"department": "Логистика"})).json()["department"] == "Логистика"
    # топик отдела создаёт тег с таким же названием
    r = await owner.post(f"/api/admin/groups/{g['id']}/topics", json={"title": "Монтаж", "department": True})
    mount = r.json()
    assert "Монтаж" in await tags_of(a) and mount["dept"] == (await tags_of(a))["Монтаж"]["color"]
    # переименование топика отдела переименовывает тег (и у сотрудников)
    await a.patch("/api/me", json={"department": "Монтаж"})
    await owner.patch(f"/api/admin/topics/{mount['id']}", json={"title": "Монтаж и сборка"})
    assert "Монтаж и сборка" in await tags_of(a)
    assert (await a.get("/api/me")).json()["department"] == "Монтаж и сборка"
    # смена цвета — у тега и у шарика
    await owner.patch("/api/admin/tags/Монтаж и сборка", json={"color": 7})
    topics = {t["title"]: t for t in (await a.get(f"/api/chats/{g['id']}")).json()["topics"]}
    assert topics["Монтаж и сборка"]["dept"] == 7
    # удаление: тег снимается с сотрудников, топик становится обычным
    await owner.delete("/api/admin/tags/Монтаж и сборка")
    assert (await a.get("/api/me")).json()["department"] is None
    topics = {t["title"]: t for t in (await a.get(f"/api/chats/{g['id']}")).json()["topics"]}
    assert topics["Монтаж и сборка"]["dept"] is None
    # особые теги создаёт только владелец
    assert (await owner.post("/api/admin/tags", json={"name": "Кадры", "special": True})).json()["tags"][-1]["special"]


async def test_rename_own_assistant_chat(owner, make_client):
    (a, _), _, _ = await people(owner, make_client)
    chats = (await a.get("/api/chats")).json()
    kot = next(c for c in chats if c["kind"] == "assistant")
    r = await a.patch(f"/api/chats/{kot['id']}/look", json={"title": "Робот", "icon": "🍕"})
    assert r.status_code == 200 and r.json()["title"] == "Робот" and r.json()["icon"] == "🍕"
    assert (await a.patch(f"/api/chats/{kot['id']}/look", json={"icon": "🤡"})).status_code == 422
    g = await main_group(a)
    assert (await a.patch(f"/api/chats/{g['id']}/look", json={"title": "x"})).status_code == 403
    r = await a.patch(f"/api/chats/{kot['id']}/look", json={"title": "", "icon": ""})
    assert r.json()["title"] == "Кот ИИ" and r.json()["icon"] is None


async def test_hide_private_chat_for_myself(owner, make_client):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    dm = (await a.post(f"/api/dm/{mb['id']}")).json()["chat_id"]
    await a.post(f"/api/chats/{dm}/messages", json={"text": "Привет"})
    ids = lambda c: [x["id"] for x in c.json()]   # noqa: E731
    assert (await a.post(f"/api/chats/{dm}/hide")).status_code == 200
    assert dm not in ids(await a.get("/api/chats"))
    assert dm in ids(await b.get("/api/chats"))                     # у собеседника переписка осталась
    await b.post(f"/api/chats/{dm}/messages", json={"text": "Ответ"})
    assert dm in ids(await a.get("/api/chats"))                     # новое сообщение вернуло её
    await a.post(f"/api/chats/{dm}/hide")
    assert (await a.post(f"/api/dm/{mb['id']}")).json()["chat_id"] == dm
    assert dm in ids(await a.get("/api/chats"))                     # открыл снова — вернулась
    g = await main_group(a)
    assert (await a.post(f"/api/chats/{g['id']}/hide")).status_code == 422
