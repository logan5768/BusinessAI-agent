from kot import engines
from kot.tools import call, tools_for

from .conftest import Script, assistant_chat, drain, last_messages


async def press(client, message_id, data):
    r = await client.post(f"/api/messages/{message_id}/button", json={"data": data})
    assert r.status_code == 200, r.text


async def test_answer_with_buttons_ok_more_bad(people, make_kot):
    (_, _), (emp, me) = people
    kot = make_kot(1)
    engines.override = script = Script(lambda p, ctx: _echo(p))
    chat = await assistant_chat(emp, 1)
    task = (await emp.post(f"/api/chats/{chat}/messages", json={"text": "Напиши письмо поставщику"})).json()
    await drain(kot)

    msgs = await last_messages(emp, chat)
    answer = msgs[-1]
    assert answer["sender"]["assistant"] and answer["reply_to_id"] == task["id"]
    assert answer["text"].startswith("Ответ на:") and "Иван Петров" in script.calls[0][0]
    assert [b["text"] for row in answer["buttons"] for b in row] == ["✏️ Дополнить запрос", "👍 Полезно", "👎 Не полезно"]

    # «Дополнить запрос»: вопрос, уточнение, обновлённый ответ; служебные сообщения убраны
    await press(emp, answer["id"], f"more:{answer['id']}")
    await drain(kot)
    ask = (await last_messages(emp, chat))[-1]
    assert ask["text"].startswith("✏️ Напишите, что добавить")
    await emp.post(f"/api/chats/{chat}/messages", json={"text": "Добавь сроки поставки"})
    await drain(kot)
    msgs = await last_messages(emp, chat)
    alive = [m for m in msgs if m["kind"] != "deleted"]
    assert [m["id"] for m in alive] == [task["id"], answer["id"]]
    assert "Дополнение от сотрудника" in script.calls[-1][0] and "сроки поставки" in alive[-1]["text"]

    # «Полезно» убирает кнопки
    await press(emp, answer["id"], f"ok:{answer['id']}")
    await drain(kot)
    assert (await last_messages(emp, chat))[-2]["buttons"] is None

    # «Не полезно» удаляет ответ и задачу
    task2 = (await emp.post(f"/api/chats/{chat}/messages", json={"text": "Ещё вопрос"})).json()
    await drain(kot)
    answer2 = (await last_messages(emp, chat))[-1]
    await press(emp, answer2["id"], f"bad:{answer2['id']}")
    await drain(kot)
    ids = {m["id"] for m in await last_messages(emp, chat, n=20)}
    assert task2["id"] not in ids and answer2["id"] not in ids


async def _echo(prompt):
    task = prompt.split("Задача:\n", 1)[-1]
    return f"Ответ на: {task}"


async def test_publishing_only_for_level2_and_through_button(people, make_kot):
    (owner, mo), (emp, me) = people
    kot, kot2 = make_kot(1), make_kot(2)

    async def scenario(prompt, ctx):
        names = set(tools_for(ctx))
        if "draft_post" not in names:
            text, err = await call(ctx, "draft_post", {"group": "Рабочая", "topic": "Общий", "text": "x"})
            assert err
            return "Публиковать от лица компании может только второй уровень."
        text, err = await call(ctx, "draft_post", {"group": "Рабочая группа", "topic": "Общий",
                                                   "text": "Коллеги, в пятницу собрание в 10:00."})
        assert not err, text
        return "Подготовил черновик поста в «Общий»."
    engines.override = Script(scenario)

    chat_e = await assistant_chat(emp, 1)
    await emp.post(f"/api/chats/{chat_e}/messages", json={"text": "Напиши всем, что в пятницу собрание"})
    await drain(kot)
    assert "только второй уровень" in (await last_messages(emp, chat_e))[-1]["text"]

    chat_o = await assistant_chat(owner, 2)   # владельцу отвечает помощник второго уровня
    await owner.post(f"/api/chats/{chat_o}/messages", json={"text": "Напиши всем, что в пятницу собрание"})
    await drain(kot2)
    preview = (await last_messages(owner, chat_o))[-1]
    assert preview["text"].startswith("📝 Черновик поста → Рабочая группа › Общий")
    send = preview["buttons"][0][0]["data"]
    assert send.startswith("draft:send:")

    # сотрудник чужой чат с помощником не видит — и нажать кнопку не может
    r = await emp.post(f"/api/messages/{preview['id']}/button", json={"data": send})
    assert r.status_code == 404

    await press(owner, preview["id"], send)
    await drain(kot2)
    assert (await last_messages(owner, chat_o))[-1]["text"].startswith("✅ Готово")
    group = next(c for c in (await emp.get("/api/chats")).json() if c["kind"] == "group")
    topics = (await emp.get(f"/api/chats/{group['id']}")).json()["topics"]
    general = next(t["id"] for t in topics if t["title"] == "Общий")
    posted = (await last_messages(emp, group["id"], general))[-1]
    assert posted["text"] == "Коллеги, в пятницу собрание в 10:00." and posted["sender"]["assistant"]
    # кнопки убраны — повторное нажатие отклоняется, второй раз пост не уйдёт
    r = await owner.post(f"/api/messages/{preview['id']}/button", json={"data": send})
    assert r.status_code == 404


