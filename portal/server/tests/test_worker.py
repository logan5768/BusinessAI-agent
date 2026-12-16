"""Два ИИ помощника: задачи по уровням и изоляция данных."""
import asyncio
import io
import time

import httpx
import pytest
from PIL import Image

from app.main import app

from .conftest import register
from .test_auth import group_qr
from .test_chats import main_group, people, topic_id


@pytest.fixture
def kot():
    clients = []

    def make(level: int, token: str | None = None) -> httpx.AsyncClient:
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                              headers={"Authorization": f"Bearer {token or f'kot{level}-secret'}"})
        clients.append(c)
        return c
    return make


async def tasks(client, timeout=0):
    r = await client.get("/api/worker/tasks", params={"timeout": timeout})
    assert r.status_code == 200, r.text
    return r.json()


def png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (10, 20, 30)).save(buf, "PNG")
    return buf.getvalue()


async def chat_of(client, kind, level):
    return next(c for c in (await client.get("/api/chats")).json()
                if c["kind"] == kind and (c["level"] == level if kind == "group" else
                                          c["peer"]["assistant_level"] == level))


async def test_bad_token(kot):
    assert (await kot(1, "wrong").get("/api/worker/info")).status_code == 401
    assert (await httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
            .get("/api/worker/info")).status_code == 401
    info = (await kot(2).get("/api/worker/info")).json()
    assert info["level"] == 2 and info["name"]


async def test_tasks_go_to_the_right_level(owner, make_client, kot):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    k1, k2 = kot(1), kot(2)
    await tasks(k1)
    await tasks(k2)

    a1 = await chat_of(a, "assistant", 1)
    await a.post(f"/api/chats/{a1['id']}/messages", json={"text": "Помоги с письмом"})
    got = await tasks(k1)
    assert [t["kind"] for t in got] == ["task"]
    t = got[0]
    assert t["requester"]["name"] == "Иван Петров" and t["requester"]["level"] == 1
    assert t["message"]["text"] == "Помоги с письмом" and t["chat"]["kind"] == "assistant"
    assert await tasks(k2) == []

    o2 = await chat_of(owner, "assistant", 2)
    await owner.post(f"/api/chats/{o2['id']}/messages", json={"text": "Сводка за квартал"})
    assert [t["requester"]["role"] for t in await tasks(k2)] == ["owner"]
    assert await tasks(k1) == []

    # топик-помощник в группе — помощник уровня группы; обычный топик и личка — никому
    group = await main_group(a)
    kot_topic = await topic_id(a, group["id"], "Кот ИИ")
    await a.post(f"/api/chats/{group['id']}/messages", json={"topic_id": kot_topic, "text": "Вопрос в топике"})
    await a.post(f"/api/chats/{group['id']}/messages", json={"topic_id": await topic_id(a, group["id"], "Склад"), "text": "Просто так"})
    dm = (await a.post(f"/api/dm/{mb['id']}")).json()["chat_id"]
    await a.post(f"/api/chats/{dm}/messages", json={"text": "Личное"})
    got = await tasks(k1)
    assert [t["message"]["text"] for t in got] == ["Вопрос в топике"]
    assert await tasks(k2) == []


async def test_long_polling_wakes_up(owner, make_client, kot):
    (a, _), _, _ = await people(owner, make_client)
    k1 = kot(1)
    await tasks(k1)
    a1 = await chat_of(a, "assistant", 1)

    async def later():
        await asyncio.sleep(0.3)
        await a.post(f"/api/chats/{a1['id']}/messages", json={"text": "Привет"})
    started = time.monotonic()
    got, _ = await asyncio.gather(tasks(k1, timeout=10), later())
    assert [t["message"]["text"] for t in got] == ["Привет"] and time.monotonic() - started < 5
    # взятая задача повторно сразу не выдаётся, закрытая — никогда
    assert await tasks(k1) == []
    assert (await k1.post(f"/api/worker/tasks/{got[0]['id']}/done")).status_code == 200


