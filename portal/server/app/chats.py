"""Группы, топики, личные чаты и сообщения: права, участие, отправка и рассылка событий."""

from collections.abc import Awaitable, Callable

from fastapi import HTTPException
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .company import company
from .hub import hub
from .models import Chat, ChatMember, Message, ReadState, Topic, User, now

# Обработчики новых сообщений (ИИ помощник, push-уведомления). Вызываются после сохранения.
MessageHook = Callable[[AsyncSession, Message, Chat, Topic | None], Awaitable[None]]
message_hooks: list[MessageHook] = []

KIND_ORDER = {"assistant": 0, "group": 1, "dm": 2, "service": 3}
MAX_TEXT = 8000


# --- начальная настройка ---------------------------------------------------------------

async def seed(session: AsyncSession) -> None:
    """Группы и топики из настроек компании (только при первом запуске) и ИИ помощники."""
    for pos, g in enumerate(company.groups):
        key = f"group:{g.key}"
        if await session.scalar(select(Chat.id).where(Chat.key == key)):
            continue
        chat = Chat(kind="group", key=key, title=g.title, level=g.level, position=pos)
        session.add(chat)
        await session.flush()
        for tpos, t in enumerate(g.topics):
            session.add(Topic(chat_id=chat.id, title=t.title, position=tpos, write_tags=list(t.write),
                              inbox_tags=list(t.inbox), assistant=t.assistant, loud=t.loud))
    for level, a in company.assistants.items():
        bot = await session.scalar(select(User).where(User.assistant_level == level))
        if bot is None:
            session.add(User(first_name=a.name, last_name="", level=level, role="member",
                             assistant_level=level, tags=[]))
        else:
            bot.first_name = a.name
    await session.commit()


async def assistant_user(session: AsyncSession, level: int) -> User | None:
    return await session.scalar(select(User).where(User.assistant_level == level))


async def _ensure_chat(session: AsyncSession, key: str, kind: str, title: str, members: list[int]) -> Chat:
    chat = await session.scalar(select(Chat).where(Chat.key == key))
    if chat is None:
        chat = Chat(kind=kind, key=key, title=title)
        session.add(chat)
        await session.flush()
    have = set((await session.scalars(select(ChatMember.user_id).where(ChatMember.chat_id == chat.id))).all())
    for uid in members:
        if uid not in have:
            session.add(ChatMember(chat_id=chat.id, user_id=uid))
    return chat


async def sync_user_groups(session: AsyncSession, user: User) -> None:
    """Участие в группах и чатах помощников — по уровню доступа сотрудника."""
    if user.assistant_level is not None:
        return
    groups = (await session.scalars(select(Chat).where(Chat.kind == "group"))).all()
    member_of = set((await session.scalars(select(ChatMember.chat_id).where(ChatMember.user_id == user.id))).all())
    for g in groups:
        should = not user.blocked and g.level <= user.level
        if should and g.id not in member_of:
            session.add(ChatMember(chat_id=g.id, user_id=user.id))
        elif not should and g.id in member_of:
            await session.execute(delete(ChatMember).where(ChatMember.chat_id == g.id, ChatMember.user_id == user.id))
    for level in company.assistants:
        bot = await assistant_user(session, level)
        if bot is None:
            continue
        key = f"assistant:{level}:{user.id}"
        if level <= user.level and not user.blocked:
            await _ensure_chat(session, key, "assistant", bot.first_name, [user.id, bot.id])
        else:
            chat_id = await session.scalar(select(Chat.id).where(Chat.key == key))
            if chat_id:
                await session.execute(delete(ChatMember).where(ChatMember.chat_id == chat_id,
                                                               ChatMember.user_id == user.id))
    await service_chat(session, user)
    await session.flush()


async def service_chat(session: AsyncSession, user: User) -> Chat:
    return await _ensure_chat(session, f"service:{user.id}", "service", "Служебные уведомления", [user.id])


async def dm_chat(session: AsyncSession, a: User, b: User) -> Chat:
    lo, hi = sorted((a.id, b.id))
    return await _ensure_chat(session, f"dm:{lo}:{hi}", "dm", "", [a.id, b.id])


# --- права ---------------------------------------------------------------------------

