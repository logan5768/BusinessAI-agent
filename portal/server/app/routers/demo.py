"""Вход в демо-портал без QR: выбор сотрудника на первом экране. Работает только при PORTAL_DEMO=1."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from .. import demo
from ..db import get_session
from ..models import User
from ..security import check_csrf
from ..settings import settings
from .auth import log_event, me_payload, new_device

router = APIRouter(prefix="/api/demo", tags=["demo"])


def _enabled() -> None:
    if not settings.demo:
        raise HTTPException(404, "Демо-режим выключен")


@router.get("")
async def people(session: AsyncSession = Depends(get_session)) -> dict:
    _enabled()
    return {"people": demo.people_payload(await demo.demo_people(session))}


@router.post("/login/{user_id}")
async def login(user_id: int, request: Request, response: Response,
                session: AsyncSession = Depends(get_session)) -> dict:
    _enabled()
    check_csrf(request)
    user = await session.get(User, user_id)
    if user is None or user not in await demo.demo_people(session):
        raise HTTPException(404, "Нет такого сотрудника")
    device = await new_device(session, user, request, response)
    log_event(session, "demo", request, user, device)
    await session.commit()
    return {"ok": True, "me": me_payload(user, device)}