async def test_reading_is_isolated_by_level(owner, make_client, kot):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    k1, k2 = kot(1), kot(2)
    group = await main_group(a)
    level2 = await chat_of(owner, "group", 2)
    docs = await topic_id(a, group["id"], "Документы")
    await a.post(f"/api/chats/{group['id']}/messages", json={"topic_id": docs, "text": "Справка о зарплате"})
    g2 = await topic_id(owner, level2["id"], "Общий")
    await owner.post(f"/api/chats/{level2['id']}/messages", json={"topic_id": g2, "text": "Бюджет на год"})
    dm = (await a.post(f"/api/dm/{mb['id']}")).json()["chat_id"]
    await a.post(f"/api/chats/{dm}/messages", json={"text": "Личный секрет"})

    t1 = (await k1.get("/api/worker/topics")).json()
    assert [g["level"] for g in t1] == [1]
    assert "Документы" not in [t["title"] for t in t1[0]["topics"]]
    t2 = (await k2.get("/api/worker/topics")).json()
    assert [g["level"] for g in t2] == [1, 2] and "Документы" in [t["title"] for t in t2[0]["topics"]]

    assert (await k1.get("/api/worker/messages", params={"chat_id": level2["id"]})).status_code == 404
    assert (await k1.get("/api/worker/messages", params={"chat_id": group["id"], "topic_id": docs})).status_code == 404
    whole = (await k1.get("/api/worker/messages", params={"chat_id": group["id"]})).json()
    assert "Справка о зарплате" not in [m["text"] for m in whole]
    for k in (k1, k2):
        assert (await k.get("/api/worker/messages", params={"chat_id": dm})).status_code == 404
    assert [m["text"] for m in (await k2.get("/api/worker/messages", params={"chat_id": group["id"], "topic_id": docs})).json()] == ["Справка о зарплате"]

    assert (await k1.get("/api/worker/search", params={"q": "Бюджет"})).json() == []
    assert (await k1.get("/api/worker/search", params={"q": "зарплате"})).json() == []
    assert (await k1.get("/api/worker/search", params={"q": "секрет"})).json() == []
    assert len((await k2.get("/api/worker/search", params={"q": "Бюджет"})).json()) == 1
    assert (await k2.get("/api/worker/search", params={"q": "секрет"})).json() == []
    assert "level" not in (await k1.get("/api/worker/employees")).json()[0]


async def test_files_go_to_the_right_house(owner, make_client, kot):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    k1, k2 = kot(1), kot(2)
    await tasks(k1)
    await tasks(k2)
    group = await main_group(a)
    send = lambda c, chat, topic: c.post(f"/api/chats/{chat}/media", data={"topic_id": str(topic) if topic else ""},  # noqa: E731
                                         files={"files": ("f.png", png(), "image/png")})
    r_docs = await send(a, group["id"], await topic_id(a, group["id"], "Документы"))
    r_sklad = await send(a, group["id"], await topic_id(a, group["id"], "Склад"))
    dm = (await a.post(f"/api/dm/{mb['id']}")).json()["chat_id"]
    r_dm = await send(a, dm, None)

    f1 = [t["attachment"]["id"] for t in await tasks(k1) if t["kind"] == "file"]
    f2 = [t["attachment"]["id"] for t in await tasks(k2) if t["kind"] == "file"]
    docs_att = r_docs.json()["attachments"][0]["id"]
    sklad_att = r_sklad.json()["attachments"][0]["id"]
    dm_att = r_dm.json()["attachments"][0]["id"]
    assert f1 == [sklad_att] and f2 == [docs_att]
    assert (await k1.get(f"/api/worker/files/{docs_att}")).status_code == 404
    assert (await k2.get(f"/api/worker/files/{docs_att}")).content == png()
    assert (await k1.get(f"/api/worker/files/{sklad_att}")).status_code == 200
    for k in (k1, k2):
        assert (await k.get(f"/api/worker/files/{dm_att}")).status_code == 404


