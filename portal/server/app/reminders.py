"""Напоминания: сотрудник просит ИИ помощника напомнить — в срок помощник пишет в чат с ним (с push).
Отправляет сам портал, поэтому напоминание придёт, даже если помощник в этот момент не на связи."""

import asyncio
import logging
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import chats as C
from . import db
from .hub import hub
from .models import Reminder, User, now

log = logging.getLogger("reminders")
MAX_PER_USER = 50


async def create(session: AsyncSession, user: User, text: str, due_at: datetime) -> Reminder:
    text = " ".join((text or "").split())[:500]
    if not text:
        raise HTTPException(422, "Нужен текст напоминания")
    if due_at.tzinfo is None:
        raise HTTPException(422, "Нужно время с часовым поясом")
    if due_at <= now():
        raise HTTPException(422, "Это время уже прошло")
    pending = (await session.scalars(select(Reminder).where(Reminder.user_id == user.id,
                                                            Reminder.sent_at.is_(None)))).all()
    if len(pending) >= MAX_PER_USER:
        raise HTTPException(422, "Слишком много напоминаний — удалите ненужные")
    r = Reminder(user_id=user.id, text=text, due_at=due_at)
    session.add(r)
    await session.commit()
    return r


async def pending(session: AsyncSession, user: User) -> list[Reminder]:
    return list((await session.scalars(select(Reminder).where(Reminder.user_id == user.id, Reminder.sent_at.is_(None))
                                       .order_by(Reminder.due_at))).all())


def payload(r: Reminder) -> dict:
    return {"id": r.id, "text": r.text, "due_at": r.due_at, "sent": r.sent_at is not None}


async def fresh(session: AsyncSession, user: User) -> list[Reminder]:
    """Пришедшие за последние сутки, но ещё не увиденные в портале — карточка покажется, когда сотрудник
    откроет портал. Старые не всплывают: они остались сообщениями в чате с помощником."""
    from datetime import timedelta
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
    from datetime import timedelta
    r = await own(session, user, reminder_id)
    r.due_at, r.sent_at, r.seen_at = now() + timedelta(minutes=max(1, min(minutes, 24 * 60))), None, None
    await session.commit()
    return r


async def fire_due(session: AsyncSession) -> int:
    """Отправить наступившие напоминания. Возвращает, сколько отправлено."""
    due = (await session.scalars(select(Reminder).where(Reminder.sent_at.is_(None), Reminder.due_at <= now())
                                 .order_by(Reminder.due_at).limit(100))).all()
    sent = 0
    for r in due:
        r.sent_at = now()
        user = await session.get(User, r.user_id)
        chat = await C.sync_assistant_chat(session, user) if user is not None and not user.blocked else None
        bot = await C.assistant_user(session, chat.level) if chat is not None else None
        await session.commit()
        if chat is None or bot is None:
            continue
        await C.send_message(session, bot, chat, None, text=f"⏰ Напоминание: {r.text}", check=False,   # с push
                             extra={"reminder": r.id})
        # карточка поверх портала — где бы сотрудник сейчас ни был
        await hub.to_users([r.user_id], {"type": "reminder", "reminder": payload(r)})
        sent += 1
    return sent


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
