"""Очередь задач ИИ помощников и правила их доступа по уровню.

Помощник уровня L получает:
  task   — сообщения в своём чате с сотрудником и в топике-«помощнике» групп уровня L;
  hint   — вопрос коллеги в обычном топике группы уровня L: помощник может тихо подсказать
           (подсказка видна маленьким окошком под вопросом и не мешает коллегам ответить);
  button — нажатия кнопок под своими сообщениями;
  file   — новые файлы из групп своего уровня, чтобы сложить их в свой «домик»:
           уровень 1 — группы первого уровня (кроме топиков приёма документов);
           уровень 2 — группы второго уровня и топики приёма документов.
Личные чаты сотрудников помощникам не видны никогда.
"""

import asyncio
import re
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import chats as C
from .media import attachment_payload
from .models import AssistantTask, Attachment, Chat, Message, Topic, User, now

RETRY_AFTER = timedelta(minutes=10)   # задача, взятая и не закрытая, выдаётся снова
_wakeup: dict[int, asyncio.Event] = defaultdict(asyncio.Event)


# --- правила доступа --------------------------------------------------------------------

def chat_level(chat: Chat) -> int | None:
    if chat.kind == "assistant":
        return chat.level   # уровень помощника, который сейчас отвечает в чате
    if chat.kind == "group":
        return chat.level
    return None   # личные и служебные чаты помощникам недоступны


def group_readable(level: int, chat: Chat, topic: Topic | None) -> bool:
    """Помощник читает группы до своего уровня; приём документов — только второй уровень."""
    if chat.kind != "group" or chat.level > level:
        return False
    return not (topic is not None and topic.inbox_tags and level < 2)


def own_assistant_chat(level: int, chat: Chat) -> bool:
    return chat.kind == "assistant" and chat_level(chat) == level


def task_level(chat: Chat, topic: Topic | None) -> int | None:
    if chat.kind == "assistant":
        return chat_level(chat)
    if chat.kind == "group" and topic is not None and topic.assistant:
        return chat.level
    return None


QUESTION = re.compile(r"\?\s*$|\?\s|^(кто|что|где|когда|как|какой|какая|какие|сколько|почему|зачем|есть ли|можно ли)\b",
                      re.IGNORECASE)


def is_question(text: str) -> bool:
    text = (text or "").strip()
    return len(text) >= 8 and bool(QUESTION.search(text))


def _name_pattern(name: str) -> re.Pattern | None:
    """Имя помощника из настроек компании («Кот ИИ»): полностью или первым словом — «Кот», «Коту», «@Кот»,
    но не «который», «котировки»."""
    words = (name or "").split()
    if not words:
        return None
    full = r"\s+".join(re.escape(w) for w in words)
    first = re.escape(words[0])
    return re.compile(rf"(?<![\w])@?(?:{full}|{first}(?:а|у|ом|е|ик|ика|ику)?)(?![\w])", re.IGNORECASE)


def calls_kot(text: str) -> bool:
    """В сообщении написали имя помощника."""
    from .company import company
    pats = [_name_pattern(a.name) for a in company.assistants.values()]
    return any(p and p.search(text or "") for p in pats)


# Похоже на поручение коллеге «на потом» — только подсказка помощнику (флаг task_like), решает он сам.
TASK = re.compile(r"попрос|поруч|передай|передайте|скажи|скажите|напомн|пусть\s|нужно|надо\s|сделай|сделайте|"
                  r"подготов|проверь|проверьте|найди|найдите|почист|когда\s+(появ|прид|верн|будет|освобод)|"
                  r"до\s+(завтра|пятниц|понедельн|вечера|обеда|конца)", re.IGNORECASE)


def looks_like_task(text: str) -> bool:
    text = (text or "").strip()
    return len(text) >= 20 and bool(TASK.search(text))


def hint_level(chat: Chat, topic: Topic | None, msg: Message) -> int | None:
    """Вопрос в обычном топике группы, поручение коллеге или сообщение, где позвали Кота, — помощник уровня
    группы может подсказать (или предложить автору напоминание). Не в топике-помощнике (там он отвечает
    полностью) и не в приёме документов (это личное)."""
    if chat.kind != "group" or topic is None or topic.assistant or topic.inbox_tags or msg.kind != "text":
        return None
    # каждое содержательное сообщение: что это — вопрос, поручение или болтовня, решает сам помощник по смыслу
    # (совсем короткие «ок», «спасибо», «👍» — не повод)
    t = (msg.text or "").strip()
    return chat.level if len(t) >= 12 or calls_kot(t) else None