async def test_answers_buttons_and_deletes(owner, make_client, kot):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    k1, k2 = kot(1), kot(2)
    await tasks(k1)
    a1 = await chat_of(a, "assistant", 1)
    task_msg = (await a.post(f"/api/chats/{a1['id']}/messages", json={"text": "Задача"})).json()
    await tasks(k1)

    buttons = [[{"text": "👍 Полезно", "data": "ok:1"}, {"text": "👎", "data": "bad:1"}]]
    r = await k1.post("/api/worker/messages", json={"chat_id": a1["id"], "text": "Ответ", "reply_to_id": task_msg["id"], "buttons": buttons})
    answer_id = r.json()["id"]
    msgs = (await a.get(f"/api/chats/{a1['id']}/messages")).json()["messages"]
    assert msgs[-1]["sender"]["assistant"] and msgs[-1]["buttons"][0][0]["data"] == "ok:1"
    assert await tasks(k1) == []   # своё сообщение помощника задачей не становится

    assert (await a.post(f"/api/messages/{answer_id}/button", json={"data": "взлом"})).status_code == 422
    assert (await a.post(f"/api/messages/{answer_id}/button", json={"data": "ok:1"})).status_code == 200
    got = await tasks(k1)
    assert got[0]["kind"] == "button" and got[0]["data"] == "ok:1" and got[0]["requester"]["id"] == ma["id"]
    assert (await b.post(f"/api/messages/{answer_id}/button", json={"data": "ok:1"})).status_code == 404  # чужой чат

    assert (await k2.patch(f"/api/worker/messages/{answer_id}", json={"clear_buttons": True})).status_code == 403
    assert (await k1.patch(f"/api/worker/messages/{answer_id}", json={"clear_buttons": True, "text": "Ответ!"})).status_code == 200
    m = (await a.get(f"/api/chats/{a1['id']}/messages")).json()["messages"][-1]
    assert m["buttons"] is None and m["text"] == "Ответ!"

    # чужие чаты помощнику закрыты; удалять можно свои ответы и адресованные ему задачи
    a2_owner = await chat_of(owner, "assistant", 2)
    assert (await k1.post("/api/worker/messages", json={"chat_id": a2_owner["id"], "text": "x"})).status_code == 404
    level2 = await chat_of(owner, "group", 2)
    assert (await k1.post("/api/worker/messages", json={"chat_id": level2["id"], "topic_id": await topic_id(owner, level2["id"], "Общий"), "text": "x"})).status_code == 404
    group = await main_group(a)
    sklad_msg = (await a.post(f"/api/chats/{group['id']}/messages", json={"topic_id": await topic_id(a, group["id"], "Склад"), "text": "моё"})).json()
    assert (await k1.delete(f"/api/worker/messages/{sklad_msg['id']}")).status_code == 403
    assert (await k1.delete(f"/api/worker/messages/{task_msg['id']}")).status_code == 200
    assert (await k1.delete(f"/api/worker/messages/{answer_id}")).status_code == 200


async def test_structure_only_level2_for_admins(owner, make_client, kot):
    (a, ma), _, _ = await people(owner, make_client)
    me_owner = (await owner.get("/api/me")).json()
    k1, k2 = kot(1), kot(2)
    assert (await k1.post("/api/worker/groups", json={"requester_id": me_owner["id"], "title": "Новая"})).status_code == 403
    assert (await k2.post("/api/worker/groups", json={"requester_id": ma["id"], "title": "Новая"})).status_code == 403
    r = await k2.post("/api/worker/groups", json={"requester_id": me_owner["id"], "title": "Проект Альфа", "level": 1})
    assert r.status_code == 200
    gid = r.json()["id"]
    assert any(c["id"] == gid for c in (await a.get("/api/chats")).json())   # сотрудники добавлены
    r = await k2.post("/api/worker/topics", json={"requester_id": me_owner["id"], "chat_id": gid, "title": "Сроки",
                                                   "write_tags": ["Руководитель"]})
    assert r.status_code == 200 and r.json()["write_tags"] == ["Руководитель"]
    assert (await k2.post("/api/worker/topics", json={"requester_id": me_owner["id"], "chat_id": gid, "title": "x",
                                                       "write_tags": ["Нет такого"]})).status_code == 422


