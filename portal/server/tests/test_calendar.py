"""Календарь групп: события для всех и по тегам, права, предпросмотр документов."""
from datetime import datetime, timedelta, timezone

from .test_chats import main_group, people, topic_id


def iso(days: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


async def test_events_by_tags(owner, make_client):
    (a, ma), (b, mb), _ = await people(owner, make_client)    # a — Склад, b — Продажи
    g = await main_group(a)
    r = await owner.post(f"/api/chats/{g['id']}/events", json={"title": "Собрание", "starts_at": iso(1)})
    assert r.status_code == 200 and r.json()["tags"] == []
    r = await owner.post(f"/api/chats/{g['id']}/events",
                         json={"title": "Инвентаризация", "starts_at": iso(2), "tags": ["Склад", "нет такого"]})
    inv = r.json()
    assert inv["tags"] == ["Склад"]
    # все видят все события; mine — только события своего тега
    mine = lambda c: [(e["title"], e["mine"]) for e in c]   # noqa: E731
    assert mine((await a.get(f"/api/chats/{g['id']}/events")).json()) == [("Собрание", False), ("Инвентаризация", True)]
    assert mine((await b.get(f"/api/chats/{g['id']}/events")).json()) == [("Собрание", False), ("Инвентаризация", False)]
    assert (await a.get(f"/api/chats/{g['id']}")).json()["next_event"]["title"] == "Собрание"

    # сотрудник отмечает события только своим тегом
    assert (await b.post(f"/api/chats/{g['id']}/events", json={"title": "Всем", "starts_at": iso(3)})).status_code == 403
    assert (await b.post(f"/api/chats/{g['id']}/events", json={"title": "Чужое", "starts_at": iso(3),
                                                               "tags": ["Склад"]})).status_code == 403
    own = (await b.post(f"/api/chats/{g['id']}/events", json={"title": "Клиент", "starts_at": iso(3),
                                                              "tags": ["Продажи"]})).json()
    assert own["can_edit"] and own["mine"]
    assert (await b.patch(f"/api/events/{own['id']}", json={"tags": ["Склад"]})).status_code == 403
    assert (await a.patch(f"/api/events/{own['id']}", json={"title": "x"})).status_code == 403   # не автор
    r = await b.patch(f"/api/events/{own['id']}", json={"place": "Переговорная", "ends_at": iso(2)})
    assert r.status_code == 422                                   # окончание раньше начала
    assert (await owner.delete(f"/api/events/{own['id']}")).status_code == 200   # администратор может


async def test_level2_calendar_hidden(owner, make_client):
    (a, _), _, _ = await people(owner, make_client)
    groups = [c for c in (await owner.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 2]
    r = await owner.post(f"/api/chats/{groups[0]['id']}/events", json={"title": "Совет", "starts_at": iso(1)})
    assert r.status_code == 200
    assert (await a.get(f"/api/chats/{groups[0]['id']}/events")).status_code in (403, 404)


async def test_document_preview(owner, make_client):
    from app import demo
    (a, _), _, _ = await people(owner, make_client)
    g = await main_group(a)
    files = [("План.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
              demo.xlsx({"Неделя": [["Изделие", "Кол-во"], ["Панель", 120]], "Итого": [["Всего", 120]]})),
             ("Регламент.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
              demo.docx("Регламент", ["Первый пункт", "Второй пункт"])),
             ("Остатки.csv", "text/csv", "Материал;Остаток\nПлита;14\n".encode())]
    sklad = await topic_id(a, g["id"], "Склад")
    r = await a.post(f"/api/chats/{g['id']}/media", data={"topic_id": str(sklad)}, files=[("files", (n, d, m)) for n, m, d in files])
    assert r.status_code == 200, r.text
    atts = {x["filename"]: x["id"] for x in r.json()["attachments"]}
    p = (await a.get(f"/api/files/{atts['План.xlsx']}/preview")).json()
    assert p["kind"] == "table" and [s["name"] for s in p["sheets"]] == ["Неделя", "Итого"]
    assert p["sheets"][0]["rows"] == [["Изделие", "Кол-во"], ["Панель", "120"]]
    p = (await a.get(f"/api/files/{atts['Регламент.docx']}/preview")).json()
    assert p["kind"] == "text" and p["paragraphs"][0] == {"text": "Регламент", "heading": True}
    p = (await a.get(f"/api/files/{atts['Остатки.csv']}/preview")).json()
    assert p["sheets"][0]["rows"][1] == ["Плита", "14"]


async def test_assistant_sees_calendar_as_requester(owner, make_client):
    (a, ma), (b, mb), _ = await people(owner, make_client)    # a — Склад, b — Продажи
    g = await main_group(a)
    await owner.post(f"/api/chats/{g['id']}/events", json={"title": "Всем", "starts_at": iso(1)})
    await owner.post(f"/api/chats/{g['id']}/events", json={"title": "Складу", "starts_at": iso(2), "tags": ["Склад"]})
    kot = make_client()
    kot.headers["Authorization"] = "Bearer kot1-secret"
    seen = lambda r: [(e["title"], e["mine"]) for e in r.json()]   # noqa: E731
    assert seen(await kot.get("/api/worker/events", params={"user_id": ma["id"]})) == [("Всем", False), ("Складу", True)]
    assert seen(await kot.get("/api/worker/events", params={"user_id": mb["id"]})) == [("Всем", False), ("Складу", False)]


async def test_local_time_is_stored_as_utc(owner, make_client):
    (a, _), _, _ = await people(owner, make_client)
    g = await main_group(a)
    r = await owner.post(f"/api/chats/{g['id']}/events", json={"title": "Киев", "starts_at": "2030-01-10T16:00:00+02:00"})
    got = (await a.get(f"/api/chats/{g['id']}/events")).json()[0]["starts_at"]
    assert r.status_code == 200 and got.startswith("2030-01-10T14:00:00")
