"""Календарь групп: события по тегам сотрудников."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import calendar as K
from .. import chats as C
from ..db import get_session
from ..deps import current_user
from ..models import Event, User

router = APIRouter(prefix="/api", tags=["calendar"])


class EventForm(BaseModel):
    title: str | None = Field(None, max_length=200)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    all_day: bool | None = None
    place: str | None = None
    notes: str | None = None
    tags: list[str] | None = None


async def _authors(session: AsyncSession, events) -> dict:
    return await C.names(session, {e.created_by for e in events if e.created_by})


@router.get("/chats/{chat_id}/events")
async def list_events(chat_id: int, start: datetime | None = None, end: datetime | None = None,
                      user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> list[dict]:
    chat = await C.membership(session, user, chat_id)
    if chat.kind != "group":
        raise HTTPException(404, "Календарь есть только у групп")
    evs = await K.events(session, user, chat, start, end)
    authors = await _authors(session, evs)
    return [K.payload(e, user, authors) for e in evs]


@router.post("/chats/{chat_id}/events")
async def create_event(chat_id: int, form: EventForm, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict:
    chat = await C.membership(session, user, chat_id)
    ev = await K.create(session, user, chat, **form.model_dump())
    return K.payload(ev, user, {user.id: user})


async def _own(session: AsyncSession, user: User, event_id: int) -> Event:
    ev = await session.get(Event, event_id)
    if ev is None:
        raise HTTPException(404, "Нет такого события")
    await C.membership(session, user, ev.chat_id)
    if not K.visible(user, ev):
        raise HTTPException(404, "Нет такого события")
    if not K.can_edit(user, ev):
        raise HTTPException(403, "Изменить событие может автор или администратор")
    return ev


@router.patch("/events/{event_id}")
async def update_event(event_id: int, form: EventForm, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict:
    fields = form.model_dump(exclude_unset=True)
    if fields.get("tags") is not None:
        K.check_tags(user, fields["tags"])
    ev = await K.update(session, await _own(session, user, event_id), **fields)
    return K.payload(ev, user, await _authors(session, [ev]))


@router.delete("/events/{event_id}")
async def delete_event(event_id: int, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict:
    await K.delete(session, await _own(session, user, event_id))
    return {"ok": True}
