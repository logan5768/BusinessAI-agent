"""Инструменты помощника. Набор зависит от того, кто спрашивает:

  всем                         — топики и сообщения групп (в пределах уровня помощника), поиск,
                                 сотрудники, файлы домика, документы компании, память отдела, навыки;
  второй уровень и админы      — черновики постов и опросов, запись навыков;
  админы (помощник 2 уровня)   — черновики новых групп и топиков.

Черновик ничего не публикует: под ним кнопки «Отправить / Изменить / Отмена» для автора запроса.
Права на данные проверяет сервер портала по токену помощника — инструменты не могут их обойти.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .house import DIGEST_DAYS, MEMORY_LIMIT, PERSON_LIMIT, SKILL_LIMIT, House
from .portal import Portal, PortalError


class ToolError(Exception):
    pass


@dataclass
class Ctx:
    level: int
    request: str
    requester: dict
    chat: dict
    topic: dict | None
    portal: Portal
    house: House
    connectors: dict = field(default_factory=dict)
    message_id: int | None = None   # сообщение в группе, о котором речь (подсказка, поручение, слежение)

    @property
    def is_admin(self) -> bool:
        return self.requester.get("role") in ("owner", "admin")

    @property
    def can_publish(self) -> bool:
        return self.requester.get("level", 1) >= 2 or self.is_admin

    @property
    def can_structure(self) -> bool:
        return self.level >= 2 and self.is_admin

    @property
    def dept(self) -> str:
        return self.requester.get("department") or ""

    def dump(self) -> str:
        return json.dumps({"level": self.level, "request": self.request, "requester": self.requester,
                           "chat": self.chat, "topic": self.topic, "message_id": self.message_id}, ensure_ascii=False)


def norm(s) -> str:
    return " ".join(str(s or "").casefold().replace("ё", "е").split())


async def resolve(ctx: Ctx, group, topic=None, need_topic: bool = True) -> tuple[dict, dict | None]:
    groups = await ctx.portal.topics()
    key = norm(group)
    found = [g for g in groups if str(g["id"]) == key or norm(g["title"]) == key] or \
            [g for g in groups if key and key in norm(g["title"])]
    if len(found) != 1:
        raise ToolError("Уточните группу. Доступны: " + ", ".join(f"«{g['title']}»" for g in groups))
    g = found[0]
    if topic in (None, "") and not need_topic:
        return g, None
    key = norm(topic or "общий")
    ts = [t for t in g["topics"] if str(t["id"]) == key or norm(t["title"]) == key] or \
         [t for t in g["topics"] if key in norm(t["title"])]
    if len(ts) != 1:
        raise ToolError(f"Уточните топик в «{g['title']}». Доступны: " + ", ".join(f"«{t['title']}»" for t in g["topics"]))
    return g, ts[0]


def fmt(msgs: list[dict]) -> str:
    if not msgs:
        return "Сообщений нет."
    lines = []
    for m in msgs:
        head = f"[#{m['id']}{', ответ на #' + str(m['reply_to_id']) if m.get('reply_to_id') else ''}] " \
               f"{str(m['created_at'])[:16].replace('T', ' ')} {m['sender']}"
        files = ", ".join(a["filename"] for a in m.get("attachments", []))
        lines.append(f"{head}: {m['text']}" + (f" [файлы: {files}]" if files else ""))
    return "\n".join(lines)


# --- чтение -------------------------------------------------------------------------------------

async def list_events(ctx: Ctx, a: dict) -> str:
    from datetime import datetime
    events = await ctx.portal.events(ctx.requester["id"], int(a.get("days") or 60))   # глазами спрашивающего
    if not events:
        return "В календарях групп нет ближайших событий."
    lines = []
    for e in events:
        start = datetime.fromisoformat(str(e["starts_at"]).replace("Z", "+00:00")).astimezone()
        when = start.strftime("%d.%m.%Y") + ("" if e["all_day"] else start.strftime(" %H:%M"))
        who = ", ".join(e["tags"]) if e["tags"] else "все"
        extra = "".join(f"; {x}" for x in (e.get("place"), e.get("notes")) if x)
        lines.append(f"{when} — {e['title']} (группа «{e['group']}», для: {who}{extra})")
    return "\n".join(lines)


async def list_topics(ctx: Ctx, a: dict) -> str:
    out = []
    for g in await ctx.portal.topics():
        out.append(f"Группа «{g['title']}» (уровень {g['level']}):")
        for t in g["topics"]:
            rules = [r for r, on in (("оповещения", t["loud"]), ("приём документов", t["inbox_tags"]),
                                     ("здесь отвечает помощник", t["assistant"]),
                                     ("пишут только " + ", ".join(t["write_tags"]), t["write_tags"])) if on]
            out.append(f"  - {t['title']}" + (f" ({'; '.join(rules)})" if rules else ""))
    return "\n".join(out) or "Групп нет."


async def read_messages(ctx: Ctx, a: dict) -> str:
    g, t = await resolve(ctx, a.get("group"), a.get("topic"), need_topic=False)
    msgs = await ctx.portal.messages(g["id"], t["id"] if t else None, int(a.get("limit") or 50))
    return f"«{g['title']}»{' › ' + t['title'] if t else ''}:\n" + fmt(msgs)


async def search_messages(ctx: Ctx, a: dict) -> str:
    return fmt(await ctx.portal.search(a.get("query", ""), int(a.get("limit") or 30)))


async def list_employees(ctx: Ctx, a: dict) -> str:
    rows = await ctx.portal.employees()
    # телефон портал отдаёт только помощнику второго уровня
    return "\n".join(f"{u['name']} — {u['department'] or 'без отдела'}" + (f" ({', '.join(u['tags'])})" if u["tags"] else "")
                     + (f", тел. {u['phone']}" if u.get("phone") else "") for u in rows) or "Сотрудников нет."


async def search_files(ctx: Ctx, a: dict) -> str:
    found = ctx.house.search_files(a.get("query", ""))
    return "\n".join(f"[файл {f['id']}, ссылка #a{f['attachment_id']}] {f['filename']} — {f['place']}, {f['sender']}, "
                     f"{str(f['created_at'])[:10]}"
                     + (f": …{f['snippet']}…" if f["snippet"] else "") for f in found) or "Файлов не нашлось."


async def read_file(ctx: Ctx, a: dict) -> str:
    f = ctx.house.read_file(int(a.get("file_id") or 0))
    if f is None:
        raise ToolError("Нет такого файла в домике.")
    return f"{f['filename']} ({f['place']}, {f['sender']}):\n{f['text'] or '(текст из файла не извлекается)'}"


async def docs_search(ctx: Ctx, a: dict) -> str:
    out = []
    for name, c in ctx.connectors.items():
        if a.get("source") and norm(a["source"]) not in norm(name):
            continue
        try:
            for d in await c.search(a.get("query", "")):
                out.append(f"[{name} :: {d['id']}] {d['title']} — {d.get('snippet', '')}")
        except Exception as e:  # noqa: BLE001
            out.append(f"[{name}] недоступен: {e}")
    return "\n".join(out) or "Ничего не нашлось."


async def docs_read(ctx: Ctx, a: dict) -> str:
    c = ctx.connectors.get(a.get("source", ""))
    if c is None:
        raise ToolError("Нет такого источника. Есть: " + ", ".join(ctx.connectors))
    return (await c.read(str(a.get("id", ""))))[:30000]


# --- память и навыки ----------------------------------------------------------------------------

async def remember(ctx: Ctx, a: dict) -> str:
    note = " ".join(str(a.get("note") or "").split())[:500]
    if not note:
        raise ToolError("Пустая заметка.")
    lines = ctx.house.memory(ctx.dept)
    if sum(map(len, lines)) + len(note) > MEMORY_LIMIT:
        raise ToolError("Память отдела заполнена — удалите устаревшее через forget.")
    ctx.house.set_memory(ctx.dept, lines + [note])
    return f"Запомнил для отдела «{ctx.dept or 'Без отдела'}»."


async def forget(ctx: Ctx, a: dict) -> str:
    lines = ctx.house.memory(ctx.dept)
    n = int(a.get("number") or 0)
    if not 1 <= n <= len(lines):
        raise ToolError("Нет заметки с таким номером.")
    removed = lines.pop(n - 1)
    ctx.house.set_memory(ctx.dept, lines)
    return f"Удалил: {removed}"


async def remember_person(ctx: Ctx, a: dict) -> str:
    """Заметка о сотруднике: как его называют, чем занимается, когда бывает — помогает понимать поручения."""
    note = " ".join(str(a.get("note") or "").split())[:300]
    if not note:
        raise ToolError("Пустая заметка.")
    e = _who(await ctx.portal.employees(), str(a.get("person") or ""), house=ctx.house)
    notes = [n for n in ctx.house.person(e["id"]) if norm(n) != norm(note)]
    if sum(map(len, notes)) + len(note) > PERSON_LIMIT:
        raise ToolError(f"О {e['name']} уже много заметок — удали устаревшие через forget_person_note.")
    ctx.house.set_person(e["id"], e["name"], notes + [note])
    return f"Запомнил о {e['name']}: {note}"


async def recall_person(ctx: Ctx, a: dict) -> str:
    e = _who(await ctx.portal.employees(), str(a.get("person") or ""), house=ctx.house)
    notes = ctx.house.person(e["id"])
    head = f"{e['name']} (id {e['id']}, отдел «{e.get('department') or 'без отдела'}»)"
    return head + (":\n" + "\n".join(f"{i}. {n}" for i, n in enumerate(notes, 1)) if notes else ": заметок нет.")


async def forget_person_note(ctx: Ctx, a: dict) -> str:
    e = _who(await ctx.portal.employees(), str(a.get("person") or ""), house=ctx.house)
    notes = ctx.house.person(e["id"])
    n = int(a.get("number") or 0)
    if not 1 <= n <= len(notes):
        raise ToolError("Нет заметки с таким номером — посмотри recall_person.")
    removed = notes.pop(n - 1)
    ctx.house.set_person(e["id"], e["name"], notes)
    return f"Удалил о {e['name']}: {removed}"


async def read_digest(ctx: Ctx, a: dict) -> str:
    """Ночные сводки по топикам: что решили, кто за что взялся, что открыто."""
    days = max(1, min(int(a.get("days") or DIGEST_DAYS), DIGEST_DAYS))
    topic_id = None
    if a.get("group"):
        _, t = await resolve(ctx, a.get("group"), a.get("topic"), need_topic=bool(a.get("topic")))
        topic_id = t["id"] if t else None
    rows = ctx.house.digests(topic_id, days)
    if not rows:
        return "Сводок пока нет (составляю их по ходу дня и ночью)."
    return "\n\n".join(f"{r['day']} · {r['place']}:\n{r['text']}" for r in rows)


async def search_archive(ctx: Ctx, a: dict) -> str:
    """Архив сводок за всё время — что обсуждали и решали раньше недели назад."""
    rows = ctx.house.search_digests(str(a.get("query") or ""))
    if not rows:
        return "В архиве сводок ничего не нашлось. Попробуй другие слова или search_messages."
    return "\n\n".join(f"{r['day']} · {r['place']}:\n{r['text']}" for r in rows)


async def make_document(ctx: Ctx, a: dict) -> str:
    """Сделать документ (таблица xlsx, документ docx, PDF) и прислать его файлом в этот же чат."""
    from . import documents
    fmt = str(a.get("format") or "xlsx").lower()
    try:
        data, mime = documents.make(fmt, a.get("title") or "", a.get("paragraphs"), a.get("table"))
    except documents.DocError as e:
        raise ToolError(str(e)) from None
    name = documents.filename(a.get("filename") or a.get("title") or "", fmt)
    # без цитаты: рядом ответ помощника, который уже отвечает на просьбу, — вторая цитата только мешает
    await ctx.portal.send_file(ctx.chat["id"], (ctx.topic or {}).get("id"), name, data, mime,
                               text=" ".join(str(a.get("caption") or "").split())[:500])
    return (f"Файл «{name}» отправлен в чат. Не пересказывай его содержимое целиком — "
            "одной фразой скажи, что в нём.")


async def read_skill(ctx: Ctx, a: dict) -> str:
    p = ctx.house.skill_path(a.get("name", ""))
    if not p.exists():
        raise ToolError("Нет такого навыка. Есть: " + ", ".join(n for n, _ in ctx.house.skills()))
    return p.read_text(encoding="utf-8")


async def save_skill(ctx: Ctx, a: dict) -> str:
    desc, body = " ".join(str(a.get("description") or "").split()), str(a.get("content") or "").strip()
    if not desc or not body or len(body) > SKILL_LIMIT:
        raise ToolError(f"Нужны описание и текст навыка до {SKILL_LIMIT} символов.")
    ctx.house.skill_path(a.get("name", "")).write_text(f"# {desc}\n\n{body}\n", encoding="utf-8")
    return "Навык сохранён — помощник будет применять его для всех сотрудников."


async def delete_skill(ctx: Ctx, a: dict) -> str:
    p = ctx.house.skill_path(a.get("name", ""))
    if not p.exists():
        raise ToolError("Нет такого навыка.")
    p.unlink()
    return "Навык удалён."


# --- черновики ----------------------------------------------------------------------------------

def _when(value, field: str):
    """«2026-12-16 14:30» или «2026-12-16» (местное время) → datetime с часовым поясом."""
    from datetime import datetime
    s = str(value or "").strip().replace("T", " ")
    for f in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, f).astimezone(), f == "%Y-%m-%d"
        except ValueError:
            pass
    raise ToolError(f"{field}: нужен формат «ГГГГ-ММ-ДД ЧЧ:ММ» (или «ГГГГ-ММ-ДД» для события на весь день).")


async def draft_event(ctx: Ctx, a: dict) -> str:
    title = " ".join(str(a.get("title") or "").split())
    if not title or len(title) > 200:
        raise ToolError("Нужно название события до 200 символов.")
    if a.get("group"):
        g, _ = await resolve(ctx, a.get("group"), need_topic=False)
    else:   # по умолчанию — группа, где попросили, иначе общая группа
        groups = await ctx.portal.topics()
        here = (ctx.chat or {}).get("id") if (ctx.chat or {}).get("kind") == "group" else None
        g = next((x for x in groups if x["id"] == here), None) or (groups[0] if groups else None)
        if g is None:
            raise ToolError("Нет групп с календарём.")
    start, day = _when(a.get("starts_at"), "Начало")
    end = _when(a.get("ends_at"), "Окончание")[0] if a.get("ends_at") else None
    all_day = bool(a.get("all_day")) or day
    when = start.strftime("%d.%m.%Y") + ("" if all_day else start.strftime(" %H:%M")) + \
        (end.strftime("–%H:%M") if end and not all_day else "")
    body = {"chat_id": g["id"], "where": g["title"], "title": title, "starts_at": start.isoformat(),
            "ends_at": end.isoformat() if end else None, "all_day": all_day, "when": when,
            "notes": str(a.get("notes") or "").strip()[:2000] or None,
            "tags": [str(t) for t in a.get("tags") or []]}
    r = await ctx.portal.create_event(ctx.requester["id"], g["id"], title, body["starts_at"], ends_at=body["ends_at"],
                                      all_day=all_day, notes=body["notes"], tags=body["tags"])
    ctx.house.add_done(ctx.request, "event", {**body, "event_id": r["id"]}, ctx.requester["id"])
    return (f"Событие «{title}» ({when}) добавлено в календарь «{g['title']}». Под ответом будет кнопка «Отменить» — "
            "не пересказывай это в ответе. (Обычный сотрудник ставит события только своему отделу; «для всех» — администратор.)")


async def draft_message(ctx: Ctx, a: dict) -> str:
    text = str(a.get("text") or "").strip()
    if not text or len(text) > 4000:
        raise ToolError("Текст сообщения: от 1 до 4000 символов.")
    key = norm(a.get("to"))
    people = [e for e in await ctx.portal.employees() if e["id"] != ctx.requester["id"]]
    found = [e for e in people if str(e["id"]) == key or norm(e["name"]) == key] or \
            [e for e in people if key and all(w in norm(e["name"]) for w in key.split())]
    if len(found) != 1:
        some = ", ".join(e["name"] for e in found[:8]) if found else "никого не нашёл"
        raise ToolError(f"Уточните, кому написать ({some}). Список — list_employees.")
    e = found[0]
    # повод — серой строкой под пометкой «через Кота»: факт словами источника и откуда он (сообщение в группе —
    # ссылкой, если получатель его видит; иначе — «личное поручение» автора)
    mid = a.get("basis_message_id") or (ctx.message_id if (ctx.chat or {}).get("kind") == "group" else None)
    basis = {"quote": " ".join(str(a.get("basis") or "").split())[:200],
             "message_id": int(mid) if str(mid or "").isdigit() else None}
    r = await ctx.portal.send_dm(ctx.requester["id"], e["id"], text, basis=basis)
    ctx.house.add_done(ctx.request, "dm", {"to_id": e["id"], "to": e["name"], "text": text, "message_id": r["id"]},
                       ctx.requester["id"])
    return (f"Отправлено {e['name']} от имени автора запроса (с пометкой «через» тебя). Под ответом будет кнопка "
            "«Отменить» — не пересказывай сообщение в ответе.")


async def set_reminder(ctx: Ctx, a: dict) -> str:
    text = " ".join(str(a.get("text") or "").split())
    if not text:
        raise ToolError("Нужен текст напоминания.")
    due, day = _when(a.get("at"), "Время")
    if day:
        due = due.replace(hour=9)
    from datetime import datetime, timedelta
    now = datetime.now().astimezone()
    if now - timedelta(minutes=3) < due <= now:   # «через минуту» с точностью до минуты попало в прошлое
        due = now + timedelta(minutes=1)
    r = await ctx.portal.add_reminder(ctx.requester["id"], text, due.isoformat())
    ctx.house.add_done(ctx.request, "reminder", {"reminder_id": r["id"], "text": text, "when": f"{due:%d.%m %H:%M}"},
                       ctx.requester["id"])
    return f"Напоминание №{r['id']} поставлено на {due:%d.%m.%Y %H:%M}. Под ответом будет кнопка «Отменить»."


def _who(people: list[dict], key: str, exclude: int | None = None, house=None) -> dict:
    """Сотрудник по тому, как его назвали: «Ира», «Бечина», «Ирина Иванова», номер — и по памяти о людях
    («Бечина — так зовут Ирину Бечину»)."""
    k = norm(key)
    pool = [e for e in people if e["id"] != exclude]
    found = [e for e in pool if str(e["id"]) == k or norm(e["name"]) == k] or \
            [e for e in pool if k and all(w in norm(e["name"]) for w in k.split())]
    if not found and house is not None and k:
        found = [e for e in pool if any(k in norm(n) for n in house.person(e["id"]))]
    if len(found) != 1:
        some = ", ".join(e["name"] for e in found[:8]) if found else "никого не нашёл"
        raise ToolError(f"Не понял, кто такой «{key}» ({some}). Посмотри list_employees и передай номер (id).")
    return found[0]


async def offer_reminder(ctx: Ctx, a: dict) -> str:
    """Предложить автору сообщения напоминание коллеге (видит только автор, соглашается кнопкой)."""
    if not ctx.message_id or (ctx.chat or {}).get("kind") != "group":
        raise ToolError("Предлагать напоминание можно только по сообщению в группе.")
    people = await ctx.portal.employees()
    targets = [_who(people, str(x), exclude=ctx.requester["id"], house=ctx.house) for x in (a.get("to") or [])][:5]
    if not targets:
        raise ToolError("Кому напомнить? Передай одного или нескольких сотрудников в to.")
    text = " ".join(str(a.get("text") or "").split())
    if not text:
        raise ToolError("Нужен текст напоминания — что сделать, коротко, своими словами автора.")
    on_online = a.get("at") in (None, "", "online")
    due = None if on_online else _when(a.get("at"), "Время")[0].isoformat()
    any_of = bool(a.get("any_of")) and len(targets) > 1
    names = (" или " if any_of else " и ").join(e["name"] for e in targets)
    when = "когда появится в портале" if on_online else f"в {a.get('at')}"
    question = str(a.get("question") or f"Напомнить: {names} — {when}?").strip()
    await ctx.portal.offer(ctx.message_id, question, text, [e["id"] for e in targets], any_of, on_online, due)
    return (f"Предложение показано автору под его сообщением — видит только он ({names}, {when}). "
            "Не пересказывай его: автор сам нажмёт «Напомнить» или «Не надо».")


async def cancel_linked_reminder(ctx: Ctx, a: dict) -> str:
    note = " ".join(str(a.get("reason") or "").split())
    if not note:
        raise ToolError("Нужна причина — коротко, со ссылкой на сообщение: «Дмитрий написал: уже почистили».")
    await ctx.portal.cancel_linked(int(a.get("id") or 0), note)
    return "Снято. Автор получил строчку с кнопкой «Вернуть»."


async def change_linked_reminder(ctx: Ctx, a: dict) -> str:
    note = " ".join(str(a.get("reason") or "").split())
    if not note:
        raise ToolError("Нужна причина — что и почему поменял, коротко.")
    at = a.get("at")
    on_online = True if at == "online" else None
    due = _when(at, "Время")[0].isoformat() if at and at != "online" else None
    await ctx.portal.change_linked(int(a.get("id") or 0), note, text=a.get("text"), due_at=due, on_online=on_online)
    return "Поменял. Автор получил строчку об этом."


async def list_reminders(ctx: Ctx, a: dict) -> str:
    from datetime import datetime
    rows = await ctx.portal.reminders(ctx.requester["id"])
    if not rows:
        return "Напоминаний нет."
    def line(r):
        when = "когда появится" if not r.get("due_at") else \
            f"{datetime.fromisoformat(str(r['due_at']).replace('Z', '+00:00')).astimezone():%d.%m.%Y %H:%M}"
        whom = "" if r.get("user_id") == ctx.requester["id"] else f" (для {r.get('user')})"
        return f"№{r['id']} — {when}{whom}: {r['text']}"
    return "\n".join(line(r) for r in rows)


async def cancel_reminder(ctx: Ctx, a: dict) -> str:
    await ctx.portal.cancel_reminder(int(a.get("number") or 0), ctx.requester["id"])
    return "Напоминание удалено."


async def draft_post(ctx: Ctx, a: dict) -> str:
    text = str(a.get("text") or "").strip()
    if not text or len(text) > 4000:
        raise ToolError("Текст поста: от 1 до 4000 символов.")
    g, t = await resolve(ctx, a.get("group"), a.get("topic"))
    ctx.house.add_draft(ctx.request, "post", {"chat_id": g["id"], "topic_id": t["id"], "where": f"{g['title']} › {t['title']}",
                                              "text": text}, ctx.requester["id"])
    return f"Черновик поста для «{g['title']} › {t['title']}» готов — автор запроса отправит его кнопкой."


async def draft_poll(ctx: Ctx, a: dict) -> str:
    q = str(a.get("question") or "").strip()
    opts = [str(o).strip()[:100] for o in a.get("options") or [] if str(o).strip()]
    if not q or len(q) > 300 or not 2 <= len(opts) <= 12:
        raise ToolError("Нужен вопрос до 300 символов и 2–12 вариантов.")
    g, t = await resolve(ctx, a.get("group"), a.get("topic"))
    ctx.house.add_draft(ctx.request, "poll", {"chat_id": g["id"], "topic_id": t["id"], "where": f"{g['title']} › {t['title']}",
                                              "question": q, "options": opts, "anonymous": bool(a.get("anonymous")),
                                              "multiple": bool(a.get("multiple"))}, ctx.requester["id"])
    return f"Черновик опроса для «{g['title']} › {t['title']}» готов — автор запроса отправит его кнопкой."


async def find_emoji(ctx: Ctx, a: dict) -> str:
    query = str(a.get("query") or "").strip()
    if not query:
        raise ToolError("Нужно слово для поиска.")
    found = await ctx.portal.find_emoji(query)
    if not found:
        return "Ничего не нашлось — попробуйте другое слово (по-русски, например «склад», «деньги», «праздник»)."
    return "\n".join(f"{e['emoji']} — {e['name']}" for e in found)


VS16 = chr(0xFE0F)   # вариант вида эмодзи


async def check_icon(ctx: Ctx, icon) -> str | None:
    """Иконка топика или группы — только эмодзи из набора портала (его видят все одинаково, как на iPhone)."""
    icon = str(icon or "").strip()
    if not icon:
        return None
    found = await ctx.portal.find_emoji(icon)   # само эмодзи сервер находит точно
    if not found or found[0]["emoji"].replace(VS16, "") != icon.replace(VS16, ""):
        raise ToolError(f"«{icon}» нет в наборе эмодзи портала. Найдите подходящее через find_emoji.")
    return found[0]["emoji"]


async def draft_group(ctx: Ctx, a: dict) -> str:
    title, level = str(a.get("title") or "").strip(), int(a.get("level") or 1)
    if not title or level not in (1, 2):
        raise ToolError("Нужны название и уровень 1 или 2.")
    icon = await check_icon(ctx, a.get("icon"))
    ctx.house.add_draft(ctx.request, "group", {"title": title, "level": level, "icon": icon, "where": "новая группа"},
                        ctx.requester["id"])
    return f"Черновик новой группы «{title}» (уровень {level}) готов — владелец подтвердит кнопкой."


async def draft_topic(ctx: Ctx, a: dict) -> str:
    title = str(a.get("title") or "").strip()
    if not title:
        raise ToolError("Нужно название топика.")
    g, _ = await resolve(ctx, a.get("group"), need_topic=False)
    rules = {k: a.get(k) or ([] if k.endswith("tags") else False) for k in ("write_tags", "inbox_tags", "loud")}
    rules["icon"] = await check_icon(ctx, a.get("icon"))
    ctx.house.add_draft(ctx.request, "topic", {"chat_id": g["id"], "title": title, "where": g["title"], **rules},
                        ctx.requester["id"])
    return f"Черновик топика «{title}» в «{g['title']}» готов — администратор подтвердит кнопкой."


# --- реестр -------------------------------------------------------------------------------------

Tool = tuple[Callable[[Ctx, dict], Awaitable[str]], str, dict]
S = {"type": "string"}
GROUP = {"type": "string", "description": "группа: название или номер"}
TOPIC = {"type": "string", "description": "топик: название или номер"}
ICON = {"type": "string", "description": "эмодзи-иконка из find_emoji, необязательно"}


def obj(req: list[str], **props) -> dict:
    return {"type": "object", "required": req, "properties": props}


BASE: dict[str, Tool] = {
    "list_topics": (list_topics, "Группы и топики, которые ты видишь, с их правилами.", obj([])),
    "read_messages": (read_messages, "Последние сообщения группы или её топика.",
                      obj(["group"], group=GROUP, topic=TOPIC, limit={"type": "integer"})),
    "search_messages": (search_messages, "Поиск сообщений по словам во всех доступных группах.",
                        obj(["query"], query=S, limit={"type": "integer"})),
    "list_employees": (list_employees, "Сотрудники: ФИО, отдел, теги.", obj([])),
    "search_files": (search_files, "Поиск по файлам из чатов (имя и текст документов).", obj(["query"], query=S)),
    "read_file": (read_file, "Текст файла по номеру из search_files.", obj(["file_id"], file_id={"type": "integer"})),
    "remember": (remember, "Сохранить полезный факт в память отдела сотрудника (не личное, не пароли).",
                 obj(["note"], note=S)),
    "forget": (forget, "Удалить заметку из памяти отдела по номеру.", obj(["number"], number={"type": "integer"})),
    "remember_person": (remember_person, "Запомнить устойчивый факт о сотруднике: как его называют («Бечина», «Ира»), "
                        "роль, чем занимается, когда бывает. Не личное и не оценки.",
                        obj(["person", "note"], person={"type": "string", "description": "имя или id"}, note=S)),
    "recall_person": (recall_person, "Что ты знаешь о сотруднике (заметки).", obj(["person"], person=S)),
    "forget_person_note": (forget_person_note, "Удалить устаревшую заметку о сотруднике по номеру из recall_person.",
                           obj(["person", "number"], person=S, number={"type": "integer"})),
    "read_digest": (read_digest, "Сводки по топикам за последние дни (что решили, кто за что взялся, что открыто). "
                    "Смотри сначала сюда, потом — в переписку за подробностями.",
                    obj([], group=GROUP, topic=TOPIC, days={"type": "integer"})),
    "make_document": (make_document, "Сделать документ и прислать файлом в этот чат: таблица (xlsx), документ "
                      "(docx) или PDF. Списки, отчёты, сводки — когда просят «файлом», «документом», «таблицей», "
                      "«в Excel/Word/PDF». table — строки таблицы, первая строка — шапка; paragraphs — абзацы текста.",
                      obj(["format"], format={"type": "string", "enum": ["xlsx", "docx", "pdf"]}, title=S,
                          filename={"type": "string", "description": "имя файла без расширения"},
                          paragraphs={"type": "array", "items": S},
                          table={"type": "array", "items": {"type": "array", "items": S}},
                          caption={"type": "string", "description": "подпись к файлу (необязательно)"})),
    "search_archive": (search_archive, "Архив сводок по топикам за всё время (старше недели — только здесь): что "
                       "обсуждали, решали, кто за что брался. Поиск по словам.", obj(["query"], query=S)),
    "read_skill": (read_skill, "Прочитать навык (инструкцию) по имени.", obj(["name"], name=S)),
    "list_events": (list_events, "Календарь групп: события (собрания, сроки, праздники) с датой, временем и для кого.",
                    obj([], days={"type": "integer", "description": "на сколько дней вперёд, по умолчанию 60"})),
    "add_event": (draft_event, "Добавить событие в календарь группы — сразу, от имени автора запроса "
                    "(под ответом будет «Отменить»). Время — местное.",
                    obj(["title", "starts_at"], title=S, group=GROUP,
                        starts_at={"type": "string", "description": "ГГГГ-ММ-ДД ЧЧ:ММ, или ГГГГ-ММ-ДД на весь день"},
                        ends_at={"type": "string", "description": "ГГГГ-ММ-ДД ЧЧ:ММ, необязательно"},
                        all_day={"type": "boolean"}, notes=S,
                        tags={"type": "array", "items": S,
                              "description": "для кого (теги); пусто — для всех (только администратор). "
                                             "Обычному сотруднику — его отдел"})),
    "message_colleague": (draft_message, "Написать коллеге в личный чат — отправляется сразу, от имени автора запроса "
                      "с пометкой «через» тебя; под ответом будет «Отменить». Текст — его словами, коротко, без приветствий и подписи. "
                      "Сам ты личные чаты не читаешь.",
                      obj(["to", "text", "basis"], to={"type": "string", "description": "кому: ФИО или имя и фамилия"}, text=S,
                          basis={"type": "string", "description": "повод: на каком факте основано сообщение — коротко, "
                                 "словами источника, без имени автора (до 150 знаков), например «Фанеру привезут к 14:30». Покажется "
                                 "получателю серой строкой со ссылкой на источник"},
                          basis_message_id={"type": "integer", "description": "id сообщения в группе, откуда факт "
                                            "(если нашёл его через read_messages/search_messages)"})),
    "set_reminder": (set_reminder, "Поставить напоминание автору запроса: в срок оно придёт ему в чат с тобой (с push). "
                     "Время — местное.",
                     obj(["text", "at"], text=S,
                         at={"type": "string", "description": "ГГГГ-ММ-ДД ЧЧ:ММ (или ГГГГ-ММ-ДД — тогда в 9:00)"})),
    "offer_reminder": (offer_reminder, "Сообщение в группе — поручение коллеге «на потом» (когда появится, к сроку): "
                       "предложить автору поставить напоминание этим людям. Видит только автор, соглашается кнопкой.",
                       obj(["to", "text"],
                           to={"type": "array", "items": S, "description": "кому: имена или id из list_employees"},
                           text={"type": "string", "description": "что сделать — коротко, словами автора, без приветствий"},
                           any_of={"type": "boolean", "description": "«Ире или Бечиной» — хватит одного, кто появится первым"},
                           at={"type": "string", "description": "online — когда появится в портале (по умолчанию); "
                                                                "или ГГГГ-ММ-ДД ЧЧ:ММ"},
                           question=S)),
    "cancel_linked_reminder": (cancel_linked_reminder, "Снять напоминание из этого разговора, если по смыслу оно "
                               "больше не нужно. Автор получит строчку с причиной и кнопкой «Вернуть».",
                               obj(["id", "reason"], id={"type": "integer"}, reason=S)),
    "change_linked_reminder": (change_linked_reminder, "Поменять напоминание из этого разговора (текст, время или "
                               "«когда появится»), если по смыслу так решили.",
                               obj(["id", "reason"], id={"type": "integer"}, reason=S, text=S,
                                   at={"type": "string", "description": "online или ГГГГ-ММ-ДД ЧЧ:ММ"})),
    "list_reminders": (list_reminders, "Напоминания автора запроса, которые ещё не пришли.", obj([])),
    "cancel_reminder": (cancel_reminder, "Удалить напоминание по номеру из list_reminders.",
                        obj(["number"], number={"type": "integer"})),
    "find_emoji": (find_emoji, "Найти эмодзи из набора портала (как на iPhone) по слову по-русски: «склад», «деньги», "
                   "«праздник». Иконки топиков и групп — только из этого набора.", obj(["query"], query=S)),
}
DOCS: dict[str, Tool] = {
    "docs_search": (docs_search, "Поиск в документах компании (подключённые хранилища).",
                    obj(["query"], query=S, source={"type": "string", "description": "источник, необязательно"})),
    "docs_read": (docs_read, "Прочитать документ компании.", obj(["source", "id"], source=S, id=S)),
}
PUBLISH: dict[str, Tool] = {
    "draft_post": (draft_post, "Черновик поста в топик (не отправляет — автор подтвердит кнопкой).",
                   obj(["group", "topic", "text"], group=GROUP, topic=TOPIC, text=S)),
    "draft_poll": (draft_poll, "Черновик опроса в топик (не отправляет — автор подтвердит кнопкой).",
                   obj(["group", "topic", "question", "options"], group=GROUP, topic=TOPIC, question=S,
                       options={"type": "array", "items": S}, anonymous={"type": "boolean"}, multiple={"type": "boolean"})),
    "save_skill": (save_skill, "Создать или обновить навык (инструкцию) для всех сотрудников.",
                   obj(["name", "description", "content"], name=S, description=S, content=S)),
    "delete_skill": (delete_skill, "Удалить навык.", obj(["name"], name=S)),
}
STRUCTURE: dict[str, Tool] = {
    "draft_group": (draft_group, "Черновик новой группы (создаёт владелец кнопкой).",
                    obj(["title", "level"], title=S, level={"type": "integer", "description": "1 или 2"}, icon=ICON)),
    "draft_topic": (draft_topic, "Черновик нового топика в группе (создаёт администратор кнопкой).",
                    obj(["group", "title"], group=GROUP, title=S, icon=ICON, write_tags={"type": "array", "items": S},
                        inbox_tags={"type": "array", "items": S}, loud={"type": "boolean"})),
}


def tools_for(ctx: Ctx) -> dict[str, Tool]:
    out = dict(BASE)
    if ctx.connectors:
        out |= DOCS
    if ctx.can_publish:
        out |= PUBLISH
    if ctx.can_structure:
        out |= STRUCTURE
    return out


async def call(ctx: Ctx, name: str, args: dict) -> tuple[str, bool]:
    tool = tools_for(ctx).get(name)
    if tool is None:
        return f"Нет инструмента «{name}».", True
    try:
        return await tool[0](ctx, args or {}), False
    except ToolError as e:
        return str(e), True
    except PortalError as e:
        return f"Портал отказал: {e.detail}", True
    except Exception as e:  # noqa: BLE001 — ошибку видит модель, помощник не падает
        return f"Ошибка: {e}", True
