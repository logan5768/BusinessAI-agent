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
    assert answer["sender"]["assistant"] and answer["reply_to_id"] is None   # в личке без цитаты
    assert answer["text"].startswith("Ответ на:") and "Иван Петров" in script.calls[0][0]
    assert [b["text"] for row in answer["buttons"] for b in row] == ["👍", "👎"]

    # «Полезно» убирает кнопки
    await press(emp, answer["id"], f"ok:{answer['id']}")
    await drain(kot)
    assert (await last_messages(emp, chat))[-1]["buttons"] is None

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


async def test_actions_done_at_once_with_undo(people, make_kot):
    """Событие, сообщение коллеге и напоминание выполняются сразу; под ответом — строки и «Отменить»."""
    (owner, mo), (emp, me) = people
    kot = make_kot(1)

    async def plan(prompt, ctx):
        for name, args in (("add_event", {"title": "Привоз фанеры", "starts_at": "2030-05-14 15:00", "tags": ["Склад"]}),
                           ("message_colleague", {"to": "Ольга Владелец", "text": "Фанеру привезли, место готово."}),
                           ("set_reminder", {"text": "Проверить фанеру", "at": "2030-05-14 15:00"})):
            out, err = await call(ctx, name, args)
            assert not err, out
        return "Готово."
    engines.override = Script(plan)
    chat = await assistant_chat(emp, 1)
    await emp.post(f"/api/chats/{chat}/messages", json={"text": "Фанера: в календарь, Ольге и напомни мне"})
    await drain(kot)
    answer = (await last_messages(emp, chat))[-1]
    assert answer["text"] == "Готово."
    # сделанное — строками в кнопках «Отменить» (портал рисует строку и тихую ссылку)
    undo = [row[0] for row in answer["buttons"] if row[0]["data"].startswith("undo:")]
    assert all(b["text"] == "Отменить" for b in undo)
    lines = [b["line"] for b in undo]
    assert lines[0].startswith("📅 14.05.2030 15:00 — Привоз фанеры") and lines[1].startswith("✉️ Ольга Владелец: «Фанеру привезли")
    assert lines[2].startswith("⏰ Напомню 14.05 15:00: Проверить фанеру")

    # всё уже сделано — без нажатий
    g = next(c for c in (await emp.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 1)
    period = {"start": "2030-05-01T00:00:00Z", "end": "2030-06-01T00:00:00Z"}
    assert [e["title"] for e in (await emp.get(f"/api/chats/{g['id']}/events", params=period)).json()] == ["Привоз фанеры"]
    dm = next(c for c in (await owner.get("/api/chats")).json() if c["kind"] == "dm")
    assert dm["last_message"]["text"] == "Фанеру привезли, место готово."

    # «Отменить» сообщение: исчезает у обоих, строка помечена, кнопка снята
    await press(emp, answer["id"], undo[1]["data"])
    await drain(kot)
    answer = next(m for m in await last_messages(emp, chat) if m["id"] == answer["id"])
    assert "↩️ Отменено — Ольга Владелец" in answer["text"]
    assert all(b["data"] != undo[1]["data"] for row in answer["buttons"] for b in row)
    msgs = (await owner.get(f"/api/chats/{dm['id']}/messages")).json()["messages"]
    assert "Фанеру привезли, место готово." not in [m["text"] for m in msgs]
    # «Убрать событие»
    await press(emp, answer["id"], undo[0]["data"])
    await drain(kot)
    assert (await emp.get(f"/api/chats/{g['id']}/events", params=period)).json() == []


async def test_kot_offers_and_watches_conversation(people, make_kot):
    """Поручение «на потом» → Кот предлагает автору напоминание; «уже почистили» → Кот сам снимает,
    автору строчка с «Вернуть»; кнопка возвращает."""
    (owner, mo), (emp, me) = people
    kot = make_kot(1)

    async def plan(prompt, ctx):
        if "Поручение или просьба к конкретным коллегам" in prompt and "ждут открытые напоминания" not in prompt:
            out, err = await call(ctx, "offer_reminder", {"to": ["Ольга Владелец"], "text": "Найти сетку и почистить"})
            assert not err, out
            return "ПРОПУСК"
        if "ждут открытые напоминания" in prompt:
            rid = int(prompt.split("№", 1)[1].split(":", 1)[0])
            out, err = await call(ctx, "cancel_linked_reminder", {"id": rid, "reason": "Иван: уже почистили"})
            assert not err, out
            return "ПРОПУСК"
        return "ПРОПУСК"
    engines.override = Script(plan)
    g = next(c for c in (await emp.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 1)
    topic = next(t["id"] for t in (await emp.get(f"/api/chats/{g['id']}")).json()["topics"] if t["title"] == "Склад")
    src = (await emp.post(f"/api/chats/{g['id']}/messages", json={
        "topic_id": topic, "text": "Когда появится Ольга, попросите найти сетку и почистить"})).json()
    await drain(kot)
    mine = next(m for m in await last_messages(emp, g["id"], topic) if m["id"] == src["id"])
    assert mine["extra"]["offer"]["targets"][0]["name"] == "Ольга Владелец"
    assert (await emp.post(f"/api/reminders/offers/{src['id']}", json={"accept": True})).status_code == 200

    await emp.post(f"/api/chats/{g['id']}/messages", json={"topic_id": topic, "text": "Отбой, сетку уже почистили"})
    await drain(kot)
    chat = await assistant_chat(emp, 1)
    note = (await last_messages(emp, chat))[-1]
    assert note["text"].startswith("↩️ Снял напоминание Ольга Владелец: Иван: уже почистили")
    await press(emp, note["id"], note["buttons"][0][0]["data"])
    await drain(kot)
    note = (await last_messages(emp, chat))[-1]
    assert note["text"].startswith("✅ Вернул напоминание") and note["buttons"] is None


async def test_nightly_digest_and_people_memory(people, make_kot):
    (owner, mo), (emp, me) = people
    kot = make_kot(1)
    await kot.start()
    g = next(c for c in (await emp.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 1)
    topic = next(t["id"] for t in (await emp.get(f"/api/chats/{g['id']}")).json()["topics"] if t["title"] == "Склад")
    await emp.post(f"/api/chats/{g['id']}/messages", json={"topic_id": topic, "text": "Сетку для шелкографии беру я, почищу к пятнице"})

    async def plan(prompt, ctx):
        if "Склад" in prompt and "сетку" in prompt.lower():
            out, err = await call(ctx, "remember_person", {"person": "Иван Петров", "note": "занимается сетками для шелкографии, зовут Ваня"})
            assert not err, out
            return "• Иван Петров взялся почистить сетку для шелкографии к пятнице"
        return "ПРОПУСК"
    engines.override = Script(plan)
    assert await kot.digest() == 1
    assert await kot.digest() == 0   # новых сообщений нет — модель не спрашиваем
    rows = kot.house.digests()
    assert len(rows) == 1 and "Иван Петров взялся" in rows[0]["text"] and rows[0]["place"].endswith("Склад")

    # сводка и заметки о людях — в подсказке модели; «Ваня» находится по памяти
    from kot import prompts
    from kot.tools import Ctx, _who
    ctx = kot.ctx({"requester": me | {"name": "Иван Петров"}, "chat": {"id": g["id"], "kind": "group"}, "topic": None})
    system = prompts.system(kot.info, ctx)
    assert "Иван Петров взялся почистить сетку" in system and "зовут Ваня" in system
    staff = await kot.portal.employees()
    assert _who(staff, "Ваня", house=kot.house)["id"] == me["id"]
    out, err = await call(ctx, "read_digest", {})
    assert not err and "почистить сетку" in out


async def test_service_word_never_shown(people, make_kot):
    """Модель ответила служебным «ПРОПУСК» и ничего не сделала — «думает…» убирается, слово людям не видно."""
    (_, _), (emp, me) = people
    kot = make_kot(1)
    engines.override = Script(lambda p, ctx: _const("ПРОПУСК"))
    chat = await assistant_chat(emp, 1)
    task = (await emp.post(f"/api/chats/{chat}/messages", json={"text": "Спасибо, понял"})).json()
    await drain(kot)
    msgs = await last_messages(emp, chat)
    assert [m["id"] for m in msgs][-1] == task["id"]
    assert all("ПРОПУСК" not in (m["text"] or "") for m in msgs)


async def test_follow_up_continues_conversation(people, make_kot):
    """«Кот, сделай список» → подсказка; «документом» без имени — Кот видит хвост разговора со своей
    подсказкой, понимает, что уточняют для него, и отвечает полноценно в топике."""
    (_, _), (emp, me) = people
    kot = make_kot(1)
    chat = next(c for c in (await emp.get("/api/chats")).json() if c["kind"] == "group" and c["level"] == 1)
    detail = (await emp.get(f"/api/chats/{chat['id']}")).json()
    topic = next(t["id"] for t in detail["topics"] if t["title"] == "Склад")
    answers = iter(["Список: 1. Анна 2. Иван", "ВЗЯТЬ", "Готово: список документом."])
    script = Script(lambda p, ctx: _const(next(answers)))
    engines.override = script
    await emp.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": topic, "text": "кот сделай список сотрудников"})
    await drain(kot)
    q2 = (await emp.post(f"/api/chats/{chat['id']}/messages", json={"topic_id": topic, "text": "документом"})).json()
    await drain(kot)
    prompt = script.calls[1][0]
    assert "кот сделай список сотрудников" in prompt and "(подсказка под этим сообщением): Список: 1. Анна" in prompt
    assert "документом" in prompt and "Недавний разговор" in prompt
    full = script.calls[2][0]
    assert "Недавний разговор" in full and "документом" in full
    msgs = await last_messages(emp, chat["id"], topic)
    reply = [m for m in msgs if m["sender"]["assistant"] and (m.get("reply_to") or {}).get("id") == q2["id"]]
    assert reply and reply[0]["text"].startswith("Готово: список документом.")


async def test_make_document_sends_file(people, make_kot):
    (_, _), (emp, me) = people
    kot = make_kot(1)

    async def plan(prompt, ctx):
        for fmt in ("xlsx", "docx", "pdf"):
            out, err = await call(ctx, "make_document", {
                "format": fmt, "title": "Сотрудники", "filename": "Сотрудники",
                "table": [["ФИО", "Отдел"], ["Анна Соколова", "Руководитель"]]})
            assert not err, out
        return "Готово: список в трёх форматах."
    engines.override = Script(plan)
    chat = await assistant_chat(emp, 1)
    await emp.post(f"/api/chats/{chat}/messages", json={"text": "список сотрудников файлом"})
    await drain(kot)
    files = [a["filename"] for m in await last_messages(emp, chat) for a in m.get("attachments") or []]
    assert {"Сотрудники.xlsx", "Сотрудники.docx", "Сотрудники.pdf"} <= set(files)


async def test_message_via_kot_shows_basis(people, make_kot):
    """Сообщение коллеге «через Кота» — с поводом: цитата факта и откуда (личное поручение автора)."""
    (owner, mo), (emp, me) = people
    kot = make_kot(1)

    async def plan(prompt, ctx):
        out, err = await call(ctx, "message_colleague", {"to": "Ольга Владелец", "text": "Фанеру привезут к 14:30",
                                                         "basis": "Фанеру привезут к 14:30"})
        assert not err, out
        return "Готово."
    engines.override = Script(plan)
    chat = await assistant_chat(emp, 1)
    await emp.post(f"/api/chats/{chat}/messages", json={"text": "напиши Ольге, что фанеру привезут к 14:30"})
    await drain(kot)
    dm = next(c for c in (await owner.get("/api/chats")).json() if c["kind"] == "dm")
    msg = (await owner.get(f"/api/chats/{dm['id']}/messages")).json()["messages"][-1]
    basis = msg["extra"]["via"]["basis"]
    assert basis["quote"] == "Фанеру привезут к 14:30" and basis["source"].endswith("личное поручение")
    assert "link" not in basis
