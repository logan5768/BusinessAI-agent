"""Напоминания в портале: карточка поверх любого экрана — «Готово» и «+10 мин»."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import reminders as R
from ..db import get_session
from ..deps import current_user
from ..models import User

router = APIRouter(prefix="/api/reminders", tags=["reminders"])


@router.get("/fresh")
async def fresh(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> list[dict]:
    return [R.payload(r) for r in await R.fresh(session, user)]


@router.post("/{reminder_id}/seen")
async def seen(reminder_id: int, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> dict:
    await R.seen(session, user, reminder_id)
    return {"ok": True}


class Snooze(BaseModel):
    minutes: int = Field(10, ge=1, le=1440)


@router.post("/{reminder_id}/snooze")
async def snooze(reminder_id: int, form: Snooze, user: User = Depends(current_user),
                 session: AsyncSession = Depends(get_session)) -> dict:
    return R.payload(await R.snooze(session, user, reminder_id, form.minutes))


class OfferAnswer(BaseModel):
    accept: bool


@router.post("/offers/{message_id}")
async def answer_offer(message_id: int, form: OfferAnswer, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict:
    """Автор поручения отвечает на предложение помощника: «Да, напомнить» — напоминания ставятся от его имени."""
    from datetime import datetime

    from fastapi import HTTPException

    from .. import chats as C
    from ..models import Chat, Message, Topic
    msg = await session.get(Message, message_id)
    offer = ((msg.extra or {}).get("offer") if msg is not None else None) or {}
    if not offer or offer.get("for") != user.id or msg.deleted_at is not None:
        raise HTTPException(404, "Нет такого предложения")
    if offer.get("status") != "new":
        raise HTTPException(409, "Уже отвечено")
    chat = await session.get(Chat, msg.chat_id)
    topic = await session.get(Topic, msg.topic_id) if msg.topic_id else None
    if form.accept:
        group = R.new_group() if offer.get("any_of") else None
        due = datetime.fromisoformat(offer["due_at"]) if offer.get("due_at") else None
        ids = []
        for t in offer["targets"]:
            target = await session.get(User, t["id"])
            if target is None or target.blocked:
                continue
            r = await R.create(session, target, offer["text"], due, author=user, on_online=bool(offer.get("on_online")),
                               group_key=group, source={"message_id": msg.id, "chat_id": msg.chat_id,
                                                        "topic_id": msg.topic_id}, commit=False)
            await session.flush()
            ids.append(r.id)
        offer = {**offer, "status": "accepted", "reminder_ids": ids}
    else:
        offer = {**offer, "status": "declined"}
    msg.extra = {**(msg.extra or {}), "offer": offer}
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_updated")
    if form.accept:   # получатель уже в портале — сработает сразу
        await R.fire_due(session)
    return {"ok": True, "status": offer["status"]}
