"""Группы и топики: название и эмодзи группы, закреп и удаление топиков, доводка схемы базы."""
import sqlite3

from sqlalchemy import create_engine, inspect

from app import db
from app.models import Attachment
from app.storage import storage

from .test_chats import main_group, people, topic_id
from .test_features import png_bytes


async def test_rename_group_and_icon(owner, make_client):
    (a, ma), _, _ = await people(owner, make_client)
    g = await main_group(a)
    r = await owner.patch(f"/api/admin/groups/{g['id']}", json={"title": "Команда", "icon": "🏭"})
    assert r.status_code == 200 and r.json()["icon"] == "🏭"
    g2 = await main_group(a)
    assert g2["title"] == "Команда" and g2["icon"] == "🏭"
    assert (await a.patch(f"/api/admin/groups/{g['id']}", json={"title": "x"})).status_code == 403
    assert (await owner.patch(f"/api/admin/groups/{g['id']}", json={"title": "   "})).status_code == 422


async def test_pinned_topics_first_then_admin_order(owner, make_client):
    (a, _), _, _ = await people(owner, make_client)
    g = await main_group(a)
    sales = await topic_id(a, g["id"], "Продажи")
    sklad = await topic_id(a, g["id"], "Склад")
    office = await topic_id(a, g["id"], "Офис")
    before = [t["id"] for t in (await a.get(f"/api/chats/{g['id']}")).json()["topics"]]
    await a.post(f"/api/chats/{g['id']}/messages", json={"topic_id": office, "text": "свежее"})
    assert [t["id"] for t in (await a.get(f"/api/chats/{g['id']}")).json()["topics"]] == before   # сообщения порядок не меняют

    # администратор перетащил: Офис, Склад, Продажи — сверху у всех
    assert (await a.put(f"/api/admin/groups/{g['id']}/topics/order", json={"ids": [office, sklad, sales]})).status_code == 403
    assert (await owner.put(f"/api/admin/groups/{g['id']}/topics/order", json={"ids": [office, sklad, sales]})).status_code == 200
    order = [t["id"] for t in (await a.get(f"/api/chats/{g['id']}")).json()["topics"]]
    assert order[:3] == [office, sklad, sales] and sorted(order) == sorted(before)
    await owner.put(f"/api/admin/groups/{g['id']}/topics/order", json={"ids": [sales]})
    order = [t["id"] for t in (await a.get(f"/api/chats/{g['id']}")).json()["topics"]]
    assert order[:3] == [sales, office, sklad]

    r = await owner.patch(f"/api/admin/topics/{office}", json={"pinned": True})
    assert r.json()["pinned"] is True
    chat = (await a.get(f"/api/chats/{g['id']}")).json()
    assert chat["topics"][0]["id"] == office and chat["topics"][0]["pinned"] and chat["can_manage"] is False
    assert (await owner.get(f"/api/chats/{g['id']}")).json()["can_manage"] is True
    assert (await a.patch(f"/api/admin/topics/{office}", json={"pinned": False})).status_code == 403
    await owner.patch(f"/api/admin/topics/{office}", json={"pinned": False})
    assert (await a.get(f"/api/chats/{g['id']}")).json()["topics"][0]["id"] != office


async def test_delete_topic_with_files(owner, make_client):
    (a, _), _, _ = await people(owner, make_client)
    g = await main_group(a)
    office = await topic_id(a, g["id"], "Офис")
    r = await a.post(f"/api/chats/{g['id']}/media", data={"topic_id": str(office)}, files={"files": ("p.png", png_bytes(60, 60), "image/png")})
    att = r.json()["attachments"][0]["id"]
    async with db.Session() as s:
        a_row = await s.get(Attachment, att)
        path = storage.path(a_row.level, a_row.key)
    assert path.exists()
    assert (await a.delete(f"/api/admin/topics/{office}")).status_code == 403
    assert (await owner.delete(f"/api/admin/topics/{office}")).status_code == 200
    assert not path.exists()
    assert office not in [t["id"] for t in (await a.get(f"/api/chats/{g['id']}")).json()["topics"]]
    async with db.Session() as s:
        assert await s.get(Attachment, att) is None

    r = await owner.post("/api/admin/groups", json={"title": "Маленькая", "level": 1})
    topics = (await owner.get(f"/api/chats/{r.json()['id']}")).json()["topics"]
    assert [(t["title"], t["system"]) for t in topics] == [("Кот ИИ", "assistant"), ("Оповещения", "alerts"), ("Общий", None)]
    for t in topics[:2]:   # системные топики не удаляются
        assert (await owner.delete(f"/api/admin/topics/{t['id']}")).status_code == 403
    assert (await owner.delete(f"/api/admin/topics/{topics[2]['id']}")).status_code == 200