async def test_draft_edit_flow(people, make_kot):
    (owner, mo), _ = people
    kot = make_kot(2)
    version = {"n": 0}

    async def scenario(prompt, ctx):
        version["n"] += 1
        await call(ctx, "draft_poll", {"group": "Рабочая группа", "topic": "Общий", "question": f"Вариант {version['n']}",
                                       "options": ["да", "нет"]})
        return "Готово"
    engines.override = Script(scenario)
    chat = await assistant_chat(owner, 2)
    await owner.post(f"/api/chats/{chat}/messages", json={"text": "Сделай опрос"})
    await drain(kot)
    preview = (await last_messages(owner, chat))[-1]
    edit = preview["buttons"][1][0]["data"]
    await press(owner, preview["id"], edit)
    await drain(kot)
    await owner.post(f"/api/chats/{chat}/messages", json={"text": "Поменяй вопрос"})
    await drain(kot)
    msgs = [m for m in await last_messages(owner, chat, n=20) if m["kind"] != "deleted"]
    updated = next(m for m in msgs if m["id"] == preview["id"])
    assert "Вариант 2" in updated["text"] and updated["buttons"]


async def test_level1_cannot_reach_level2_data(people, make_kot):
    (owner, mo), (emp, me) = people
    kot = make_kot(1)
    await owner.patch(f"/api/admin/users/{me['id']}", json={"role": "admin"})   # даже администратор первого уровня
    seen = {}

    async def scenario(prompt, ctx):
        seen["topics"] = (await call(ctx, "list_topics", {}))[0]
        seen["read"] = await call(ctx, "read_messages", {"group": "Группа второго уровня доступа"})
        seen["docs"] = await call(ctx, "read_messages", {"group": "Рабочая группа", "topic": "Документы"})
        return "ок"
    engines.override = Script(scenario)
    chat = await assistant_chat(emp, 1)
    await emp.post(f"/api/chats/{chat}/messages", json={"text": "Покажи закрытый бюджет"})
    await drain(kot)
    assert "второго уровня" not in seen["topics"] and "Документы" not in seen["topics"]
    assert seen["read"][1] and seen["docs"][1]   # обе попытки — ошибки


async def test_files_land_in_the_right_house(people, make_kot):
    (owner, mo), (emp, me) = people
    kot1, kot2 = make_kot(1), make_kot(2)
    await kot1.start()
    await kot2.start()
    await drain(kot1)
    await drain(kot2)
    group = next(c for c in (await emp.get("/api/chats")).json() if c["kind"] == "group")
    topics = (await emp.get(f"/api/chats/{group['id']}")).json()["topics"]
    tid = {t["title"]: t["id"] for t in topics}
    await emp.post(f"/api/chats/{group['id']}/media", data={"topic_id": str(tid["Склад"])},
                   files={"files": ("остатки.csv", "товар;кол-во\nподдоны;40\n".encode(), "text/csv")})
    await emp.post(f"/api/chats/{group['id']}/media", data={"topic_id": str(tid["Документы"])},
                   files={"files": ("заявление.txt", "Прошу предоставить отпуск".encode(), "text/plain")})
    await drain(kot1)
    await drain(kot2)
    assert [f["filename"] for f in kot1.house.search_files("поддоны")] == ["остатки.csv"]
    assert kot1.house.search_files("отпуск") == []
    assert [f["filename"] for f in kot2.house.search_files("отпуск")] == ["заявление.txt"]
    assert kot2.house.search_files("поддоны") == []


async def test_attachment_text_goes_into_prompt(people, make_kot):
    _, (emp, me) = people
    kot = make_kot(1)
    engines.override = script = Script(lambda p, ctx: _echo(p))
    chat = await assistant_chat(emp, 1)
    await emp.post(f"/api/chats/{chat}/media", data={"text": "Проверь договор"},
                   files={"files": ("договор.txt", "Срок оплаты 30 дней".encode(), "text/plain")})
    await drain(kot)
    assert "Срок оплаты 30 дней" in script.calls[0][0]
    assert kot.house.search_files("оплаты")


