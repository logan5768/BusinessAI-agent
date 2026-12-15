import pytest

from app import push

from .test_chats import main_group, people, topic_id


@pytest.fixture
def pushes(monkeypatch):
    sent = []
    monkeypatch.setattr(push, "send_webpush", lambda sub, data, signer: sent.append((sub["endpoint"], data)))
    return sent


async def subscribe(client, name):
    r = await client.post("/api/push/subscribe", json={"endpoint": f"https://push.example/{name}",
                                                       "keys": {"p256dh": "x", "auth": "y"}})
    assert r.status_code == 200


def who(sent):
    return sorted(e.rsplit("/", 1)[1] for e, _ in sent)


async def test_vapid_key(make_client):
    key = (await make_client().get("/api/push/key")).json()["key"]
    assert len(key) > 80 and "=" not in key


async def test_department_topic_and_announcements(owner, make_client, pushes):
    (a, ma), (b, mb), (d, md) = await people(owner, make_client)   # склад, продажи, офис+Документы
    for c, n in ((a, "a"), (b, "b"), (d, "d"), (owner, "owner")):
        await subscribe(c, n)
    chat = await main_group(a)
    sklad = await topic_id(a, chat["id"], "Склад")
    sales = await topic_id(a, chat["id"], "Продажи")
    alerts = await topic_id(a, chat["id"], "Оповещения")

    await b.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": sklad, "text": "Где поддоны?"})
    assert who(pushes) == ["a"]                     # только склад
    pushes.clear()
    await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": sales, "text": "Новый клиент"})
    assert who(pushes) == ["b"]
    pushes.clear()
    await owner.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": alerts, "text": "Собрание в 10"})
    assert who(pushes) == ["a", "b", "d"]          # оповещения — всем, кроме автора
    assert pushes[0][1]["title"].endswith("› Оповещения") and "Собрание в 10" in pushes[0][1]["body"]

    topics = (await a.get(f"/api/chats/{chat['id']}")).json()["topics"]
    flags = {t["title"]: t["push"] for t in topics}
    assert flags["Склад"] and flags["Оповещения"] and not flags["Продажи"]


async def test_reply_mention_dm_and_overrides(owner, make_client, pushes):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    await subscribe(a, "a")
    await subscribe(b, "b")
    chat = await main_group(a)
    office = await topic_id(a, chat["id"], "Офис")
    m = (await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": office, "text": "Кто взял ключ?"})).json()
    assert pushes == []                            # «Офис» не их отдел
    await b.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": office, "text": "Я", "reply_to_id": m["id"]})
    assert who(pushes) == ["a"]                    # ответ на сообщение
    pushes.clear()
    await b.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": office, "text": "@Иван Петров зайдите"})
    assert who(pushes) == ["a"]                    # упоминание
    pushes.clear()

    dm = (await a.post(f"/api/dm/{mb['id']}")).json()["chat_id"]
    await a.post(f"/api/chats/{dm}/messages", json={"text": "Привет"})
    assert who(pushes) == ["b"] and pushes[0][1]["title"] == "Иван Петров"
    pushes.clear()
    assert (await b.put(f"/api/chats/{dm}/notify", json={"push": False})).json()["push"] is False
    await a.post(f"/api/chats/{dm}/messages", json={"text": "Ещё"})
    assert pushes == []

    sales = await topic_id(a, chat["id"], "Продажи")
    assert (await a.put(f"/api/chats/{chat['id']}/notify", json={"topic_id": sales, "push": True})).json()["push"]
    await b.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": sales, "text": "Отгрузка"})
    assert who(pushes) == ["a"]                    # включил «Продажи» вручную; автору не шлём


async def test_inbox_push_only_to_receiver(owner, make_client, pushes):
    (a, _), (b, _), (d, _) = await people(owner, make_client)
    for c, n in ((a, "a"), (b, "b"), (d, "d")):
        await subscribe(c, n)
    chat = await main_group(a)
    docs = await topic_id(a, chat["id"], "Документы")
    m = (await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": docs, "text": "Больничный"})).json()
    assert who(pushes) == ["d"]
    pushes.clear()
    await d.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": docs, "text": "Приняла", "reply_to_id": m["id"]})
    assert who(pushes) == ["a"]


async def test_dead_subscription_is_removed(owner, make_client, monkeypatch):
    from pywebpush import WebPushException

    class Gone:
        status_code = 410

    def fail(sub, data, signer):
        raise WebPushException("gone", response=Gone())
    monkeypatch.setattr(push, "send_webpush", fail)
    (a, ma), (b, mb), _ = await people(owner, make_client)
    await subscribe(b, "b")
    dm = (await a.post(f"/api/dm/{mb['id']}")).json()["chat_id"]
    assert (await a.post(f"/api/chats/{dm}/messages", json={"text": "Привет"})).status_code == 200
    from sqlalchemy import select

    from app import db
    from app.models import Device
    async with db.Session() as s:
        assert all(d.push_subscription is None for d in (await s.scalars(select(Device))).all())
