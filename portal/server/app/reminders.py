"""Напоминания. Ставит ИИ помощник — себе по просьбе сотрудника или коллеге (по поручению из чата).
Срабатывают в срок или «когда человек появится в портале». В срок помощник пишет в чат с получателем
(с push), а в открытом портале всплывает карточка. Отправляет сам портал, поэтому напоминание придёт,
даже если помощник в этот момент не на связи.

«Ире или Бечиной» — несколько напоминаний с одним group_key: сработало у одного — у остальных снято.
Напоминание, выросшее из сообщения в топике, помнит его (source_*) — помощник следит за разговором и сам
решает по смыслу, не пора ли его снять или поменять; автору приходит строчка с кнопкой «Вернуть»."""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import chats as C
from . import db
from .hub import hub
from .models import Reminder, User, now

log = logging.getLogger("reminders")
MAX_PER_USER = 50
WAITING = datetime(2999, 1, 1, tzinfo=now().tzinfo)   # срок «когда появится» — пока не появился


def _open():
    return (Reminder.sent_at.is_(None), Reminder.cancelled_at.is_(None))


async def create(session: AsyncSession, user: User, text: str, due_at: datetime | None, *, author: User | None = None,
                 on_online: bool = False, group_key: str | None = None, source: dict | None = None,
                 commit: bool = True) -> Reminder:
    text = " ".join((text or "").split())[:500]
    if not text:
        raise HTTPException(422, "Нужен текст напоминания")
    if on_online:
        due_at = now() if hub.online(user.id) else WAITING   # уже в портале — значит, уже «появился»
    else:
        if due_at is None or due_at.tzinfo is None:
            raise HTTPException(422, "Нужно время с часовым поясом")
        if due_at <= now():
            raise HTTPException(422, "Это время уже прошло")
    pending_ = (await session.scalars(select(Reminder).where(Reminder.user_id == user.id, *_open()))).all()
    if len(pending_) >= MAX_PER_USER:
        raise HTTPException(422, "Слишком много напоминаний — удалите ненужные")
    src = source or {}
    r = Reminder(user_id=user.id, text=text, due_at=due_at, on_online=on_online, group_key=group_key,
                 author_id=author.id if author is not None and author.id != user.id else None,
                 source_message_id=src.get("message_id"), source_chat_id=src.get("chat_id"),
                 source_topic_id=src.get("topic_id"))
    session.add(r)
    if commit:
        await session.commit()
    return r


def new_group() -> str:
    return uuid.uuid4().hex[:12]


async def pending(session: AsyncSession, user: User) -> list[Reminder]:
    """Ещё не сработавшие: свои и поставленные этим сотрудником коллегам."""
    return list((await session.scalars(select(Reminder).where(
        (Reminder.user_id == user.id) | (Reminder.author_id == user.id), *_open()).order_by(Reminder.due_at))).all())


def payload(r: Reminder, users: dict | None = None) -> dict:
    users = users or {}
    who = users.get(r.user_id)
    author = users.get(r.author_id)
    return {"id": r.id, "text": r.text, "due_at": None if r.on_online and r.due_at >= WAITING else r.due_at,
            "on_online": bool(r.on_online), "sent": r.sent_at is not None, "cancelled": r.cancelled_at is not None,
            "user_id": r.user_id, "user": who.full_name if who else None,
            "author_id": r.author_id, "author": author.full_name if author else None,
            "group": r.group_key, "source_message_id": r.source_message_id}


async def payloads(session: AsyncSession, rows) -> list[dict]:
    users = await C.names(session, {r.user_id for r in rows} | {r.author_id for r in rows if r.author_id})
    return [payload(r, users) for r in rows]


async def fresh(session: AsyncSession, user: User) -> list[Reminder]:
    """Пришедшие за последние сутки, но ещё не увиденные в портале — карточка покажется, когда сотрудник
    откроет портал. Старые не всплывают: они остались сообщениями в чате с помощником."""
    return list((await session.scalars(select(Reminder).where(
        Reminder.user_id == user.id, Reminder.sent_at >= now() - timedelta(days=1), Reminder.seen_at.is_(None))
        .order_by(Reminder.due_at))).all())


async def own(session: AsyncSession, user: User, reminder_id: int) -> Reminder:
    r = await session.get(Reminder, reminder_id)
    if r is None or r.user_id != user.id:
        raise HTTPException(404, "Нет такого напоминания")
    return r


async def seen(session: AsyncSession, user: User, reminder_id: int) -> None:
    r = await own(session, user, reminder_id)
    r.seen_at = r.seen_at or now()
    await session.commit()


