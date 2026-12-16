"""API для ИИ помощников. Каждый помощник входит своим токеном (ASSISTANT_TOKEN_1 / _2),
и сервер на каждом запросе проверяет его уровень: помощник первого уровня физически не получит
группы второго уровня, топики приёма документов и файлы из них. Личные чаты сотрудников
недоступны обоим помощникам."""

import hmac
from datetime import datetime
from dataclasses import dataclass

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import assistant as A
from .. import chats as C
from .. import emoji
from .. import tags
from ..company import company
from ..db import get_session
from ..hub import hub
from ..models import AssistantTask, Attachment, Chat, Message, Topic, User, now
from ..settings import settings
from ..storage import storage

router = APIRouter(prefix="/api/worker", tags=["worker"])


@dataclass
class Worker:
    level: int
    user: User


async def worker(request: Request, session: AsyncSession = Depends(get_session)) -> Worker:
    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    for level, expected in settings.assistant_tokens.items():
        if token and hmac.compare_digest(token, expected):
            user = await C.assistant_user(session, level)
            if user is None:
                break
            return Worker(level, user)
    raise HTTPException(401, "bad assistant token")


# --- задачи ---------------------------------------------------------------------------------

@router.get("/tasks")
async def tasks(timeout: float = 25, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> list:
    out = []
    for t in await A.take(session, w.level, timeout):
        payload = await A.task_payload(session, t)
        if payload is None:
            t.status = "done"
        else:
            out.append(payload)
    await session.commit()
    return out


@router.post("/tasks/{task_id}/done")
async def task_done(task_id: int, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    t = await session.get(AssistantTask, task_id)
    if t is None or t.level != w.level:
        raise HTTPException(404, "Нет такой задачи")
    t.status = "done"
    await session.commit()
    return {"ok": True}


@router.get("/info")
async def info(w: Worker = Depends(worker)) -> dict:
    a = company.assistants.get(w.level)
    return {"level": w.level, "company": company.name, "name": a.name if a else w.user.first_name,
            "emoji": a.emoji if a else "", "departments": tags.departments(),
            "special_tags": tags.special(), "assistant_user_id": w.user.id}


# --- чтение групп -----------------------------------------------------------------------------

async def readable(session: AsyncSession, w: Worker, chat_id: int, topic_id: int | None) -> tuple[Chat, Topic | None]:
    chat = await session.get(Chat, chat_id)
    topic = await session.get(Topic, topic_id) if topic_id else None
    if chat is None or (topic is not None and topic.chat_id != chat.id) or not A.group_readable(w.level, chat, topic):
        raise HTTPException(404, "Нет такой группы или топика")
    return chat, topic


async def allowed_topics(session: AsyncSession, w: Worker) -> list[tuple[Chat, Topic]]:
    rows = (await session.execute(select(Chat, Topic).join(Topic, Topic.chat_id == Chat.id)
                                  .where(Chat.kind == "group").order_by(Chat.level, Chat.position, Topic.position))).all()
    return [(c, t) for c, t in rows if A.group_readable(w.level, c, t)]


@router.get("/topics")
async def topics(w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> list:
    groups: dict[int, dict] = {}
    for c, t in await allowed_topics(session, w):
        g = groups.setdefault(c.id, {"id": c.id, "title": c.title, "level": c.level, "topics": []})
        g["topics"].append(C.topic_payload(t))
    return list(groups.values())


def brief(m: Message, users: dict[int, User]) -> dict:
    u = users.get(m.sender_id)
    return {"id": m.id, "chat_id": m.chat_id, "topic_id": m.topic_id, "kind": m.kind, "text": m.text,
            "sender": u.full_name if u else "", "department": u.department if u else None,
            "reply_to_id": m.reply_to_id, "created_at": m.created_at}


async def briefs(session: AsyncSession, msgs) -> list[dict]:
    users = await C.names(session, {m.sender_id for m in msgs})
    atts: dict[int, list] = {}
    if msgs:
        for a in (await session.scalars(select(Attachment).where(Attachment.message_id.in_([m.id for m in msgs])))).all():
            atts.setdefault(a.message_id, []).append({"id": a.id, "kind": a.kind, "filename": a.filename})
    return [brief(m, users) | {"attachments": atts.get(m.id, [])} for m in msgs]


@router.get("/messages")
async def messages(chat_id: int, topic_id: int | None = None, limit: int = 50, before_id: int | None = None,
                   w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> list:
    chat, topic = await readable(session, w, chat_id, topic_id)
    conds = [Message.chat_id == chat.id, Message.deleted_at.is_(None)]
    if topic is not None:
        conds.append(Message.topic_id == topic.id)
    else:
        hidden = [t.id for c, t in await _all_topics(session, chat) if not A.group_readable(w.level, c, t)]
        if hidden:
            conds.append(Message.topic_id.not_in(hidden))
    if before_id:
        conds.append(Message.id < before_id)
    msgs = (await session.scalars(select(Message).where(and_(*conds)).order_by(Message.id.desc())
                                  .limit(max(1, min(limit, 200))))).all()
    return await briefs(session, list(reversed(msgs)))


async def _all_topics(session: AsyncSession, chat: Chat):
    return [(chat, t) for t in (await session.scalars(select(Topic).where(Topic.chat_id == chat.id))).all()]


@router.get("/search")
async def search(q: str, limit: int = 30, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> list:
    q = " ".join(q.split())
    if len(q) < 2:
        return []
    allowed = await allowed_topics(session, w)
    topic_ids = [t.id for _, t in allowed]
    if not topic_ids:
        return []
    conds = [Message.topic_id.in_(topic_ids), Message.deleted_at.is_(None), Message.kind != "service"]
    if session.bind.dialect.name == "postgresql":
        from sqlalchemy import func
        conds.append(func.to_tsvector("russian", Message.text).op("@@")(func.plainto_tsquery("russian", q)))
    else:
        conds.append(Message.text.contains(q))
    msgs = (await session.scalars(select(Message).where(and_(*conds)).order_by(Message.id.desc())
                                  .limit(max(1, min(limit, 100))))).all()
    return await briefs(session, list(msgs))


@router.get("/employees")
async def employees(w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> list:
    rows = (await session.scalars(select(User).where(User.assistant_level.is_(None), User.blocked.is_(False))
                                  .order_by(User.department, User.last_name))).all()
    return [{"id": u.id, "name": u.full_name, "department": u.department, "tags": u.tags,
             **({"level": u.level, "role": u.role, "phone": u.phone} if w.level >= 2 else {})} for u in rows]


# --- файлы ------------------------------------------------------------------------------------

@router.get("/files/{attachment_id}")
async def file(attachment_id: int, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> FileResponse:
    att = await session.get(Attachment, attachment_id)
    msg = await session.get(Message, att.message_id) if att and att.message_id else None
    if msg is None or msg.deleted_at is not None:
        raise HTTPException(404, "Нет такого файла")
    chat = await session.get(Chat, msg.chat_id)
    topic = await session.get(Topic, msg.topic_id) if msg.topic_id else None
    if att.level > w.level or not (A.group_readable(w.level, chat, topic) or A.own_assistant_chat(w.level, chat)):
        raise HTTPException(404, "Нет такого файла")   # в т. ч. файлы, присланные помощнику на втором уровне
    return FileResponse(storage.path(att.level, att.key), media_type=att.mime, filename=att.filename)


# --- действия -----------------------------------------------------------------------------------

async def writable(session: AsyncSession, w: Worker, chat_id: int, topic_id: int | None) -> tuple[Chat, Topic | None]:
    chat = await session.get(Chat, chat_id)
    if chat is None:
        raise HTTPException(404, "Нет такого чата")
    if A.own_assistant_chat(w.level, chat):
        return chat, None
    topic = await C.get_topic(session, chat, topic_id) if chat.kind == "group" else None
    if not A.group_readable(w.level, chat, topic):
        raise HTTPException(404, "Нет такого чата")
    return chat, topic


@router.post("/media")
async def post_media(file: UploadFile = File(...), chat_id: int = Form(...), topic_id: int | None = Form(None),
                     reply_to_id: int | None = Form(None), text: str = Form(""),
                     w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    """Помощник присылает файл (документ, который он сделал по просьбе) — туда же, где может писать."""
    from .. import media
    chat, topic = await writable(session, w, chat_id, topic_id)
    att = await media.accept(file, await C.storage_level(session, chat), w.user.id)
    try:
        msg = await C.send_message(session, w.user, chat, topic, text=text[:C.MAX_TEXT], kind="media",
                                   reply_to_id=reply_to_id, attachments=[att], check=False)
    except BaseException:
        storage.delete(att.level, att.key)
        raise
    return {"id": msg.id}


class Post(BaseModel):
    chat_id: int
    topic_id: int | None = None
    text: str = Field(..., min_length=1, max_length=C.MAX_TEXT)
    reply_to_id: int | None = None
    buttons: list[list[dict]] | None = None


def clean_buttons(buttons) -> list | None:
    if not buttons:
        return None
    out = []
    for row in buttons[:6]:
        r = [{k: str(v)[:200] for k, v in b.items() if k in ("text", "data", "url", "line")} for b in row[:4]
             if b.get("text") and (b.get("data") or str(b.get("url", "")).startswith("https://"))]
        if r:
            out.append(r)
    return out or None


@router.post("/messages")
async def post(form: Post, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    chat, topic = await writable(session, w, form.chat_id, form.topic_id)
    msg = await C.send_message(session, w.user, chat, topic, text=form.text, reply_to_id=form.reply_to_id,
                               buttons=clean_buttons(form.buttons), check=False)
    return {"id": msg.id}


class Patch(BaseModel):
    text: str | None = Field(None, max_length=C.MAX_TEXT)
    buttons: list[list[dict]] | None = None
    clear_buttons: bool = False


async def own(session: AsyncSession, w: Worker, message_id: int) -> tuple[Message, Chat, Topic | None]:
    msg = await session.get(Message, message_id)
    if msg is None or msg.deleted_at is not None:
        raise HTTPException(404, "Нет такого сообщения")
    chat = await session.get(Chat, msg.chat_id)
    topic = await session.get(Topic, msg.topic_id) if msg.topic_id else None
    return msg, chat, topic


@router.patch("/messages/{message_id}")
async def patch(message_id: int, form: Patch, w: Worker = Depends(worker),
                session: AsyncSession = Depends(get_session)) -> dict:
    msg, chat, topic = await own(session, w, message_id)
    if msg.sender_id != w.user.id:
        raise HTTPException(403, "Можно менять только свои сообщения")
    if form.text is not None and form.text.strip():
        if form.text.strip() != msg.text:
            msg.text = form.text.strip()
    if form.clear_buttons:
        msg.buttons = None
    elif form.buttons is not None:
        msg.buttons = clean_buttons(form.buttons)
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_updated")
    return {"ok": True}


@router.delete("/messages/{message_id}")
async def delete(message_id: int, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    """Свои сообщения и задачи, адресованные этому помощнику (кнопка «Не полезно»)."""
    msg, chat, topic = await own(session, w, message_id)
    addressed = A.task_level(chat, topic) == w.level
    if msg.sender_id != w.user.id and not addressed:
        raise HTTPException(403, "Это сообщение удалить нельзя")
    msg.deleted_at = now()
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_deleted")
    return {"ok": True}


class HintForm(BaseModel):
    message_id: int
    text: str = Field(..., min_length=1, max_length=600)


@router.post("/hints")
async def hint(form: HintForm, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    """Подсказка к вопросу коллеги: не отдельное сообщение, а маленькое окошко под вопросом."""
    msg, chat, topic = await own(session, w, form.message_id)
    if A.hint_level(chat, topic, msg) != w.level:
        raise HTTPException(404, "Нет такого вопроса")
    msg.extra = {**(msg.extra or {}), "hint": {"text": form.text.strip(), "by": w.user.full_name,
                                               "level": w.level}}
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_updated")
    return {"ok": True}


class PollForm(BaseModel):
    chat_id: int
    topic_id: int | None = None
    question: str = Field(..., min_length=1, max_length=300)
    options: list[str] = Field(..., min_length=2, max_length=12)
    anonymous: bool = False
    multiple: bool = False


@router.post("/polls")
async def poll(form: PollForm, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    chat, topic = await writable(session, w, form.chat_id, form.topic_id)
    msg = await C.send_message(session, w.user, chat, topic, kind="poll", text=form.question.strip(), check=False,
                               extra={"options": [o.strip()[:100] for o in form.options if o.strip()],
                                      "anonymous": form.anonymous, "multiple": form.multiple, "closed": False})
    return {"id": msg.id}


class Typing(BaseModel):
    chat_id: int
    topic_id: int | None = None


@router.post("/typing")
async def typing(form: Typing, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    chat, topic = await writable(session, w, form.chat_id, form.topic_id)
    members = [uid for uid in await C.chat_member_ids(session, chat.id) if uid != w.user.id]
    await hub.to_users(members, {"type": "typing", "chat_id": chat.id, "topic_id": topic.id if topic else None,
                                 "user": {"id": w.user.id, "name": w.user.full_name}})
    return {"ok": True}


# --- структура: только второй уровень и только по просьбе администратора -------------------------

async def admin_requester(session: AsyncSession, w: Worker, requester_id: int, owner: bool = False) -> User:
    if w.level < 2:
        raise HTTPException(403, "Только помощник второго уровня")
    u = await session.get(User, requester_id)
    if u is None or u.blocked or not u.is_admin or (owner and u.role != "owner"):
        raise HTTPException(403, "Это может сделать только администратор" if not owner else "Только владелец")
    return u


class GroupForm(BaseModel):
    requester_id: int
    title: str
    level: int = Field(1, ge=1, le=2)
    icon: str | None = None


@router.post("/groups")
async def new_group(form: GroupForm, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    await admin_requester(session, w, form.requester_id, owner=True)
    chat = await C.create_group(session, form.title, form.level)
    if form.icon:
        chat = await C.update_group(session, chat, icon=form.icon)
    return {"id": chat.id, "title": chat.title, "level": chat.level, "icon": chat.icon}


@router.get("/events")
async def worker_events(user_id: int, days: int = 60, w: Worker = Depends(worker),
                        session: AsyncSession = Depends(get_session)) -> list[dict]:
    """Календарь глазами сотрудника, который спрашивает: группы его уровня (и уровня помощника);
    mine — события для всех и для его тегов. Ближайшие days дней и неделя назад."""
    from datetime import timedelta

    from .. import calendar as K
    who = await session.get(User, user_id)
    if who is None or who.blocked:
        raise HTTPException(404, "Нет такого сотрудника")
    out = []
    groups = select(Chat).where(Chat.kind == "group", Chat.level <= min(w.level, who.level))
    for chat in (await session.scalars(groups)).all():
        for e in await K.events(session, who, chat, now() - timedelta(days=7), now() + timedelta(days=max(1, min(days, 400)))):
            out.append({**K.payload(e, who), "group": chat.title})
    return sorted(out, key=lambda e: e["starts_at"])


@router.get("/emoji")
async def find_emoji(q: str, w: Worker = Depends(worker)) -> list[dict]:
    """Эмодзи из набора портала по слову (по-русски) — для иконок топиков и групп и для ответов."""
    return emoji.search(q, limit=15)


class TopicForm(BaseModel):
    requester_id: int
    chat_id: int
    title: str
    icon: str | None = None
    write_tags: list[str] = []
    inbox_tags: list[str] = []
    assistant: bool = False
    loud: bool = False


@router.post("/topics")
async def new_topic(form: TopicForm, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    await admin_requester(session, w, form.requester_id)
    chat = await session.get(Chat, form.chat_id)
    if chat is None or chat.kind != "group":
        raise HTTPException(404, "Нет такой группы")
    t = await C.create_topic(session, chat, form.title, write_tags=form.write_tags, inbox_tags=form.inbox_tags,
                             assistant=form.assistant, loud=form.loud, icon=form.icon)
    return C.topic_payload(t)


class EventForm(BaseModel):
    requester_id: int
    chat_id: int
    title: str = Field(..., min_length=1, max_length=200)
    starts_at: datetime
    ends_at: datetime | None = None
    all_day: bool = False
    notes: str | None = None
    tags: list[str] = []


@router.post("/events")
async def new_event(form: EventForm, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    """Событие в календаре группы от имени сотрудника, который попросил (и подтвердил кнопкой).
    Права — как у самого сотрудника: участник группы, свои теги; «для всех» и чужие теги — администратор."""
    from .. import calendar as K
    who = await session.get(User, form.requester_id)
    if who is None or who.blocked or who.assistant_level is not None:
        raise HTTPException(404, "Нет такого сотрудника")
    chat = await C.membership(session, who, form.chat_id)
    if chat.kind != "group" or chat.level > w.level:
        raise HTTPException(404, "Нет такой группы")
    ev = await K.create(session, who, chat, title=form.title, starts_at=form.starts_at, ends_at=form.ends_at,
                        all_day=form.all_day, notes=form.notes, tags=form.tags)
    return {"id": ev.id}


# --- от имени сотрудника: личное сообщение коллеге, напоминания ---------------------------------

async def requester(session: AsyncSession, user_id: int) -> User:
    who = await session.get(User, user_id)
    if who is None or who.blocked or who.assistant_level is not None:
        raise HTTPException(404, "Нет такого сотрудника")
    return who


class Basis(BaseModel):
    quote: str = Field("", max_length=300)     # факт словами источника
    message_id: int | None = None              # сообщение в группе, из которого факт


class DmForm(BaseModel):
    requester_id: int
    to_user_id: int
    text: str = Field(..., min_length=1, max_length=C.MAX_TEXT)
    basis: Basis | None = None


async def basis_payload(session: AsyncSession, w: Worker, who: User, other: User, basis: Basis | None) -> dict | None:
    """Повод сообщения «через Кота»: цитата и откуда — сообщение в группе (ссылка, только если получатель
    сам видит этот топик) или личное поручение отправителя."""
    if basis is None:
        return None
    quote = " ".join(basis.quote.split())[:200]
    if basis.message_id:
        msg = await session.get(Message, basis.message_id)
        chat = await session.get(Chat, msg.chat_id) if msg and msg.deleted_at is None else None
        topic = await session.get(Topic, msg.topic_id) if msg and msg.topic_id else None
        if chat is not None and A.group_readable(w.level, chat, topic):
            author = await session.get(User, msg.sender_id) if msg.sender_id else None
            place = f"{chat.title} › {topic.title}" if topic else chat.title
            if author and quote.lower().startswith(author.full_name.lower()):   # имя и так в источнике
                quote = quote[len(author.full_name):].lstrip(" :—-").strip()
                quote = quote[:1].upper() + quote[1:]
            out = {"quote": quote or (msg.text or "")[:150], "source": f"{author.full_name if author else ''}, {place}, "
                   f"{msg.created_at.astimezone():%d.%m}".strip(", ")}
            try:
                await C.membership(session, other, chat.id)
                if C.inbox_visible(other, topic, msg):
                    out["link"] = {"chat_id": chat.id, "topic_id": topic.id if topic else None, "message_id": msg.id}
            except HTTPException:
                pass   # получатель этот топик не видит — только цитата, без ссылки
            return out
    return {"quote": quote, "source": f"{who.full_name}, личное поручение"} if quote else None


@router.post("/dm")
async def send_dm(form: DmForm, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    """Сообщение коллеге в личный чат — от имени сотрудника, который попросил и подтвердил кнопкой.
    Помощник только отправляет: читать личные чаты он по-прежнему не может."""
    who = await requester(session, form.requester_id)
    other = await requester(session, form.to_user_id)
    if other.id == who.id:
        raise HTTPException(422, "Нельзя написать самому себе")
    chat = await C.dm_chat(session, who, other)
    await session.commit()
    # честно: у сообщения пометка «отправлено через помощника» — его текст подготовил ИИ
    via = {"name": w.user.full_name, "level": w.level}
    basis = await basis_payload(session, w, who, other, form.basis)
    if basis:
        via["basis"] = basis
    msg = await C.send_message(session, who, chat, None, text=form.text, extra={"via": via})
    return {"chat_id": chat.id, "id": msg.id}


class ReminderForm(BaseModel):
    requester_id: int
    text: str = Field(..., min_length=1, max_length=500)
    due_at: datetime


@router.post("/reminders")
async def new_reminder(form: ReminderForm, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    from .. import reminders as R
    r = await R.create(session, await requester(session, form.requester_id), form.text, form.due_at)
    return R.payload(r)


@router.get("/reminders")
async def list_reminders(user_id: int, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> list:
    from .. import reminders as R
    return await R.payloads(session, await R.pending(session, await requester(session, user_id)))


@router.delete("/reminders/{reminder_id}")
async def cancel_reminder(reminder_id: int, user_id: int, w: Worker = Depends(worker),
                          session: AsyncSession = Depends(get_session)) -> dict:
    from ..models import Reminder
    r = await session.get(Reminder, reminder_id)
    if r is None or user_id not in (r.user_id, r.author_id) or r.sent_at is not None:
        raise HTTPException(404, "Нет такого напоминания")
    await session.delete(r)
    await session.commit()
    return {"ok": True}


@router.delete("/dm/{message_id}")
async def undo_dm(message_id: int, requester_id: int, w: Worker = Depends(worker),
                  session: AsyncSession = Depends(get_session)) -> dict:
    """«Отменить» под ответом помощника: сообщение, отправленное через него, исчезает у обоих."""
    msg = await session.get(Message, message_id)
    chat = await session.get(Chat, msg.chat_id) if msg is not None else None
    if (msg is None or msg.deleted_at is not None or chat is None or chat.kind != "dm"
            or msg.sender_id != requester_id or not (msg.extra or {}).get("via")):
        raise HTTPException(404, "Нет такого сообщения")
    msg.deleted_at = now()
    await session.commit()
    await C.broadcast(session, chat, None, msg, "message_deleted")
    return {"ok": True}


@router.delete("/events/{event_id}")
async def undo_event(event_id: int, requester_id: int, w: Worker = Depends(worker),
                     session: AsyncSession = Depends(get_session)) -> dict:
    from .. import calendar as K
    from ..models import Event
    ev = await session.get(Event, event_id)
    who = await requester(session, requester_id)
    if ev is None or not K.can_edit(who, ev):
        raise HTTPException(404, "Нет такого события")
    await K.delete(session, ev)
    return {"ok": True}


# --- поручения из чата: предложение автору, слежение за разговором --------------------------------

class OfferForm(BaseModel):
    message_id: int
    question: str = Field(..., min_length=1, max_length=300)      # «Напомнить Ире или Бечиной, когда появятся?»
    text: str = Field(..., min_length=1, max_length=500)          # текст напоминания получателю
    target_ids: list[int] = Field(..., min_length=1, max_length=5)
    any_of: bool = False                                          # «или» — сработает у первого, у других снимется
    on_online: bool = True                                        # когда появится в портале; иначе — в срок due_at
    due_at: datetime | None = None


@router.post("/offers")
async def offer(form: OfferForm, w: Worker = Depends(worker), session: AsyncSession = Depends(get_session)) -> dict:
    """Помощник увидел в топике поручение коллеге «на потом» и предлагает автору напоминание.
    Предложение видит только автор сообщения; соглашается он сам — кнопкой."""
    msg, chat, topic = await own(session, w, form.message_id)
    if chat.kind != "group" or not A.group_readable(w.level, chat, topic) or msg.sender_id is None:
        raise HTTPException(404, "Нет такого сообщения")
    members = set(await C.chat_member_ids(session, chat.id))
    targets = []
    for uid in dict.fromkeys(form.target_ids):
        u = await session.get(User, uid)
        if u is None or u.blocked or u.assistant_level is not None or uid not in members:
            raise HTTPException(422, f"Сотрудник {uid} не участник этой группы")
        targets.append({"id": u.id, "name": u.full_name})
    if not form.on_online and (form.due_at is None or form.due_at.tzinfo is None):
        raise HTTPException(422, "Нужно время с часовым поясом или «когда появится»")
    msg.extra = {**(msg.extra or {}), "offer": {
        "for": msg.sender_id, "question": form.question.strip(), "text": form.text.strip(), "targets": targets,
        "any_of": form.any_of and len(targets) > 1, "on_online": form.on_online,
        "due_at": form.due_at.isoformat() if form.due_at else None, "status": "new",
        "by": w.user.full_name, "level": w.level}}
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_updated")
    return {"ok": True}


async def linked(session: AsyncSession, w: Worker, reminder_id: int):
    from ..models import Reminder
    r = await session.get(Reminder, reminder_id)
    chat = await session.get(Chat, r.source_chat_id) if r is not None and r.source_chat_id else None
    topic = await session.get(Topic, r.source_topic_id) if r is not None and r.source_topic_id else None
    if r is None or chat is None or not A.group_readable(w.level, chat, topic):
        raise HTTPException(404, "Нет такого напоминания")
    return r


class CancelForm(BaseModel):
    note: str = Field(..., min_length=1, max_length=300)   # почему снято — увидит автор


@router.post("/reminders/{reminder_id}/cancel")
async def cancel_linked(reminder_id: int, form: CancelForm, w: Worker = Depends(worker),
                        session: AsyncSession = Depends(get_session)) -> dict:
    """Помощник по разговору решил, что напоминание больше не нужно. Автору — строчка с «Вернуть»."""
    from .. import reminders as R
    await R.cancel(session, await linked(session, w, reminder_id), form.note)
    return {"ok": True}


class ChangeForm(BaseModel):
    text: str | None = Field(None, max_length=500)
    due_at: datetime | None = None
    on_online: bool | None = None
    note: str = Field(..., min_length=1, max_length=300)


@router.patch("/reminders/{reminder_id}")
async def change_linked(reminder_id: int, form: ChangeForm, w: Worker = Depends(worker),
                        session: AsyncSession = Depends(get_session)) -> dict:
    """Помощник по разговору поменял напоминание (время, текст). Автору — строчка об этом."""
    from .. import reminders as R
    r = await linked(session, w, reminder_id)
    if r.sent_at is not None or r.cancelled_at is not None:
        raise HTTPException(409, "Напоминание уже сработало или снято")
    if form.text and form.text.strip():
        r.text = " ".join(form.text.split())[:500]
    if form.on_online:
        r.on_online, r.due_at = True, (now() if hub.online(r.user_id) else R.WAITING)
    elif form.due_at is not None:
        if form.due_at.tzinfo is None or form.due_at <= now():
            raise HTTPException(422, "Нужно будущее время с часовым поясом")
        r.on_online, r.due_at = False, form.due_at
    await session.commit()
    await R.tell_author(session, r, f"✏️ Поменял напоминание: {form.note}")
    return {"ok": True}


class RestoreForm(BaseModel):
    requester_id: int


@router.post("/reminders/{reminder_id}/restore")
async def restore_reminder(reminder_id: int, form: RestoreForm, w: Worker = Depends(worker),
                           session: AsyncSession = Depends(get_session)) -> dict:
    from .. import reminders as R
    from ..models import Reminder
    r = await session.get(Reminder, reminder_id)
    if r is None:
        raise HTTPException(404, "Нет такого напоминания")
    await R.restore(session, r, await requester(session, form.requester_id))
    return {"ok": True}