def test_missing_columns_are_added(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE chats (id INTEGER PRIMARY KEY, kind VARCHAR(16), key VARCHAR(64), title VARCHAR(120), "
                "level INTEGER, position INTEGER, created_at DATETIME, last_message_at DATETIME)")
    con.execute("INSERT INTO chats (id, kind, title, level, position) VALUES (1, 'group', 'Старая', 1, 0)")
    con.commit()
    con.close()
    from app import models  # noqa: F401
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        db._add_missing_columns(conn)
    cols = {c["name"] for c in inspect(engine).get_columns("chats")}
    assert "icon" in cols
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT title, icon FROM chats").fetchone() == ("Старая", None)


async def test_department_topic_in_level2_group(owner, make_client):
    from .conftest import register
    from .test_auth import group_qr
    g2 = next(c for c in (await owner.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 2)
    r = await owner.post(f"/api/admin/groups/{g2['id']}/topics", json={"title": "Приём на работу", "department": True})
    assert r.status_code == 200 and r.json()["dept"] is not None
    tag = next(t for t in (await owner.get("/api/company")).json()["tags"] if t["name"] == "Приём на работу")
    assert tag["special"] and tag["level"] == 2

    # по общему QR такой тег не выбрать, по QR второго уровня — можно
    t1, t2 = await group_qr(owner), await group_qr(owner, level=2)
    assert "Приём на работу" not in (await make_client().get(f"/api/join/{t1}")).json()["departments"]
    assert "Приём на работу" in (await make_client().get(f"/api/join/{t2}")).json()["departments"]
    hr = make_client("hr")
    me = await register(hr, t2, "Ольга", "Кадрова", "Приём на работу")
    assert me["department"] == "Приём на работу"
    emp = make_client("emp")
    await register(emp, t1, "Иван", "Петров", "Склад")
    assert (await emp.patch("/api/me", json={"department": "Приём на работу"})).status_code == 403


async def test_system_alerts_topic(owner, make_client):
    (a, _), _, _ = await people(owner, make_client)
    g = await main_group(a)
    topics = (await a.get(f"/api/chats/{g['id']}")).json()["topics"]
    alerts = [t for t in topics if t["system"] == "alerts"]
    kot = [t for t in topics if t["system"] == "assistant"]
    assert len(alerts) == 1 and len(kot) == 1 and alerts[0]["loud"] and kot[0]["assistant"]
    assert alerts[0]["can_write"] is False   # сотрудник читает, пишут администраторы
    r = await owner.post(f"/api/chats/{g['id']}/messages", json={"topic_id": alerts[0]["id"], "text": "Собрание в 10"})
    assert r.status_code == 200
    t = next(t for t in (await a.get(f"/api/chats/{g['id']}")).json()["topics"] if t["id"] == alerts[0]["id"])
    assert t["unread"] == 1


async def test_other_loud_topics_stay_regular(owner, make_client):
    g = next(c for c in (await owner.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 1)
    r = await owner.post(f"/api/admin/groups/{g['id']}/topics", json={"title": "Всем", "loud": True})
    assert r.json()["loud"] and r.json()["system"] is None
    from app import chats, db
    from app.models import Chat
    async with db.Session() as s:
        await chats.ensure_system_topics(s, await s.get(Chat, g["id"]))
        await s.commit()
    topics = (await owner.get(f"/api/chats/{g['id']}")).json()["topics"]
    assert [t["title"] for t in topics if t["system"] == "alerts"] == ["Оповещения"]
    assert next(t for t in topics if t["title"] == "Всем")["system"] is None
    assert (await owner.delete(f"/api/admin/topics/{r.json()['id']}")).status_code == 200


async def test_owner_deletes_group(owner, make_client):
    (a, _), _, _ = await people(owner, make_client)
    created = (await owner.post("/api/admin/groups", json={"title": "Временная", "level": 1})).json()
    gid = created["id"]
    chat = (await owner.get(f"/api/chats/{gid}")).json()
    await owner.post(f"/api/chats/{gid}/messages", json={"topic_id": chat["topics"][0]["id"], "text": "привет"})
    # удалить может только владелец
    assert (await a.delete(f"/api/admin/groups/{gid}")).status_code == 403
    assert (await owner.delete(f"/api/admin/groups/{gid}")).status_code == 200
    assert (await owner.get(f"/api/chats/{gid}")).status_code in (403, 404)
    assert gid not in [c["id"] for c in (await a.get("/api/chats")).json()]
    # группу из настроек компании удалить нельзя — она вернётся при запуске
    g = await main_group(a)
    assert (await owner.delete(f"/api/admin/groups/{g['id']}")).status_code == 403


async def test_phone_visible_to_level2_and_admins(owner, make_client):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    assert (await a.patch("/api/me", json={"phone": "+7 900 111-22-33"})).json()["phone"] == "+7 900 111-22-33"
    assert (await a.patch("/api/me", json={"phone": "звоните"})).status_code == 422
    seen_by_owner = {u["id"]: u for u in (await owner.get("/api/users")).json()}
    assert seen_by_owner[ma["id"]]["phone"] == "+7 900 111-22-33"
    plain = {u["id"]: u for u in (await b.get("/api/users")).json()}
    if mb["level"] < 2 and mb["role"] == "member":
        assert "phone" not in plain[ma["id"]]
    assert (await a.patch("/api/me", json={"phone": ""})).json()["phone"] is None