async def test_admin_creates_topic_via_level2(people, make_kot):
    (owner, mo), (emp, me) = people
    kot = make_kot(2)

    async def scenario(prompt, ctx):
        assert "draft_topic" in tools_for(ctx)
        text, err = await call(ctx, "find_emoji", {"query": "завод"})
        assert not err and "🏭" in text, text
        text, err = await call(ctx, "draft_topic", {"group": "Рабочая группа", "title": "Отгрузки", "icon": "🤡"})
        assert err and "find_emoji" in text                     # эмодзи не из набора портала
        text, err = await call(ctx, "draft_topic", {"group": "Рабочая группа", "title": "Отгрузки", "loud": True,
                                                    "icon": "🏭"})
        assert not err, text
        return "Черновик топика готов."
    engines.override = Script(scenario)
    chat = await assistant_chat(owner, 2)
    await owner.post(f"/api/chats/{chat}/messages", json={"text": "Создай топик Отгрузки в рабочей группе"})
    await drain(kot)
    preview = (await last_messages(owner, chat))[-1]
    await press(owner, preview["id"], preview["buttons"][0][0]["data"])
    await drain(kot)
    group = next(c for c in (await emp.get("/api/chats")).json() if c["kind"] == "group")
    topics = {t["title"]: t for t in (await emp.get(f"/api/chats/{group['id']}")).json()["topics"]}
    assert topics["Отгрузки"]["icon"] == "🏭"


async def test_hint_or_silence(people, make_kot):
    (_, _), (emp, me) = people
    kot = make_kot(1)
    chat = next(c for c in (await emp.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 1)
    detail = (await emp.get(f"/api/chats/{chat['id']}")).json()
    topic = next(t["id"] for t in detail["topics"] if t["title"] == "Склад")
    answers = iter(["По «Остатки.csv»: 6 листов.", "ПРОПУСК"])
    engines.override = Script(lambda p, ctx: _const(next(answers)))
    q1 = (await emp.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": topic, "text": "Сколько ПЭТ осталось?"})).json()
    await drain(kot)
    q2 = (await emp.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": topic, "text": "Кто идёт на обед?"})).json()
    await drain(kot)
    msgs = await last_messages(emp, chat["id"], topic)
    by_id = {m["id"]: m for m in msgs}
    assert by_id[q1["id"]]["extra"]["hint"]["text"] == "По «Остатки.csv»: 6 листов."
    assert not (by_id[q2["id"]]["extra"] or {}).get("hint")
    assert all(not m["sender"]["assistant"] for m in msgs)   # в чат Кот не пишет


async def _const(text):
    return text


async def test_event_from_request_with_button(people, make_kot):
    (owner, mo), (emp, me) = people
    kot = make_kot(1)

    async def plan(prompt, ctx):
        await call(ctx, "draft_event", {"title": "Привоз фанеры", "starts_at": "2030-05-14 15:00", "tags": ["Склад"]})
        return "Готово, подтвердите кнопкой."
    engines.override = Script(plan)
    chat = await assistant_chat(emp, 1)
    await emp.post(f"/api/chats/{chat}/messages", json={"text": "Добавь в календарь привоз фанеры"})
    await drain(kot)
    draft = (await last_messages(emp, chat))[-1]
    assert draft["text"].startswith("📅 Событие") and "14.05.2030 15:00" in draft["text"]
    assert draft["buttons"][0][0]["text"] == "✅ Добавить в календарь"
    await press(emp, draft["id"], draft["buttons"][0][0]["data"])
    await drain(kot)
    assert (await last_messages(emp, chat))[-1]["text"].startswith("✅ Готово")
    g = next(c for c in (await emp.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 1)
    evs = (await emp.get(f"/api/chats/{g['id']}/events", params={"start": "2030-05-01T00:00:00Z", "end": "2030-06-01T00:00:00Z"})).json()
    assert [(e["title"], e["tags"]) for e in evs] == [("Привоз фанеры", ["Склад"])]


async def test_dm_and_reminder(people, make_kot):
    (owner, mo), (emp, me) = people
    kot = make_kot(1)

    async def plan(prompt, ctx):
        await call(ctx, "draft_message", {"to": "Ольга Владелец", "text": "Ольга, привезли фанеру."})
        out, err = await call(ctx, "set_reminder", {"text": "Проверить фанеру", "at": "2030-05-14 15:00"})
        assert not err, out
        listed, _ = await call(ctx, "list_reminders", {})
        assert "Проверить фанеру" in listed
        return "Сделано."
    engines.override = Script(plan)
    chat = await assistant_chat(emp, 1)
    await emp.post(f"/api/chats/{chat}/messages", json={"text": "Напиши Ольге про фанеру и напомни мне проверить"})
    await drain(kot)
    draft = (await last_messages(emp, chat))[-1]
    assert draft["text"].startswith("✉️ Сообщение для Ольга Владелец")
    await press(emp, draft["id"], draft["buttons"][0][0]["data"])
    await drain(kot)
    dm = next(c for c in (await owner.get("/api/chats")).json() if c["kind"] == "dm")
    assert dm["last_message"]["text"] == "Ольга, привезли фанеру." and dm["title"] == "Иван Петров"
