import pytest

from app.hub import hub

from .conftest import register
from .test_auth import group_qr


@pytest.fixture
def events(monkeypatch):
    """Перехват рассылки по WebSocket: (получатели, событие)."""
    sent = []

    async def capture(user_ids, event):
        sent.append((set(user_ids), event))
    monkeypatch.setattr(hub, "to_users", capture)
    return sent


async def topic_id(client, chat_id, title):
    chat = (await client.get(f"/api/chats/{chat_id}")).json()
    return next(t["id"] for t in chat["topics"] if t["title"] == title)


async def main_group(client):
    return next(c for c in (await client.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 1)


async def people(owner, make_client):
    """Владелец (уровень 2), два сотрудника склада/продаж и получатель документов."""
    t1 = await group_qr(owner)
    a, b, d = make_client("a"), make_client("b"), make_client("docs")
    ma = await register(a, t1, "Иван", "Петров", "Склад")
    mb = await register(b, t1, "Анна", "Сидорова", "Продажи")
    md = await register(d, t1, "Мария", "Счётова", "Офис")
    await owner.patch(f"/api/admin/users/{md['id']}", json={"department": "Документы", "level": 2})
    return (a, ma), (b, mb), (d, md)


async def test_chat_list_order_and_levels(owner, make_client):
    (a, _), _, _ = await people(owner, make_client)
    kinds = [(c["kind"], c["level"]) for c in (await a.get("/api/chats")).json()]
    assert kinds == [("assistant", 1), ("group", 1)]
    kinds = [(c["kind"], c["level"]) for c in (await owner.get("/api/chats")).json()]
    assert kinds[:3] == [("assistant", 2), ("group", 1), ("group", 2)]   # один чат с помощником своего уровня
    level2 = next(c for c in (await owner.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 2)
    assert (await a.get(f"/api/chats/{level2['id']}")).status_code == 404
    assert (await a.get(f"/api/chats/{level2['id']}/messages")).status_code == 404


async def test_topic_messages_and_unread(owner, make_client, events):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    chat = await main_group(a)
    sklad = await topic_id(a, chat["id"], "Склад")
    r = await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": sklad, "text": "Привет, склад"})
    assert r.status_code == 200
    msg = r.json()
    recipients, ev = events[-1]
    assert ev["type"] == "message" and {ma["id"], mb["id"]} <= recipients

    assert (await main_group(b))["unread"] == 1
    data = (await b.get(f"/api/chats/{chat['id']}/messages", params={"topic_id": sklad})).json()
    assert [m["text"] for m in data["messages"]] == ["Привет, склад"]
    await b.post(f"/api/chats/{chat['id']}/read", json={"topic_id": sklad, "message_id": msg["id"]})
    assert (await main_group(b))["unread"] == 0
    peer = (await a.get(f"/api/chats/{chat['id']}/messages", params={"topic_id": sklad})).json()["peer_read_id"]
    assert peer == msg["id"]

    # ответ, правка, удаление
    r = await b.post(f"/api/chats/{chat['id']}/messages",
                     json={"topic_id": sklad, "text": "Привет!", "reply_to_id": msg["id"]})
    assert r.json()["reply_to"]["text"] == "Привет, склад"
    assert (await b.patch(f"/api/messages/{msg['id']}", json={"text": "чужое"})).status_code == 403
    r = await a.patch(f"/api/messages/{msg['id']}", json={"text": "Привет, склад!"})
    assert r.json()["edited_at"] and r.json()["text"] == "Привет, склад!"
    assert (await b.delete(f"/api/messages/{msg['id']}")).status_code == 403
    assert (await a.delete(f"/api/messages/{msg['id']}")).status_code == 200
    data = (await b.get(f"/api/chats/{chat['id']}/messages", params={"topic_id": sklad})).json()
    assert msg["id"] not in [m["id"] for m in data["messages"]] and data["messages"]   # удалённое исчезает без «Сообщение удалено»

    # без топика в группу не пишут
    assert (await a.post(f"/api/chats/{chat['id']}/messages", json={"text": "куда?"})).status_code == 404


async def test_announcements_write_policy(owner, make_client):
    (a, ma), _, _ = await people(owner, make_client)
    chat = await main_group(a)
    alerts = await topic_id(a, chat["id"], "Оповещения")
    t = next(t for t in (await a.get(f"/api/chats/{chat['id']}")).json()["topics"] if t["id"] == alerts)
    assert t["can_write"] is False
    r = await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": alerts, "text": "Всем!"})
    assert r.status_code == 403
    assert (await owner.post(f"/api/chats/{chat['id']}/messages",
                             json={"topic_id": alerts, "text": "Собрание в 10"})).status_code == 200
    await owner.patch(f"/api/admin/users/{ma['id']}", json={"department": "Руководитель", "level": 2})
    assert (await a.post(f"/api/chats/{chat['id']}/messages",
                         json={"topic_id": alerts, "text": "Теперь могу"})).status_code == 200


async def test_documents_inbox_privacy(owner, make_client, events):
    (a, ma), (b, mb), (d, md) = await people(owner, make_client)
    chat = await main_group(a)
    docs = await topic_id(a, chat["id"], "Документы")

    r = await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": docs, "text": "Мой больничный"})
    msg = r.json()
    recipients, _ = events[-1]
    assert ma["id"] in recipients and md["id"] in recipients and mb["id"] not in recipients

    texts = lambda c: c.get(f"/api/chats/{chat['id']}/messages", params={"topic_id": docs})  # noqa: E731
    assert [m["text"] for m in (await texts(b)).json()["messages"]] == []
    assert [m["text"] for m in (await texts(d)).json()["messages"]] == ["Мой больничный"]
    assert (await main_group(b))["unread"] == 0
    assert (await main_group(d))["unread"] == 1
    last = lambda c: c.get(f"/api/chats/{chat['id']}")  # noqa: E731 — подпись топика: последнее сообщение
    docs_topic = lambda r: next(t for t in r.json()["topics"] if t["id"] == docs)  # noqa: E731
    assert docs_topic(await last(b))["last_message"] is None
    assert docs_topic(await last(d))["last_message"]["text"] == "Мой больничный"
    assert docs_topic(await last(d))["last_message"]["sender"] == "Иван"

    # получатель отвечает — видит автор, не видят другие
    await d.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": docs, "text": "Получила", "reply_to_id": msg["id"]})
    recipients, _ = events[-1]
    assert mb["id"] not in recipients and ma["id"] in recipients
    assert [m["text"] for m in (await texts(a)).json()["messages"]] == ["Мой больничный", "Получила"]
    assert (await texts(b)).json()["messages"] == []
    # на чужое сообщение в приёме ответить нельзя
    r = await b.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": docs, "text": "?", "reply_to_id": msg["id"]})
    assert r.status_code == 404


async def test_direct_messages(owner, make_client):
    (a, ma), (b, mb), (d, md) = await people(owner, make_client)
    directory = (await a.get("/api/users")).json()
    assert {u["name"] for u in directory} >= {"Анна Сидорова", "Мария Счётова"}
    assert all(not u["assistant"] for u in directory)

    chat_id = (await a.post(f"/api/dm/{mb['id']}")).json()["chat_id"]
    assert (await b.post(f"/api/dm/{ma['id']}")).json()["chat_id"] == chat_id   # тот же чат
    await a.post(f"/api/chats/{chat_id}/messages", json={"text": "Привет, Анна"})
    dm = next(c for c in (await b.get("/api/chats")).json() if c["kind"] == "dm")
    assert dm["title"] == "Иван Петров" and dm["unread"] == 1 and dm["last_message"]["text"] == "Привет, Анна"
    assert (await d.get(f"/api/chats/{chat_id}/messages")).status_code == 404
    assert (await d.post(f"/api/chats/{chat_id}/messages", json={"text": "я тут"})).status_code == 404


async def test_login_code_arrives_in_service_chat(owner, make_client):
    (a, ma), _, _ = await people(owner, make_client)
    await make_client().post("/api/auth/link/start", json={"first_name": "Иван", "last_name": "Петров"})
    service = next(c for c in (await a.get("/api/chats")).json() if c["kind"] == "service")
    assert "Код для входа" in service["last_message"]["text"] and service["unread"] == 1
    assert (await a.post(f"/api/chats/{service['id']}/messages", json={"text": "ответ"})).status_code == 403


async def test_level_down_leaves_level2_group(owner, make_client):
    boss = make_client()
    me = await register(boss, await group_qr(owner, level=2), "Анна", "Смирнова", "Офис")
    assert sum(c["kind"] == "group" for c in (await boss.get("/api/chats")).json()) == 2
    await owner.patch(f"/api/admin/users/{me['id']}", json={"level": 1})
    chats = (await boss.get("/api/chats")).json()
    assert [c["level"] for c in chats if c["kind"] == "group"] == [1]
    assistant = [c for c in chats if c["kind"] == "assistant"]
    assert len(assistant) == 1 and assistant[0]["peer"]["assistant_level"] == 1
    msgs = (await boss.get(f"/api/chats/{assistant[0]['id']}/messages")).json()["messages"]
    assert msgs[-1]["kind"] == "service" and "уровень доступа 1" in msgs[-1]["text"]
