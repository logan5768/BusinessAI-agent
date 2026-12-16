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
    """Группы и топики из настроек компании (только при первом запуске), теги и ИИ помощники."""
    from . import tags
    await tags.load(session)
    for pos, g in enumerate(company.groups):
        key = f"group:{g.key}"
        if await session.scalar(select(Chat.id).where(Chat.key == key)):
            continue
        chat = Chat(kind="group", key=key, title=g.title, level=g.level, position=pos)
        session.add(chat)
        await session.flush()
        for tpos, t in enumerate(g.topics):
            session.add(Topic(chat_id=chat.id, title=t.title, icon=t.icon, position=tpos, write_tags=list(t.write),
                              inbox_tags=list(t.inbox), assistant=t.assistant, loud=t.loud))
    for level, a in company.assistants.items():
        bot = await session.scalar(select(User).where(User.assistant_level == level))
        if bot is None:
            session.add(User(first_name=a.name, last_name="", level=level, role="member",
                             assistant_level=level, tags=[]))
        else:
            bot.first_name = a.name
    await session.flush()
    for chat in (await session.scalars(select(Chat).where(Chat.kind == "group"))).all():
        await ensure_system_topics(session, chat)
    await session.commit()


async def ensure_system_topics(session: AsyncSession, chat: Chat) -> None:
    """В каждой группе есть системные топики (кроме календаря, он встроен): «Кот ИИ» — здесь отвечает
    ИИ помощник уровня группы, и «Оповещения» — пишут администраторы, push у всех. Их нельзя удалить.
    Уже существующие подходящие топики становятся системными, недостающие создаются наверху."""
    topics = list((await session.scalars(select(Topic).where(Topic.chat_id == chat.id))).all())
    top = min((t.position or 0 for t in topics), default=0)

    def find(kind, match):
        return next((t for t in topics if t.system == kind), None) or next((t for t in topics if match(t)), None)
    named = next((t for t in topics if not t.system and _norm_title(t.title) == "оповещения"), None)
    alerts = next((t for t in topics if t.system == "alerts"), None)
    if alerts is not None and named is not None and _norm_title(alerts.title) != "оповещения":
        alerts.system, alerts = None, named   # системным стал не тот топик — им должен быть «Оповещения»
    alerts = alerts or named   # другие топики с push у всех остаются обычными: их администратор заводит сам
    if alerts is None:
        alerts = Topic(chat_id=chat.id, title="Оповещения", icon="📢", position=top - 1)
        session.add(alerts)
    if alerts.system != "alerts":
        alerts.system, alerts.loud, alerts.inbox_tags = "alerts", True, []
    kot = find("assistant", lambda t: not t.system and t.assistant)
    if kot is None:
        a = company.assistants.get(chat.level) or company.assistants.get(1)
        kot = Topic(chat_id=chat.id, title=(a.name if a else "") or "Кот ИИ", position=top - 2)
        session.add(kot)
    kot.system, kot.assistant, kot.inbox_tags = "assistant", True, []
    await session.flush()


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
    await sync_assistant_chat(session, user)
    await service_chat(session, user)
    await session.flush()


async def sync_assistant_chat(session: AsyncSession, user: User) -> Chat | None:
    """У сотрудника один чат с ИИ помощником. Отвечает помощник его уровня доступа:
    получил второй уровень — в том же чате дальше отвечает помощник второго уровня, и наоборот."""
    levels = sorted(lvl for lvl in company.assistants if lvl <= user.level)
    bot = await assistant_user(session, levels[-1]) if levels else None
    if bot is None:
        return None
    key = f"assistant:{user.id}"
    existed = await session.scalar(select(Chat).where(Chat.key == key))
    chat = await _ensure_chat(session, key, "assistant", bot.first_name, [user.id, bot.id])
    await session.execute(delete(ChatMember).where(ChatMember.chat_id == chat.id, ChatMember.user_id != user.id,
                                                   ChatMember.user_id != bot.id))
    if chat.level != bot.assistant_level or not existed:
        if existed is not None:
            session.add(Message(chat_id=chat.id, kind="service",
                                text=f"Теперь вам отвечает {bot.first_name} (уровень доступа {bot.assistant_level})."))
        chat.level, chat.title = bot.assistant_level, bot.first_name
    return chat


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
    return bool(user.department) and user.department in (tags or [])


