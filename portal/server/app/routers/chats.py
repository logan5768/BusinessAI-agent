"""Чаты, топики, сообщения, прочитано, справочник сотрудников, WebSocket."""

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .. import chats as C
from .. import push
from ..company import company
from ..db import Session, get_session
from ..deps import current_user
from ..hub import hub
from ..models import Chat, ChatMember, Device, Message, Topic, User, now
from ..security import COOKIE, hash_token

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["chats"])


# --- список чатов ----------------------------------------------------------------------

async def chat_title(session: AsyncSession, user: User, chat: Chat) -> tuple[str, dict | None]:
    if chat.kind == "dm":
        other_id = next((uid for uid in await C.chat_member_ids(session, chat.id) if uid != user.id), None)
        other = await session.get(User, other_id) if other_id else None
        brief = C.user_brief(other)
        return (other.full_name if other else "Удалённый сотрудник"), (brief | C.phone_for(user, other) if brief else brief)
    if chat.kind == "assistant":
        level = chat.level
        a = company.assistants.get(level)
        return chat.custom_title or (a.name if a else chat.title), {"assistant_level": level}
    return chat.title, None


async def chat_summary(session: AsyncSession, user: User, chat: Chat) -> dict:
    title, peer = await chat_title(session, user, chat)
    topics = chat.topics if chat.kind == "group" else [None]
    unread = 0
    for t in topics:
        unread += await C.unread_count(session, user, chat, t)
    last = await C.last_message(session, user, chat)
    last_payload = None
    if last is not None:
        sender = await session.get(User, last.sender_id) if last.sender_id else None
        last_payload = {"id": last.id, "text": last.text[:120], "kind": last.kind, "created_at": last.created_at,
                        "sender": sender.full_name if sender else None}
    return {"id": chat.id, "kind": chat.kind, "title": title, "icon": chat.icon, "level": chat.level, "peer": peer,
            "unread": unread, "last_message": last_payload, "pinned": chat.kind in ("assistant", "group"),
            "removable": chat.kind == "group" and not chat.key,   # группа не из настроек компании — владелец может удалить
            "last_message_at": chat.last_message_at}


def sort_key(item: tuple[Chat, dict]):
    chat, s = item
    order = C.KIND_ORDER.get(chat.kind, 9)
    if chat.kind == "assistant":
        return (order, 0, 0)
    if chat.kind == "group":
        return (order, chat.level, chat.position)
    ts = s["last_message_at"].timestamp() if s["last_message_at"] else 0
    return (order, 0, -ts)


