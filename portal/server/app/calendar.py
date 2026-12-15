"""Календарь группы: события для всех или для сотрудников с нужными тегами (отдел или особый тег).
Видят участники группы: событие с тегами — только эти сотрудники, его автор и администраторы."""

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import chats as C
from .company import company
from .hub import hub
from .models import Chat, Event, User, now


def user_tags(user: User) -> set[str]:
    return set(user.tags or []) | ({user.department} if user.department else set())


def visible(user: User, ev: Event) -> bool:
    """Сотрудник видит событие. Для ИИ помощника (user.assistant_level) — все события доступных групп."""
    if not ev.tags or user.assistant_level is not None or user.is_admin or ev.created_by == user.id:
        return True
    return bool(user_tags(user) & set(ev.tags))


def can_edit(user: User, ev: Event) -> bool:
    return user.is_admin or ev.created_by == user.id


def payload(ev: Event, user: User | None = None, authors: dict | None = None) -> dict:
    author = (authors or {}).get(ev.created_by)
    return {"id": ev.id, "chat_id": ev.chat_id, "title": ev.title, "starts_at": ev.starts_at, "ends_at": ev.ends_at,
            "all_day": ev.all_day, "place": ev.place, "notes": ev.notes, "tags": ev.tags,
            "author": author.full_name if author else None,
            "can_edit": bool(user and can_edit(user, ev))}


async def events(session: AsyncSession, user: User, chat: Chat, start: datetime | None = None,
                 end: datetime | None = None, limit: int = 500) -> list[Event]:
    q = select(Event).where(Event.chat_id == chat.id)
    if start is not None:
        q = q.where(Event.starts_at >= start)
    if end is not None:
        q = q.where(Event.starts_at < end)
    rows = (await session.scalars(q.order_by(Event.starts_at).limit(limit * 3))).all()
    return [e for e in rows if visible(user, e)][:limit]


async def next_event(session: AsyncSession, user: User, chat: Chat) -> Event | None:
    found = await events(session, user, chat, start=now() - timedelta(hours=2), limit=1)
    return found[0] if found else None


def clean(fields: dict) -> dict:
    out = {}
    if "title" in fields and fields["title"] is not None:
        title = " ".join(str(fields["title"]).split())[:200]
        if not title:
            raise HTTPException(422, "Нужно название события")
        out["title"] = title
    for k in ("place", "notes"):
        if fields.get(k) is not None:
            out[k] = str(fields[k]).strip()[: 200 if k == "place" else 4000]
    if fields.get("tags") is not None:
        allowed = set(company.special_tags) | set(company.departments)
        out["tags"] = [t for t in dict.fromkeys(fields["tags"]) if t in allowed]
    for k in ("starts_at", "ends_at"):
        if k in fields:
            out[k] = fields[k]
    if fields.get("all_day") is not None:
        out["all_day"] = bool(fields["all_day"])
    if out.get("ends_at") and out.get("starts_at") and out["ends_at"] < out["starts_at"]:
        raise HTTPException(422, "Окончание раньше начала")
    return out


async def notify(session: AsyncSession, chat: Chat) -> None:
    await hub.to_users(await C.chat_member_ids(session, chat.id), {"type": "events", "chat_id": chat.id})


async def create(session: AsyncSession, user: User | None, chat: Chat, **fields) -> Event:
    if chat.kind != "group":
        raise HTTPException(422, "Календарь есть только у групп")
    data = clean(fields)
    if "title" not in data or not data.get("starts_at"):
        raise HTTPException(422, "Нужны название и время события")
    ev = Event(chat_id=chat.id, created_by=user.id if user else None, **data)
    session.add(ev)
    await session.commit()
    await notify(session, chat)
    return ev


async def update(session: AsyncSession, ev: Event, **fields) -> Event:
    for k, v in clean(fields).items():
        setattr(ev, k, v)
    if ev.ends_at and ev.ends_at < ev.starts_at:
        raise HTTPException(422, "Окончание раньше начала")
    await session.commit()
    await notify(session, await session.get(Chat, ev.chat_id))
    return ev


async def delete(session: AsyncSession, ev: Event) -> None:
    chat = await session.get(Chat, ev.chat_id)
    await session.delete(ev)
    await session.commit()
    await notify(session, chat)