def can_write(user: User, chat: Chat, topic: Topic | None) -> bool:
    if chat.kind == "service":
        return False
    if topic is not None and (topic.write_tags or topic.system == "alerts"):
        # в оповещения пишут администраторы (и теги, если заданы); остальные — читают
        return user.is_admin or has_tag(user, topic.write_tags or []) or user.assistant_level is not None
    return True


def inbox_visible(user: User, topic: Topic | None, msg: Message) -> bool:
    """Топик-приём: сообщение видят его участник разговора (audience) и держатели тегов."""
    if topic is None or not topic.inbox_tags or (user.assistant_level or 0) >= 2:
        return True  # помощник первого уровня приём документов не видит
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


def phone_for(viewer: User, u: User | None) -> dict:
    """Телефон сотрудника — личные данные: видят сам сотрудник, второй уровень доступа и администраторы."""
    if u is None or not u.phone:
        return {}
    return {"phone": u.phone} if viewer.id == u.id or viewer.level >= 2 or viewer.is_admin else {}


def user_brief(u: User | None) -> dict | None:
    if u is None:
        return None
    return {"id": u.id, "name": u.full_name, "department": u.department, "tags": u.tags,
            "assistant": u.assistant_level is not None, "assistant_level": u.assistant_level,
            "online": hub.online(u.id), "last_seen_at": u.last_seen_at}


def reactions_payload(reacts) -> list[dict]:
    out: dict[str, list[int]] = {}
    for r in sorted(reacts, key=lambda r: r.created_at):
        out.setdefault(r.emoji, []).append(r.user_id)
    return [{"emoji": e, "count": len(uids), "user_ids": uids} for e, uids in out.items()]


def poll_payload(m: Message, votes, users: dict[int, User], viewer_id: int | None) -> dict:
    extra = m.extra or {}
    options = extra.get("options", [])
    anonymous = bool(extra.get("anonymous"))
    by_opt: dict[int, list[int]] = {}
    for v in votes:
        by_opt.setdefault(v.option, []).append(v.user_id)
    return {
        "question": m.text, "anonymous": anonymous, "multiple": bool(extra.get("multiple")),
        "closed": bool(extra.get("closed")), "total_voters": len({v.user_id for v in votes}),
        "options": [{"text": t, "count": len(by_opt.get(i, [])),
                     "voters": None if anonymous else [users[u].full_name for u in by_opt.get(i, []) if u in users]}
                    for i, t in enumerate(options)],
        "my": sorted(v.option for v in votes if v.user_id == viewer_id) if viewer_id else [],
    }


def _extra_for(extra: dict | None, viewer_id: int | None) -> dict | None:
    """Предложение помощника автору поручения («напомнить Ире?») видит только сам автор."""
    if not extra or "offer" not in extra:
        return extra
    if viewer_id is not None and extra["offer"].get("for") == viewer_id:
        return extra
    return {k: v for k, v in extra.items() if k != "offer"} or None


def message_payload(m: Message, users: dict[int, User], reply: Message | None = None, atts=(), reacts=(),
                    votes=(), viewer_id: int | None = None) -> dict:
    from .media import attachment_payload
    deleted = m.deleted_at is not None
    out = {
        "id": m.id, "chat_id": m.chat_id, "topic_id": m.topic_id, "kind": "deleted" if deleted else m.kind,
        "sender": user_brief(users.get(m.sender_id)), "text": "" if deleted else m.text,
        "reply_to_id": m.reply_to_id, "forward": None if deleted else m.forward,
        "buttons": None if deleted else m.buttons, "extra": None if deleted else _extra_for(m.extra, viewer_id),
        "created_at": m.created_at, "edited_at": m.edited_at,
        "attachments": [] if deleted else [attachment_payload(a) for a in atts],
        "reactions": [] if deleted else reactions_payload(reacts),
    }
    if m.kind == "poll" and not deleted:
        out["poll"] = poll_payload(m, votes, users, viewer_id)
    if reply is not None:
        r_sender = users.get(reply.sender_id)
        out["reply_to"] = {"id": reply.id, "sender": r_sender.full_name if r_sender else "",
                           "text": "" if reply.deleted_at else (reply.text[:120] or _kind_label(reply)),
                           "kind": reply.kind}
    return out


def _kind_label(m: Message) -> str:
    return {"media": "Вложение", "sticker": "Стикер", "poll": "Опрос"}.get(m.kind, "")