@router.get("/chats")
async def list_chats(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> list:
    rows = (await session.execute(
        select(Chat, ChatMember.hidden_at).options(selectinload(Chat.topics)).join(ChatMember, ChatMember.chat_id == Chat.id)
        .where(ChatMember.user_id == user.id))).all()
    # скрытый у себя личный чат возвращается, когда в нём появляется новое сообщение
    chats = [c for c, hidden in rows if hidden is None or (c.last_message_at and c.last_message_at > hidden)]
    items = [(c, await chat_summary(session, user, c)) for c in chats]
    # служебный чат показываем, только если в нём что-то есть
    items = [(c, s) for c, s in items if c.kind != "service" or s["last_message"]]
    return [s for _, s in sorted(items, key=sort_key)]


@router.get("/chats/{chat_id}")
async def get_chat(chat_id: int, user: User = Depends(current_user),
                   session: AsyncSession = Depends(get_session)) -> dict:
    chat = await C.membership(session, user, chat_id)
    await session.refresh(chat, ["topics"])
    out = await chat_summary(session, user, chat)
    out["can_write"] = C.can_write(user, chat, None) if chat.kind != "group" else None
    out["push"] = await push.effective_push(session, user, chat, None) if chat.kind != "group" else None
    lasts = {t.id: await C.topic_last_message(session, user, t) for t in chat.topics} if chat.kind == "group" else {}

    async def last(t: Topic) -> dict | None:
        m = lasts.get(t.id)
        return C.short_preview(m, await session.get(User, m.sender_id) if m and m.sender_id else None) if m else None

    ordered = sorted(chat.topics, key=C.topic_order)
    out["can_manage"] = chat.kind == "group" and user.is_admin and (chat.level <= 1 or user.level >= 2)
    out["topics"] = [{
        "id": t.id, "title": t.title, "icon": t.icon, "dept": C.dept_index(t.title), "last_message": await last(t),
        "pinned": t.pinned_at is not None,
        "unread": await C.unread_count(session, user, chat, t),
        "can_write": C.can_write(user, chat, t), "inbox": bool(t.inbox_tags), "assistant": t.assistant,
        "loud": t.loud, "system": t.system, "write_tags": t.write_tags, "push": await push.effective_push(session, user, chat, t),
    } for t in ordered] if chat.kind == "group" else []
    out["members"] = len(await C.chat_member_ids(session, chat.id))
    if chat.kind == "group":
        from .. import calendar as K
        ev = await K.next_event(session, user, chat)
        out["next_event"] = K.payload(ev, user) if ev else None
        out["mine_events"] = [K.payload(e, user) for e in await K.mine_around(session, user, chat)]
    return out


class LookForm(BaseModel):
    title: str | None = None
    icon: str | None = None


@router.patch("/chats/{chat_id}/look")
async def chat_look(chat_id: int, form: LookForm, user: User = Depends(current_user),
                    session: AsyncSession = Depends(get_session)) -> dict:
    """Свой чат с ИИ помощником можно переименовать и сменить ему аватарку (пустое — как было)."""
    chat = await C.membership(session, user, chat_id)
    if chat.kind != "assistant":
        raise HTTPException(403, "Так можно настроить только чат с ИИ помощником")
    if form.title is not None:
        chat.custom_title = " ".join(form.title.split())[:120] or None
    if form.icon is not None:
        chat.icon = C._clean_icon(form.icon)
    await session.commit()
    await hub.to_user(user.id, {"type": "chats_changed", "chat_id": chat.id})
    return await chat_summary(session, user, chat)


@router.get("/chats/{chat_id}/members")
async def chat_members(chat_id: int, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> list:
    await C.membership(session, user, chat_id)
    users = await C.names(session, await C.chat_member_ids(session, chat_id))
    return sorted((C.user_brief(u) for u in users.values()), key=lambda u: (not u["assistant"], u["name"]))


# --- сообщения ---------------------------------------------------------------------------

@router.get("/chats/{chat_id}/messages")
async def get_messages(chat_id: int, topic_id: int | None = None, before_id: int | None = None,
                       around_id: int | None = None, limit: int = 50, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict:
    chat = await C.membership(session, user, chat_id)
    topic = await C.get_topic(session, chat, topic_id)
    limit = max(1, min(limit, 100))
    conds = [Message.chat_id == chat.id, Message.deleted_at.is_(None)]   # удалённые исчезают без следа
    if topic is not None:
        conds.append(Message.topic_id == topic.id)
        f = C.inbox_filter(user, topic)
        if f is not None:
            conds.append(f)
    if around_id:
        older = (await session.scalars(select(Message).where(*conds, Message.id <= around_id)
                                       .order_by(Message.id.desc()).limit(limit // 2))).all()
        newer = (await session.scalars(select(Message).where(*conds, Message.id > around_id)
                                       .order_by(Message.id).limit(limit // 2))).all()
        msgs = list(reversed(older)) + list(newer)
    else:
        if before_id:
            conds.append(Message.id < before_id)
        msgs = list(reversed((await session.scalars(select(Message).where(*conds)
                                                    .order_by(Message.id.desc()).limit(limit))).all()))
    rs = await session.get(C.ReadState, (user.id, chat.id, topic.id if topic else 0))
    return {"messages": await C.messages_payload(session, msgs, user.id),
            "last_read_id": rs.last_read_id if rs else 0,
            "peer_read_id": await C.peer_read_id(session, chat, user)}


class NewMessage(BaseModel):
    topic_id: int | None = None
    text: str = Field("", max_length=C.MAX_TEXT)
    reply_to_id: int | None = None


@router.post("/chats/{chat_id}/messages")
async def post_message(chat_id: int, form: NewMessage, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict:
    chat = await C.membership(session, user, chat_id)
    topic = await C.get_topic(session, chat, form.topic_id)
    msg = await C.send_message(session, user, chat, topic, text=form.text, reply_to_id=form.reply_to_id)
    return (await C.messages_payload(session, [msg], user.id))[0]


async def own_message(session: AsyncSession, user: User, message_id: int) -> tuple[Message, Chat, Topic | None]:
    msg = await session.get(Message, message_id)
    if msg is None or msg.deleted_at is not None:
        raise HTTPException(404, "Нет такого сообщения")
    chat = await C.membership(session, user, msg.chat_id)
    topic = await session.get(Topic, msg.topic_id) if msg.topic_id else None
    if not C.inbox_visible(user, topic, msg):
        raise HTTPException(404, "Нет такого сообщения")
    return msg, chat, topic


class EditMessage(BaseModel):
    text: str = Field(..., max_length=C.MAX_TEXT)


@router.patch("/messages/{message_id}")
async def edit_message(message_id: int, form: EditMessage, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict:
    msg, chat, topic = await own_message(session, user, message_id)
    if msg.sender_id != user.id or msg.kind not in ("text", "media"):
        raise HTTPException(403, "Изменить можно только своё сообщение")
    text = form.text.strip()
    if not text and msg.kind == "text":
        raise HTTPException(422, "Пустое сообщение")
    msg.text, msg.edited_at = text, now()
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_edited")
    return (await C.messages_payload(session, [msg], user.id))[0]


def can_delete_others(user: User, chat, msg: Message) -> bool:
    """Чужие сообщения удаляют те, кто редактирует группу; сообщения Кота в своём чате с ним — тоже они."""
    if chat.kind == "group":
        return user.is_admin and (chat.level <= 1 or user.level >= 2)
    return chat.kind == "assistant" and user.is_admin and msg.sender_id != user.id


@router.delete("/messages/{message_id}")
async def delete_message(message_id: int, user: User = Depends(current_user),
                         session: AsyncSession = Depends(get_session)) -> dict:
    msg, chat, topic = await own_message(session, user, message_id)
    if msg.sender_id != user.id and not can_delete_others(user, chat, msg):
        raise HTTPException(403, "Удалить можно только своё сообщение")
    msg.deleted_at = now()
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_deleted")
    return {"ok": True}


class ReadForm(BaseModel):
    topic_id: int | None = None
    message_id: int


@router.post("/chats/{chat_id}/read")
async def mark_read(chat_id: int, form: ReadForm, user: User = Depends(current_user),
                    session: AsyncSession = Depends(get_session)) -> dict:
    chat = await C.membership(session, user, chat_id)
    topic = await C.get_topic(session, chat, form.topic_id)
    await C.mark_read(session, user, chat.id, topic.id if topic else 0, form.message_id)
    await session.commit()
    others = [uid for uid in await C.chat_member_ids(session, chat.id) if uid != user.id]
    await hub.to_users(others, {"type": "read", "chat_id": chat.id, "topic_id": topic.id if topic else None,
                                "user_id": user.id, "message_id": form.message_id})
    return {"ok": True}


# --- справочник и личные чаты ---------------------------------------------------------------

@router.get("/users")
async def directory(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> list:
    rows = (await session.scalars(select(User).where(User.blocked.is_(False), User.assistant_level.is_(None),
                                                     User.id != user.id).order_by(User.last_name))).all()
    return [C.user_brief(u) | {"last_seen_at": u.last_seen_at} | C.phone_for(user, u) for u in rows]


@router.post("/dm/{user_id}")
async def open_dm(user_id: int, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> dict:
    other = await session.get(User, user_id)
    if other is None or other.blocked or other.assistant_level is not None or other.id == user.id:
        raise HTTPException(404, "Нет такого сотрудника")
    chat = await C.dm_chat(session, user, other)
    m = await session.get(ChatMember, (chat.id, user.id))
    if m is not None:
        m.hidden_at = None          # открыли снова из списка сотрудников — переписка вернулась
    await session.commit()
    return {"chat_id": chat.id}


@router.post("/chats/{chat_id}/hide")
async def hide_chat(chat_id: int, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> dict:
    """Скрыть личную переписку у себя. У собеседника ничего не меняется; новое сообщение вернёт её в список."""
    chat = await C.membership(session, user, chat_id)
    if chat.kind != "dm":
        raise HTTPException(422, "Скрыть можно только личную переписку")
    m = await session.get(ChatMember, (chat.id, user.id))
    m.hidden_at = now()
    await session.commit()
    return {"ok": True}


# --- WebSocket ---------------------------------------------------------------------------------

async def ws_user(ws: WebSocket) -> User | None:
    token = ws.cookies.get(COOKIE)
    if not token:
        return None
    async with Session() as session:
        device = await session.scalar(select(Device).options(selectinload(Device.user))
                                      .where(Device.token_hash == hash_token(token)))
        if device is None or device.revoked_at is not None or device.user.blocked:
            return None
        return device.user


@router.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
    user = await ws_user(ws)
    await ws.accept()
    if user is None:
        await ws.close(code=4401)   # клиент поймёт, что вход нужен заново, и не будет переподключаться
        return
    was_online = hub.online(user.id)
    hub.connect(user.id, ws)
    if not was_online:
        await hub.to_users(hub.online_users(), {"type": "presence", "user_id": user.id, "online": True})
        import asyncio

        from .. import reminders
        asyncio.create_task(reminders.appeared(user.id))   # сработать напоминаниям «когда появится»
    try:
        while True:
            data = json.loads(await ws.receive_text())
            if data.get("type") == "typing":
                await on_typing(user, data)
            elif data.get("type") == "ping":
                await ws.send_text('{"type":"pong"}')
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        hub.disconnect(user.id, ws)
        if not hub.online(user.id):
            async with Session() as session:
                u = await session.get(User, user.id)
                if u:
                    u.last_seen_at = now()
                    await session.commit()
            await hub.to_users(hub.online_users(), {"type": "presence", "user_id": user.id, "online": False})


async def on_typing(user: User, data: dict) -> None:
    try:
        chat_id = int(data["chat_id"])
    except (KeyError, TypeError, ValueError):
        return
    async with Session() as session:
        ok = await session.scalar(select(func.count()).select_from(ChatMember).where(
            and_(ChatMember.chat_id == chat_id, ChatMember.user_id == user.id)))
        if not ok:
            return
        topic_id = data.get("topic_id")
        topic = await session.get(Topic, int(topic_id)) if str(topic_id or "").isdigit() else None
        if topic is not None and topic.inbox_tags:
            return  # в топике-приёме разговоры личные — «печатает» не показываем
        others = [uid for uid in await C.chat_member_ids(session, chat_id) if uid != user.id]
    await hub.to_users(others, {"type": "typing", "chat_id": chat_id, "topic_id": data.get("topic_id"),
                                "user": {"id": user.id, "name": user.full_name}})