async def membership(session: AsyncSession, user: User, chat_id: int) -> Chat:
    chat = await session.get(Chat, chat_id)
    if chat is None or not await session.scalar(
            select(func.count()).select_from(ChatMember).where(ChatMember.chat_id == chat_id,
                                                              ChatMember.user_id == user.id)):
        raise HTTPException(404, "Нет такого чата")
    return chat


def has_tag(user: User, tags) -> bool:
    return bool(set(user.tags or []) & set(tags or []))


def can_write(user: User, chat: Chat, topic: Topic | None) -> bool:
    if chat.kind == "service":
        return False
    if topic is not None and topic.write_tags:
        return user.is_admin or has_tag(user, topic.write_tags) or user.assistant_level is not None
    return True


def inbox_visible(user: User, topic: Topic | None, msg: Message) -> bool:
    """Топик-приём: сообщение видят его участник разговора (audience) и держатели тегов."""
    if topic is None or not topic.inbox_tags or user.assistant_level is not None:
        return True
    return has_tag(user, topic.inbox_tags) or msg.audience_id == user.id or msg.sender_id == user.id


def inbox_filter(user: User, topic: Topic | None):
    """То же условие для SQL-запроса."""
    if topic is None or not topic.inbox_tags or has_tag(user, topic.inbox_tags):
        return None
    return or_(Message.audience_id == user.id, Message.sender_id == user.id)


async def get_topic(session: AsyncSession, chat: Chat, topic_id: int | None) -> Topic | None:
    if chat.kind != "group":
        if topic_id:
            raise HTTPException(404, "Нет такого топика")
        return None
    topic = await session.get(Topic, topic_id) if topic_id else None
    if topic is None or topic.chat_id != chat.id:
        raise HTTPException(404, "Выберите топик")
    return topic


# --- представление -------------------------------------------------------------------

async def names(session: AsyncSession, ids) -> dict[int, User]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u for u in (await session.scalars(select(User).where(User.id.in_(ids)))).all()}


def user_brief(u: User | None) -> dict | None:
    if u is None:
        return None
    return {"id": u.id, "name": u.full_name, "department": u.department, "tags": u.tags,
            "assistant": u.assistant_level is not None, "online": hub.online(u.id)}


def message_payload(m: Message, users: dict[int, User], reply: Message | None = None) -> dict:
    deleted = m.deleted_at is not None
    out = {
        "id": m.id, "chat_id": m.chat_id, "topic_id": m.topic_id, "kind": "deleted" if deleted else m.kind,
        "sender": user_brief(users.get(m.sender_id)), "text": "" if deleted else m.text,
        "reply_to_id": m.reply_to_id, "forward": None if deleted else m.forward,
        "buttons": None if deleted else m.buttons, "extra": None if deleted else m.extra,
        "created_at": m.created_at, "edited_at": m.edited_at,
    }
    if reply is not None:
        out["reply_to"] = {"id": reply.id, "sender": (users.get(reply.sender_id).full_name
                                                      if users.get(reply.sender_id) else ""),
                           "text": "" if reply.deleted_at else reply.text[:120], "kind": reply.kind}
    return out


async def messages_payload(session: AsyncSession, msgs: list[Message]) -> list[dict]:
    reply_ids = {m.reply_to_id for m in msgs if m.reply_to_id}
    replies = {r.id: r for r in (await session.scalars(select(Message).where(Message.id.in_(reply_ids)))).all()} \
        if reply_ids else {}
    users = await names(session, {m.sender_id for m in msgs} | {r.sender_id for r in replies.values()})
    return [message_payload(m, users, replies.get(m.reply_to_id)) for m in msgs]


# --- отправка ------------------------------------------------------------------------

async def chat_member_ids(session: AsyncSession, chat_id: int) -> list[int]:
    return list((await session.scalars(select(ChatMember.user_id).where(ChatMember.chat_id == chat_id))).all())


async def broadcast(session: AsyncSession, chat: Chat, topic: Topic | None, msg: Message, event: str) -> None:
    """Событие о сообщении — всем участникам чата, кому оно видно."""
    members = await names(session, await chat_member_ids(session, chat.id))
    payload = (await messages_payload(session, [msg]))[0]
    targets = [uid for uid, u in members.items() if inbox_visible(u, topic, msg)]
    await hub.to_users(targets, {"type": event, "message": payload})


