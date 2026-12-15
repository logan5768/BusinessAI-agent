"""Подписка на push и настройки уведомлений по чатам и топикам."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .. import chats as C
from .. import push
from ..db import get_session
from ..deps import current_device, current_user
from ..models import Device, User

router = APIRouter(prefix="/api", tags=["notify"])


@router.get("/push/key")
async def push_key(session: AsyncSession = Depends(get_session)) -> dict:
    _, public = await push.vapid(session)
    return {"key": public}


class Subscription(BaseModel):
    endpoint: str
    keys: dict[str, str]


@router.post("/push/subscribe")
async def subscribe(sub: Subscription, device: Device = Depends(current_device),
                    session: AsyncSession = Depends(get_session)) -> dict:
    if not sub.endpoint.startswith("https://") or not {"p256dh", "auth"} <= set(sub.keys):
        raise HTTPException(422, "Неверная подписка")
    d = await session.get(Device, device.id)
    d.push_subscription = {"endpoint": sub.endpoint, "keys": sub.keys}
    await session.commit()
    return {"ok": True}


@router.delete("/push/subscribe")
async def unsubscribe(device: Device = Depends(current_device), session: AsyncSession = Depends(get_session)) -> dict:
    d = await session.get(Device, device.id)
    d.push_subscription = None
    await session.commit()
    return {"ok": True}


class NotifyForm(BaseModel):
    topic_id: int | None = None
    push: bool | None = None   # None — вернуть как по умолчанию


@router.put("/chats/{chat_id}/notify")
async def set_notify(chat_id: int, form: NotifyForm, user: User = Depends(current_user),
                     session: AsyncSession = Depends(get_session)) -> dict:
    chat = await C.membership(session, user, chat_id)
    topic = await C.get_topic(session, chat, form.topic_id) if form.topic_id or chat.kind == "group" else None
    rs = await C.read_state(session, user.id, chat.id, topic.id if topic else 0)
    rs.push = form.push
    await session.commit()
    return {"push": await push.effective_push(session, user, chat, topic)}