async def test_admin_groups_and_topics(owner, make_client):
    (a, ma), _, _ = await people(owner, make_client)
    r = await owner.post("/api/admin/groups", json={"title": "Склад 2", "level": 1})
    gid = r.json()["id"]
    r = await owner.post(f"/api/admin/groups/{gid}/topics", json={"title": "Приёмка", "loud": True})
    tid = r.json()["id"]
    r = await owner.patch(f"/api/admin/topics/{tid}", json={"title": "Приёмка товара", "assistant": True})
    assert r.json()["title"] == "Приёмка товара" and r.json()["assistant"] and r.json()["loud"]
    groups = (await owner.get("/api/admin/groups")).json()
    assert any(g["id"] == gid and len(g["topics"]) == 4 for g in groups)   # Кот ИИ, Оповещения, Общий + новый
    await owner.patch(f"/api/admin/users/{ma['id']}", json={"role": "admin"})
    assert (await a.post("/api/admin/groups", json={"title": "Нельзя"})).status_code == 403


async def test_one_assistant_chat_switches_with_level(owner, make_client, kot):
    (a, ma), _, _ = await people(owner, make_client)
    k1, k2 = kot(1), kot(2)
    await tasks(k1)
    await tasks(k2)
    chat = await chat_of(a, "assistant", 1)
    assert sum(c["kind"] == "assistant" for c in (await a.get("/api/chats")).json()) == 1

    await owner.patch(f"/api/admin/users/{ma['id']}", json={"level": 2})
    same = next(c for c in (await a.get("/api/chats")).json() if c["kind"] == "assistant")
    assert same["id"] == chat["id"] and same["peer"]["assistant_level"] == 2
    r = await a.post(f"/api/chats/{chat['id']}/media", data={"text": "секретный отчёт"},
                     files={"files": ("отчёт.png", png(), "image/png")})
    secret_att = r.json()["attachments"][0]["id"]
    assert [t["message"]["text"] for t in await tasks(k2)] == ["секретный отчёт"]
    assert await tasks(k1) == []

    # уровень сняли: тот же чат, отвечает первый уровень, а файл второго уровня ему недоступен
    await owner.patch(f"/api/admin/users/{ma['id']}", json={"level": 1})
    await a.post(f"/api/chats/{chat['id']}/messages", json={"text": "обычный вопрос"})
    assert [t["message"]["text"] for t in await tasks(k1)] == ["обычный вопрос"]
    assert (await k1.get(f"/api/worker/files/{secret_att}")).status_code == 404
    assert (await k2.get(f"/api/worker/files/{secret_att}")).status_code == 404   # чат уже не его