async def kot_nearby(session: AsyncSession, chat: Chat, topic: Topic, msg: Message) -> bool:
    """Помощник только что участвовал в разговоре (ответ или подсказка среди последних сообщений топика) —
    тогда даже короткое «да, документом» может быть уточнением для него: пусть решит сам."""
    rows = (await session.scalars(select(Message).where(
        Message.chat_id == chat.id, Message.topic_id == topic.id, Message.id < msg.id, Message.deleted_at.is_(None),
        Message.created_at >= now() - timedelta(hours=2)).order_by(Message.id.desc()).limit(6))).all()
    for m in rows:
        if (m.extra or {}).get("hint"):
            return True
        if m.sender_id:
            u = await session.get(User, m.sender_id)
            if u is not None and u.assistant_level is not None:
                return True
    return False


async def watched(session: AsyncSession, chat: Chat, topic: Topic | None, msg: Message) -> list:
    """Открытые напоминания, выросшие из разговора в этом топике (кроме самого исходного сообщения):
    новое сообщение здесь помощник прочитает и сам решит, не снять ли их или не поменять."""
    from .models import Reminder
    if chat.kind != "group" or topic is None:
        return []
    return list((await session.scalars(select(Reminder).where(
        Reminder.source_chat_id == chat.id, Reminder.source_topic_id == topic.id,
        Reminder.source_message_id != msg.id, Reminder.sent_at.is_(None), Reminder.cancelled_at.is_(None)))).all())


def file_level(chat: Chat, topic: Topic | None) -> int | None:
    if chat.kind != "group":
        return None
    return 2 if chat.level >= 2 or (topic is not None and topic.inbox_tags) else 1


# --- очередь ------------------------------------------------------------------------------

async def enqueue(session: AsyncSession, level: int, kind: str, payload: dict) -> AssistantTask:
    task = AssistantTask(level=level, kind=kind, payload=payload)
    session.add(task)
    await session.commit()
    _wakeup[level].set()
    return task


async def on_message(session: AsyncSession, msg: Message, chat: Chat, topic: Topic | None) -> None:
    """Обработчик новых сообщений: задачи помощнику и файлы для его домика."""
    if msg.sender_id is None or msg.kind == "service":
        return
    sender = await session.get(User, msg.sender_id)
    if sender is None or sender.assistant_level is not None:
        return
    level = task_level(chat, topic)
    if level is not None and await C.assistant_user(session, level) is not None:
        await enqueue(session, level, "task", {"message_id": msg.id})
    hlevel = hint_level(chat, topic, msg)
    if (hlevel is None and chat.kind == "group" and topic is not None and not topic.assistant and not topic.inbox_tags
            and msg.kind == "text" and (msg.text or "").strip() and await kot_nearby(session, chat, topic, msg)):
        hlevel = chat.level   # короткое уточнение сразу после ответа помощника
    if hlevel is not None and await C.assistant_user(session, hlevel) is not None:
        await enqueue(session, hlevel, "hint", {"message_id": msg.id})
    if chat.kind == "group" and await watched(session, chat, topic, msg)             and await C.assistant_user(session, chat.level) is not None:
        await enqueue(session, chat.level, "watch", {"message_id": msg.id})
    flevel = file_level(chat, topic)
    if flevel is not None:
        atts = (await session.scalars(select(Attachment.id).where(Attachment.message_id == msg.id))).all()
        for att_id in atts:
            await enqueue(session, flevel, "file", {"attachment_id": att_id})


C.message_hooks.append(on_message)


last_poll: dict[int, float] = {}   # уровень -> когда помощник последний раз забирал задачи


def connected(level: int) -> bool:
    """Помощник уровня на связи (забирал задачи в последние две минуты)."""
    t = last_poll.get(level)
    return t is not None and asyncio.get_running_loop().time() - t < 120


async def take(session: AsyncSession, level: int, timeout: float) -> list[AssistantTask]:
    """Новые задачи уровня; если их нет — ждём до timeout секунд (long polling)."""
    loop = asyncio.get_running_loop()
    last_poll[level] = loop.time()
    deadline = loop.time() + max(0.0, min(timeout, 55))
    while True:
        _wakeup[level].clear()
        stale = now() - RETRY_AFTER
        rows = (await session.scalars(
            select(AssistantTask).where(
                AssistantTask.level == level,
                or_(AssistantTask.status == "new",
                    (AssistantTask.status == "taken") & (AssistantTask.taken_at < stale)))
            .order_by(AssistantTask.id).limit(20))).all()
        remaining = deadline - loop.time()
        if rows or remaining <= 0:
            break
        try:
            await asyncio.wait_for(_wakeup[level].wait(), remaining)
        except TimeoutError:
            pass
        session.expire_all()
    for t in rows:
        t.status, t.taken_at = "taken", now()
    await session.commit()
    return list(rows)


# --- что получает помощник ------------------------------------------------------------------