async def messages_payload(session: AsyncSession, msgs: list[Message], viewer_id: int | None = None) -> list[dict]:
    from .models import Attachment, PollVote, Reaction
    if not msgs:
        return []
    ids = [m.id for m in msgs]
    reply_ids = {m.reply_to_id for m in msgs if m.reply_to_id}
    replies = {}
    if reply_ids:
        replies = {r.id: r for r in (await session.scalars(select(Message).where(Message.id.in_(reply_ids)))).all()}
    atts: dict[int, list] = {}
    for a in (await session.scalars(select(Attachment).where(Attachment.message_id.in_(ids))
                                    .order_by(Attachment.position))).all():
        atts.setdefault(a.message_id, []).append(a)
    reacts: dict[int, list] = {}
    for r in (await session.scalars(select(Reaction).where(Reaction.message_id.in_(ids)))).all():
        reacts.setdefault(r.message_id, []).append(r)
    poll_ids = [m.id for m in msgs if m.kind == "poll"]
    votes: dict[int, list] = {}
    if poll_ids:
        for v in (await session.scalars(select(PollVote).where(PollVote.message_id.in_(poll_ids)))).all():
            votes.setdefault(v.message_id, []).append(v)
    user_ids = ({m.sender_id for m in msgs} | {r.sender_id for r in replies.values()}
                | {v.user_id for vs in votes.values() for v in vs})
    users = await names(session, user_ids)
    return [message_payload(m, users, replies.get(m.reply_to_id), atts.get(m.id, ()), reacts.get(m.id, ()),
                            votes.get(m.id, ()), viewer_id) for m in msgs]


async def storage_level(session: AsyncSession, chat: Chat) -> int:
    """Уровень хранилища для вложений чата: группа — её уровень, помощник — его уровень,
    личный чат — наибольший уровень участников."""
    if chat.kind == "group":
        return chat.level
    if chat.kind == "assistant":
        return chat.level
    members = await names(session, await chat_member_ids(session, chat.id))
    return max((u.level for u in members.values()), default=1)


# --- отправка ------------------------------------------------------------------------

async def chat_member_ids(session: AsyncSession, chat_id: int) -> list[int]:
    return list((await session.scalars(select(ChatMember.user_id).where(ChatMember.chat_id == chat_id))).all())


async def broadcast(session: AsyncSession, chat: Chat, topic: Topic | None, msg: Message, event: str) -> None:
    """Событие о сообщении — всем участникам чата, кому оно видно."""
    members = await names(session, await chat_member_ids(session, chat.id))
    payload = (await messages_payload(session, [msg]))[0]
    targets = [uid for uid, u in members.items() if inbox_visible(u, topic, msg)]
    offer_for = ((msg.extra or {}).get("offer") or {}).get("for")
    if offer_for in targets:   # автору поручения — с его личным предложением от помощника
        targets.remove(offer_for)
        own = (await messages_payload(session, [msg], offer_for))[0]
        await hub.to_users([offer_for], {"type": event, "message": own})
    await hub.to_users(targets, {"type": event, "message": payload})


async def send_message(session: AsyncSession, user: User | None, chat: Chat, topic: Topic | None, *,
                       text: str = "", kind: str = "text", reply_to_id: int | None = None,
                       forward: dict | None = None, buttons: list | None = None, extra: dict | None = None,
                       attachments: list | None = None, check: bool = True, run_hooks: bool = True) -> Message:
    text = (text or "").strip()
    if len(text) > MAX_TEXT:
        raise HTTPException(422, f"Сообщение длиннее {MAX_TEXT} символов")
    if kind == "text" and not text:
        raise HTTPException(422, "Пустое сообщение")
    if kind == "media" and not attachments:
        raise HTTPException(422, "Нет файлов")
    if check and user is not None and not can_write(user, chat, topic):
        raise HTTPException(403, "В этот топик пишут только назначенные сотрудники")
    reply = None
    if reply_to_id:
        reply = await session.get(Message, reply_to_id)
        if reply is None or reply.chat_id != chat.id or (user and not inbox_visible(user, topic, reply)):
            raise HTTPException(404, "Нет сообщения для ответа")
    audience = None
    if topic is not None and topic.inbox_tags and user is not None:
        if has_tag(user, topic.inbox_tags) or (user.assistant_level or 0) >= 2:
            audience = reply.audience_id or reply.sender_id if reply else None
        else:
            audience = user.id
    msg = Message(chat_id=chat.id, topic_id=topic.id if topic else None, sender_id=user.id if user else None,
                  kind=kind, text=text, reply_to_id=reply_to_id, forward=forward, buttons=buttons, extra=extra,
                  audience_id=audience)
    session.add(msg)
    chat.last_message_at = now()
    await session.flush()
    for att in attachments or []:
        att.message_id = msg.id
        session.add(att)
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