async def test_hint_under_question(owner, make_client, kot):
    (a, ma), (b, mb), _ = await people(owner, make_client)
    k1, k2 = kot(1), kot(2)
    await tasks(k1)
    await tasks(k2)
    chat = await main_group(a)
    sklad = await topic_id(a, chat["id"], "Склад")
    docs = await topic_id(a, chat["id"], "Документы")
    await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": sklad, "text": "Всем привет"})
    q = (await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": sklad, "text": "Сколько ПЭТ осталось?"})).json()
    await a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": docs, "text": "Где мой больничный?"})
    got = await tasks(k1)
    assert [(t["kind"], t["message"]["id"]) for t in got] == [("hint", q["id"])]   # не приветствие, не приём документов
    assert await tasks(k2) == []

    assert (await k2.post("/api/worker/hints", json={"message_id": q["id"], "text": "x"})).status_code == 404
    r = await k1.post("/api/worker/hints", json={"message_id": q["id"], "text": "6 листов ПЭТ 1,5 мм"})
    assert r.status_code == 200
    msgs = (await b.get(f"/api/chats/{chat['id']}/messages", params={"topic_id": sklad})).json()["messages"]
    m = next(m for m in msgs if m["id"] == q["id"])
    assert m["extra"]["hint"]["text"] == "6 листов ПЭТ 1,5 мм" and m["kind"] == "text"
    assert len(msgs) == 2   # подсказка — не отдельное сообщение
    assert (await main_group(b))["unread"] == 2


async def test_hint_when_assistant_named(owner, make_client, kot):
    (a, ma), _, _ = await people(owner, make_client)
    k1 = kot(1)
    await tasks(k1)
    chat = await main_group(a)
    sklad = await topic_id(a, chat["id"], "Склад")
    post = lambda text: a.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": sklad, "text": text})  # noqa: E731
    named = (await post("Кот, напомни про отчёты")).json()
    await post("Который час, коллеги")
    await post("Котировки выросли")
    got = await tasks(k1)
    # смотрит помощник каждое содержательное сообщение, но «позвали» — только где его имя
    assert [(t["kind"], t["called"]) for t in got] == [("hint", True), ("hint", False), ("hint", False)]
    assert got[0]["message"]["id"] == named["id"]


async def test_dm_and_reminders_on_behalf(owner, make_client, kot):
    from datetime import datetime, timedelta, timezone

    from app import db, reminders
    from app.models import Reminder
    (a, ma), (b, mb), _ = await people(owner, make_client)
    k1 = kot(1)
    r = await k1.post("/api/worker/dm", json={"requester_id": ma["id"], "to_user_id": mb["id"], "text": "Привет, Анна!"})
    assert r.status_code == 200
    dm = next(c for c in (await b.get("/api/chats")).json() if c["kind"] == "dm")
    assert dm["last_message"]["text"] == "Привет, Анна!" and dm["title"] == "Иван Петров" and dm["unread"] == 1
    msgs = (await b.get(f"/api/chats/{dm['id']}/messages")).json()["messages"]
    assert msgs[-1]["extra"]["via"]["name"] == "Кот ИИ"   # видно, что текст подготовил помощник
    assert (await k1.delete(f"/api/worker/dm/{r.json()['id']}", params={"requester_id": mb["id"]})).status_code == 404
    assert (await k1.delete(f"/api/worker/dm/{r.json()['id']}", params={"requester_id": ma["id"]})).status_code == 200
    assert r.json()["id"] not in [m["id"] for m in (await b.get(f"/api/chats/{dm['id']}/messages")).json()["messages"]]
    assert (await k1.get(f"/api/worker/messages", params={"chat_id": dm["id"]})).status_code == 404   # читать личку нельзя

    soon = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    r = await k1.post("/api/worker/reminders", json={"requester_id": ma["id"], "text": "Позвонить поставщику", "due_at": soon})
    assert r.status_code == 200
    rid = r.json()["id"]
    assert [x["text"] for x in (await k1.get("/api/worker/reminders", params={"user_id": ma["id"]})).json()] == ["Позвонить поставщику"]
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    assert (await k1.post("/api/worker/reminders", json={"requester_id": ma["id"], "text": "x", "due_at": past})).status_code == 422
    assert (await k1.delete(f"/api/worker/reminders/{rid}", params={"user_id": mb["id"]})).status_code == 404

    async with db.Session() as s:   # срок наступил
        (await s.get(Reminder, rid)).due_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await s.commit()
        assert await reminders.fire_due(s) == 1
        assert await reminders.fire_due(s) == 0
    assistant = next(c for c in (await a.get("/api/chats")).json() if c["kind"] == "assistant")
    assert assistant["last_message"]["text"] == "⏰ Напоминание: Позвонить поставщику" and assistant["unread"] == 1

    # карточка в портале: пока не увидел — она в «свежих»; «+10 мин» — придёт снова; «Готово» — больше не показывать
    assert [x["id"] for x in (await a.get("/api/reminders/fresh")).json()] == [rid]
    assert (await b.post(f"/api/reminders/{rid}/seen")).status_code == 404
    r = await a.post(f"/api/reminders/{rid}/snooze", json={"minutes": 10})
    assert r.status_code == 200 and not r.json()["sent"]
    assert (await a.get("/api/reminders/fresh")).json() == []
    async with db.Session() as s:
        (await s.get(Reminder, rid)).due_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await s.commit()
        assert await reminders.fire_due(s) == 1
    assert (await a.post(f"/api/reminders/{rid}/seen")).status_code == 200
    assert (await a.get("/api/reminders/fresh")).json() == []


async def test_task_offer_on_online_any_of_and_watch(owner, make_client, kot):
    from app import reminders
    (a, ma), (b, mb), (d, md) = await people(owner, make_client)
    k1 = kot(1)
    await tasks(k1)
    chat = await main_group(a)
    sklad = await topic_id(a, chat["id"], "Склад")
    msgs = lambda c: c.get(f"/api/chats/{chat['id']}/messages", params={"topic_id": sklad})  # noqa: E731
    src = (await a.post(f"/api/chats/{chat['id']}/messages", json={
        "topic_id": sklad, "text": "Когда появится Анна или Мария, попросите найти сетку и почистить"})).json()
    got = await tasks(k1)
    assert [(t["kind"], t["task_like"]) for t in got] == [("hint", True)]   # поручение — повод заглянуть

    # помощник предлагает автору — видит только автор
    r = await k1.post("/api/worker/offers", json={"message_id": src["id"], "question": "Напомнить Анне или Марии?",
                                                   "text": "Найти сетку и почистить", "target_ids": [mb["id"], md["id"]],
                                                   "any_of": True, "on_online": True})
    assert r.status_code == 200
    mine = next(m for m in (await msgs(a)).json()["messages"] if m["id"] == src["id"])
    assert mine["extra"]["offer"]["status"] == "new"
    theirs = next(m for m in (await msgs(b)).json()["messages"] if m["id"] == src["id"])
    assert not (theirs["extra"] or {}).get("offer")
    assert (await b.post(f"/api/reminders/offers/{src['id']}", json={"accept": True})).status_code == 404
    assert (await a.post(f"/api/reminders/offers/{src['id']}", json={"accept": True})).json()["status"] == "accepted"

    # кто-то пишет в разговоре — помощнику задача «следить» со списком открытых напоминаний
    await d.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": sklad, "text": "Сетку уже почистили утром"})
    watch = [t for t in await tasks(k1) if t["kind"] == "watch"]
    assert len(watch) == 1 and len(watch[0]["reminders"]) == 2
    rid = watch[0]["reminders"][0]["id"]
    assert (await k1.post(f"/api/worker/reminders/{rid}/cancel", json={"note": "Мария: уже почистили"})).status_code == 200
    kot_chat = next(c for c in (await a.get("/api/chats")).json() if c["kind"] == "assistant")
    note = (await a.get(f"/api/chats/{kot_chat['id']}/messages")).json()["messages"][-1]
    assert note["text"].startswith("↩️ Снял напоминание Анна Сидорова или Мария Счётова: Мария: уже почистили")
    assert note["buttons"][0][0]["data"] == f"restore:{rid}"
    assert (await k1.post(f"/api/worker/reminders/{rid}/restore", json={"requester_id": mb["id"]})).status_code == 403
    assert (await k1.post(f"/api/worker/reminders/{rid}/restore", json={"requester_id": ma["id"]})).status_code == 200

    # Анна появилась — напоминание ей; Марии снято (хватило одной)
    await reminders.appeared(mb["id"])
    b_kot = next(c for c in (await b.get("/api/chats")).json() if c["kind"] == "assistant")
    assert b_kot["last_message"]["text"] == "⏰ Напоминание от Иван Петров (через Кот ИИ): Найти сетку и почистить"
    await reminders.appeared(md["id"])
    d_kot = next((c for c in (await d.get("/api/chats")).json() if c["kind"] == "assistant"), None)
    assert d_kot is None or "Найти сетку" not in ((d_kot["last_message"] or {}).get("text") or "")