async def send_message(session: AsyncSession, user: User | None, chat: Chat, topic: Topic | None, *,
                       text: str = "", kind: str = "text", reply_to_id: int | None = None,
                       forward: dict | None = None, buttons: list | None = None, extra: dict | None = None,
                       check: bool = True, run_hooks: bool = True) -> Message:
    text = (text or "").strip()
    if len(text) > MAX_TEXT:
        raise HTTPException(422, f"Сообщение длиннее {MAX_TEXT} символов")
    if kind == "text" and not text:
        raise HTTPException(422, "Пустое сообщение")
    if check and user is not None and not can_write(user, chat, topic):
        raise HTTPException(403, "В этот топик пишут только назначенные сотрудники")
    reply = None
    if reply_to_id:
        reply = await session.get(Message, reply_to_id)
        if reply is None or reply.chat_id != chat.id or (user and not inbox_visible(user, topic, reply)):
            raise HTTPException(404, "Нет сообщения для ответа")
    audience = None
    if topic is not None and topic.inbox_tags and user is not None:
        if has_tag(user, topic.inbox_tags) or user.assistant_level is not None:
            audience = reply.audience_id or reply.sender_id if reply else None
        else:
            audience = user.id
    msg = Message(chat_id=chat.id, topic_id=topic.id if topic else None, sender_id=user.id if user else None,
                  kind=kind, text=text, reply_to_id=reply_to_id, forward=forward, buttons=buttons, extra=extra,
                  audience_id=audience)
    session.add(msg)
    chat.last_message_at = now()
    await session.flush()
    if user is not None:
        await mark_read(session, user, chat.id, topic.id if topic else 0, msg.id)
    await session.commit()
    await broadcast(session, chat, topic, msg, "message")
    if run_hooks:
        for hook in message_hooks:
            await hook(session, msg, chat, topic)
    return msg


async def post_service_message(session: AsyncSession, user: User, text: str) -> Message:
    chat = await service_chat(session, user)
    return await send_message(session, None, chat, None, text=text, kind="service", check=False)


# --- прочитано -------------------------------------------------------------------------

async def read_state(session: AsyncSession, user_id: int, chat_id: int, topic_id: int) -> ReadState:
    rs = await session.get(ReadState, (user_id, chat_id, topic_id))
    if rs is None:
        rs = ReadState(user_id=user_id, chat_id=chat_id, topic_id=topic_id, last_read_id=0)
        session.add(rs)
    return rs


async def mark_read(session: AsyncSession, user: User, chat_id: int, topic_id: int, message_id: int) -> None:
    rs = await read_state(session, user.id, chat_id, topic_id)
    rs.last_read_id = max(rs.last_read_id or 0, message_id)


async def unread_count(session: AsyncSession, user: User, chat: Chat, topic: Topic | None) -> int:
    rs = await session.get(ReadState, (user.id, chat.id, topic.id if topic else 0))
    conds = [Message.chat_id == chat.id, Message.id > (rs.last_read_id if rs else 0),
             Message.deleted_at.is_(None), or_(Message.sender_id.is_(None), Message.sender_id != user.id)]
    if topic is not None:
        conds.append(Message.topic_id == topic.id)
        f = inbox_filter(user, topic)
        if f is not None:
            conds.append(f)
    return await session.scalar(select(func.count()).select_from(Message).where(and_(*conds))) or 0


async def peer_read_id(session: AsyncSession, chat: Chat, user: User) -> int:
    """Для галочек «прочитано»: до какого сообщения дочитали остальные участники."""
    rows = (await session.scalars(select(ReadState.last_read_id).where(
        ReadState.chat_id == chat.id, ReadState.user_id != user.id))).all()
    return max(rows, default=0)


async def last_message(session: AsyncSession, user: User, chat: Chat) -> Message | None:
    q = select(Message).where(Message.chat_id == chat.id, Message.deleted_at.is_(None))
    if chat.kind == "group":
        inbox_topics = [t for t in chat.topics if t.inbox_tags and not has_tag(user, t.inbox_tags)]
        if inbox_topics:
            q = q.where(or_(Message.topic_id.not_in([t.id for t in inbox_topics]),
                            Message.audience_id == user.id, Message.sender_id == user.id))
    return await session.scalar(q.order_by(Message.id.desc()).limit(1))