async def topic_last_message(session: AsyncSession, user: User, topic: Topic) -> Message | None:
    q = select(Message).where(Message.topic_id == topic.id, Message.deleted_at.is_(None))
    f = inbox_filter(user, topic)
    if f is not None:
        q = q.where(f)
    return await session.scalar(q.order_by(Message.id.desc()).limit(1))


def short_preview(m: Message, sender: User | None) -> dict:
    return {"id": m.id, "text": (m.text or "")[:120], "kind": m.kind, "created_at": m.created_at,
            "sender": sender.first_name if sender else None}


async def last_message(session: AsyncSession, user: User, chat: Chat) -> Message | None:
    q = select(Message).where(Message.chat_id == chat.id, Message.deleted_at.is_(None))
    if chat.kind == "group":
        inbox_topics = [t for t in chat.topics if t.inbox_tags and not has_tag(user, t.inbox_tags)]
        if inbox_topics:
            q = q.where(or_(Message.topic_id.not_in([t.id for t in inbox_topics]),
                            Message.audience_id == user.id, Message.sender_id == user.id))
    return await session.scalar(q.order_by(Message.id.desc()).limit(1))


# --- группы и топики (админка и помощник второго уровня по просьбе администратора) -----------

def _clean_tags(tags, allowed) -> list[str]:
    tags = [t for t in dict.fromkeys(tags or []) if t]
    bad = [t for t in tags if t not in allowed]
    if bad:
        raise HTTPException(422, f"Нет таких тегов: {', '.join(bad)}")
    return tags


async def notify_structure(session: AsyncSession, chat: Chat) -> None:
    """Участникам — перечитать список чатов и топиков."""
    await hub.to_users(await chat_member_ids(session, chat.id), {"type": "chats_changed", "chat_id": chat.id})


async def create_group(session: AsyncSession, title: str, level: int) -> Chat:
    title = " ".join((title or "").split())[:120]
    if not title or level not in (1, 2):
        raise HTTPException(422, "Нужны название и уровень 1 или 2")
    pos = (await session.scalar(select(func.max(Chat.position)).where(Chat.kind == "group"))) or 0
    chat = Chat(kind="group", key=None, title=title, level=level, position=pos + 1)
    session.add(chat)
    await session.flush()
    session.add(Topic(chat_id=chat.id, title="Общий", icon="💬", position=0))
    await session.flush()
    await ensure_system_topics(session, chat)
    for u in (await session.scalars(select(User).where(User.assistant_level.is_(None), User.blocked.is_(False),
                                                       User.level >= level))).all():
        session.add(ChatMember(chat_id=chat.id, user_id=u.id))
    await session.commit()
    await notify_structure(session, chat)
    return chat


async def create_topic(session: AsyncSession, chat: Chat, title: str, *, write_tags=(), inbox_tags=(),
                       assistant: bool = False, loud: bool = False, icon: str | None = None) -> Topic:
    if chat.kind != "group":
        raise HTTPException(422, "Топики бывают только в группах")
    title = " ".join((title or "").split())[:80]
    if not title:
        raise HTTPException(422, "Нужно название топика")
    from . import tags as T
    tags = T.names()
    pos = (await session.scalar(select(func.max(Topic.position)).where(Topic.chat_id == chat.id))) or 0
    topic = Topic(chat_id=chat.id, title=title, icon=_clean_icon(icon), position=pos + 1,
                  write_tags=_clean_tags(write_tags, tags),
                  inbox_tags=_clean_tags(inbox_tags, tags), assistant=assistant, loud=loud)
    session.add(topic)
    await session.commit()
    await notify_structure(session, chat)
    return topic


async def update_topic(session: AsyncSession, topic: Topic, **changes) -> Topic:
    from . import tags as T
    tags = T.names()
    if changes.get("title") is not None:
        title = " ".join(changes["title"].split())[:80]
        if not title:
            raise HTTPException(422, "Нужно название топика")
        topic.title = title
    if changes.get("icon") is not None:
        topic.icon = _clean_icon(changes["icon"])
    for field in ("write_tags", "inbox_tags"):
        if changes.get(field) is not None:
            setattr(topic, field, _clean_tags(changes[field], tags))
    for field in ("assistant", "loud"):
        if changes.get(field) is not None:
            setattr(topic, field, bool(changes[field]))
    if changes.get("pinned") is not None:
        topic.pinned_at = (topic.pinned_at or now()) if changes["pinned"] else None
    await session.commit()
    chat = await session.get(Chat, topic.chat_id)
    await notify_structure(session, chat)
    return topic