def person(u: User) -> dict:
    return {"id": u.id, "name": u.full_name, "first_name": u.first_name, "department": u.department,
            "tags": u.tags, "level": u.level, "role": u.role}


def place(chat: Chat, topic: Topic | None) -> dict:
    return {"chat": {"id": chat.id, "kind": chat.kind, "title": chat.title, "level": chat.level},
            "topic": {"id": topic.id, "title": topic.title, "inbox": bool(topic.inbox_tags),
                      "assistant": topic.assistant} if topic else None}


RECENT_COUNT = 15             # сколько последних сообщений разговора видит помощник
RECENT_AGE = timedelta(days=2)
RECENT_CHARS = 4000
RECENT_TEXT = 500


async def recent(session: AsyncSession, msg: Message, chat: Chat, topic: Topic | None) -> list[dict]:
    """Дословный хвост разговора до сообщения: тот же топик (или личный чат с помощником), не старше двух суток,
    старые сверху. Подсказки и предложения помощника под сообщениями — отдельными репликами (hint/offer).
    Доступ — тот же, что у самого сообщения: помощник получает задачу только там, где ему можно читать."""
    q = select(Message).where(Message.chat_id == chat.id, Message.id < msg.id, Message.deleted_at.is_(None),
                              Message.kind != "service", Message.created_at >= now() - RECENT_AGE)
    q = q.where(Message.topic_id == topic.id) if topic is not None else q.where(Message.topic_id.is_(None))
    rows = (await session.scalars(q.order_by(Message.id.desc()).limit(RECENT_COUNT))).all()
    names: dict[int, User | None] = {}
    out, total = [], 0
    for m in rows:   # от новых к старым — чтобы при лимите знаков оставить свежее
        if m.sender_id not in names:
            names[m.sender_id] = await session.get(User, m.sender_id) if m.sender_id else None
        u = names[m.sender_id]
        extra = m.extra or {}
        item = {"id": m.id, "who": u.full_name if u else "", "kot": bool(u and u.assistant_level is not None),
                "at": m.created_at.isoformat() if m.created_at else "", "reply_to": m.reply_to_id,
                "text": (m.text or ("(вложение)" if m.kind == "media" else ""))[:RECENT_TEXT]}
        if isinstance(extra.get("hint"), dict) and extra["hint"].get("text"):
            item["hint"] = str(extra["hint"]["text"])[:RECENT_TEXT]
        if isinstance(extra.get("offer"), dict) and extra["offer"].get("question"):
            item["offer"] = str(extra["offer"]["question"])[:200]
        total += len(item["text"]) + len(item.get("hint", "")) + 60
        if out and total > RECENT_CHARS:
            break
        out.append(item)
    return out[::-1]


async def task_payload(session: AsyncSession, task: AssistantTask) -> dict | None:
    """Полные данные задачи. None — задача устарела (сообщение удалено)."""
    p = task.payload
    if task.kind in ("task", "button", "hint", "watch"):
        msg = await session.get(Message, p["message_id"])
        if msg is None or msg.deleted_at is not None:
            return None
        chat = await session.get(Chat, msg.chat_id)
        topic = await session.get(Topic, msg.topic_id) if msg.topic_id else None
        who = await session.get(User, p.get("user_id") or msg.sender_id)
        if chat is None or who is None:
            return None
        out = {"id": task.id, "kind": task.kind, **place(chat, topic), "requester": person(who),
               "message": (await C.messages_payload(session, [msg]))[0]}
        if task.kind in ("task", "hint", "watch"):
            out["recent"] = await recent(session, msg, chat, topic)
        if task.kind == "button":
            out["data"] = p.get("data", "")
        if task.kind == "hint":
            out["called"] = calls_kot(msg.text)   # Кота позвали — он отвечает, а не только подсказывает факты
            out["task_like"] = looks_like_task(msg.text)
        if task.kind == "watch":
            from . import reminders as R
            out["reminders"] = await R.payloads(session, await watched(session, chat, topic, msg))
            if not out["reminders"]:
                return None   # пока ждали, всё уже сработало или снято
        return out
    if task.kind == "file":
        att = await session.get(Attachment, p["attachment_id"])
        msg = await session.get(Message, att.message_id) if att and att.message_id else None
        if msg is None or msg.deleted_at is not None:
            return None
        chat = await session.get(Chat, msg.chat_id)
        topic = await session.get(Topic, msg.topic_id) if msg.topic_id else None
        sender = await session.get(User, msg.sender_id) if msg.sender_id else None
        return {"id": task.id, "kind": "file", **place(chat, topic), "attachment": attachment_payload(att),
                "message": {"id": msg.id, "text": msg.text, "created_at": msg.created_at,
                            "sender": sender.full_name if sender else ""}}
    return None