async def snooze(session: AsyncSession, user: User, reminder_id: int, minutes: int) -> Reminder:
    """«+10 мин»: то же напоминание придёт ещё раз."""
    r = await own(session, user, reminder_id)
    r.due_at, r.sent_at, r.seen_at = now() + timedelta(minutes=max(1, min(minutes, 24 * 60))), None, None
    r.on_online = False
    await session.commit()
    return r


async def appeared(user_id: int) -> None:
    """Сотрудник открыл портал: сработать напоминаниям «когда появится»."""
    async with db.Session() as session:
        rows = (await session.scalars(select(Reminder).where(
            Reminder.user_id == user_id, Reminder.on_online.is_(True), *_open()))).all()
        if not rows:
            return
        for r in rows:
            r.due_at = now()
        await session.commit()
        await fire_due(session)


async def fire_due(session: AsyncSession) -> int:
    """Отправить наступившие напоминания. Возвращает, сколько отправлено."""
    due = (await session.scalars(select(Reminder).where(*_open(), Reminder.due_at <= now())
                                 .order_by(Reminder.due_at).limit(100))).all()
    sent = 0
    for r in due:
        await session.refresh(r)
        if r.sent_at is not None or r.cancelled_at is not None:   # сняли, пока ждали (сработало у другого)
            continue
        r.sent_at = now()
        if r.group_key:   # «Ире или Бечиной»: у остальных снять
            for o in (await session.scalars(select(Reminder).where(
                    Reminder.group_key == r.group_key, Reminder.id != r.id, *_open()))).all():
                o.cancelled_at, o.cancel_note = now(), "сработало у другого"
        user = await session.get(User, r.user_id)
        author = await session.get(User, r.author_id) if r.author_id else None
        chat = await C.sync_assistant_chat(session, user) if user is not None and not user.blocked else None
        bot = await C.assistant_user(session, chat.level) if chat is not None else None
        await session.commit()
        if chat is None or bot is None:
            continue
        head = f"⏰ Напоминание от {author.full_name} (через {bot.full_name})" if author else "⏰ Напоминание"
        await C.send_message(session, bot, chat, None, text=f"{head}: {r.text}", check=False,   # с push
                             extra={"reminder": r.id})
        # карточка поверх портала — где бы сотрудник сейчас ни был
        await hub.to_users([r.user_id], {"type": "reminder", "reminder": payload(r, {r.author_id: author} if author else {})})
        sent += 1
    return sent


async def cancel(session: AsyncSession, r: Reminder, note: str) -> None:
    """Снять напоминание (помощник решил по разговору, что оно больше не нужно); автору — строчка с «Вернуть»."""
    if r.sent_at is not None or r.cancelled_at is not None:
        raise HTTPException(409, "Напоминание уже сработало или снято")
    group = [r]
    if r.group_key:
        group = list((await session.scalars(select(Reminder).where(Reminder.group_key == r.group_key, *_open()))).all())
    for x in group:
        x.cancelled_at, x.cancel_note = now(), (note or "")[:300]
    await session.commit()
    await tell_author(session, r, f"↩️ Снял напоминание {await _whom(session, group)}: {note}",
                      [[{"text": "Вернуть", "data": f"restore:{r.id}"}]])


async def restore(session: AsyncSession, r: Reminder, user: User) -> None:
    if (r.author_id or r.user_id) != user.id:
        raise HTTPException(403, "Вернуть может тот, кто поставил напоминание")
    if r.cancelled_at is None or r.sent_at is not None:
        raise HTTPException(409, "Напоминание не снято")
    group = [r]
    if r.group_key:
        group = list((await session.scalars(select(Reminder).where(
            Reminder.group_key == r.group_key, Reminder.sent_at.is_(None), Reminder.cancelled_at.is_not(None)))).all())
    for x in group:
        x.cancelled_at = x.cancel_note = None
        if x.on_online:
            x.due_at = now() if hub.online(x.user_id) else WAITING
    await session.commit()


async def _whom(session: AsyncSession, rows) -> str:
    users = await C.names(session, {x.user_id for x in rows})
    return " или ".join(users[x.user_id].full_name for x in rows if x.user_id in users)


async def tell_author(session: AsyncSession, r: Reminder, text: str, buttons: list | None = None) -> None:
    """Строчка автору напоминания — в его чат с помощником."""
    author = await session.get(User, r.author_id or r.user_id)
    chat = await C.sync_assistant_chat(session, author) if author is not None else None
    bot = await C.assistant_user(session, chat.level) if chat is not None else None
    await session.commit()
    if chat is not None and bot is not None:
        await C.send_message(session, bot, chat, None, text=text, buttons=buttons, check=False, run_hooks=False)


async def run(interval: float = 20) -> None:
    while True:
        try:
            async with db.Session() as session:
                await fire_due(session)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — напоминания не должны ронять портал
            log.exception("reminders failed")
        await asyncio.sleep(interval)