async def update_group(session: AsyncSession, chat: Chat, title: str | None = None, icon: str | None = None) -> Chat:
    if title is not None:
        title = " ".join(title.split())[:120]
        if not title:
            raise HTTPException(422, "Нужно название группы")
        chat.title = title
    if icon is not None:
        chat.icon = _clean_icon(icon)
    await session.commit()
    await notify_structure(session, chat)
    return chat


async def delete_topic(session: AsyncSession, topic: Topic) -> None:
    """Удалить топик вместе с сообщениями и файлами. Последний топик группы удалить нельзя."""
    from .models import Attachment
    from .storage import storage
    chat = await session.get(Chat, topic.chat_id)
    count = await session.scalar(select(func.count()).select_from(Topic).where(Topic.chat_id == topic.chat_id))
    if count <= 1:
        raise HTTPException(422, "В группе должен остаться хотя бы один топик")
    atts = (await session.scalars(select(Attachment).join(Message, Message.id == Attachment.message_id)
                                  .where(Message.topic_id == topic.id))).all()
    for a in atts:
        storage.delete(a.level, a.key)
        storage.delete(a.level, a.thumb_key)
    await session.execute(delete(ReadState).where(ReadState.topic_id == topic.id, ReadState.chat_id == topic.chat_id))
    await session.execute(delete(Message).where(Message.topic_id == topic.id))
    await session.delete(topic)
    await session.commit()
    await notify_structure(session, chat)


async def delete_group(session: AsyncSession, chat: Chat) -> None:
    """Удалить группу целиком: топики, сообщения, файлы, события, закрепы, отметки прочтения.
    Группы из настроек компании (key задан) не удаляются — при запуске они создаются заново."""
    from .models import Attachment, Event, Pin
    if chat.kind != "group":
        raise HTTPException(422, "Удалить можно только группу")
    if chat.key:
        raise HTTPException(403, "Эта группа задана в настройках компании — убрать её можно только там")
    members = await chat_member_ids(session, chat.id)
    atts = (await session.scalars(select(Attachment).join(Message, Message.id == Attachment.message_id)
                                  .where(Message.chat_id == chat.id))).all()
    for a in atts:
        storage_delete(a)
    for model in (ReadState, Pin, Event, Message, Topic, ChatMember):
        await session.execute(delete(model).where(model.chat_id == chat.id))
    await session.delete(chat)
    await session.commit()
    await hub.to_users(members or hub.online_users(), {"type": "chats_changed", "chat_id": chat.id, "deleted": True})


def storage_delete(a) -> None:
    from .storage import storage
    storage.delete(a.level, a.key)
    storage.delete(a.level, a.thumb_key)


def topic_order(t: Topic):
    """Закреплённые — сверху, дальше — в порядке, который задал администратор (перетаскиванием)."""
    return (0 if t.pinned_at else 1, t.position or 0, t.id)


async def reorder_topics(session: AsyncSession, chat: Chat, ids: list[int]) -> None:
    """Новый порядок топиков группы: ids — топики сверху вниз; не названные остаются после них."""
    topics = (await session.scalars(select(Topic).where(Topic.chat_id == chat.id))).all()
    rank = {tid: i for i, tid in enumerate(ids)}
    for i, t in enumerate(sorted(topics, key=lambda t: (rank.get(t.id, len(rank)), topic_order(t)))):
        t.position = i
    await session.commit()
    await notify_structure(session, chat)


def _norm_title(s: str) -> str:
    return " ".join(s.casefold().replace("ё", "е").split())


def dept_index(title: str) -> int | None:
    """Цвет шарика рабочего топика отдела (= цвет тега с таким же названием). Не отдел — None."""
    from . import tags
    return tags.department_color(title)


def _clean_icon(icon: str | None) -> str | None:
    """Иконка — одно эмодзи из набора портала; пустая строка убирает иконку."""
    from . import emoji
    icon = (icon or "").strip()
    if not icon:
        return None
    if not emoji.known(icon):
        raise HTTPException(422, "Иконка — одно эмодзи из клавиатуры эмодзи")
    return icon


def topic_payload(t: Topic) -> dict:
    return {"id": t.id, "chat_id": t.chat_id, "title": t.title, "icon": t.icon, "dept": dept_index(t.title),
            "pinned": t.pinned_at is not None, "write_tags": t.write_tags,
            "inbox_tags": t.inbox_tags, "assistant": t.assistant, "loud": t.loud, "system": t.system}
