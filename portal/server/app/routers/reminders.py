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
