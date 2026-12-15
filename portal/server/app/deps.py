from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .db import get_session
from .models import Device, User, now
from .security import COOKIE, check_csrf, hash_token

SEEN_EVERY = timedelta(minutes=1)  # как часто обновлять «был в сети»


async def current_device(request: Request, session: AsyncSession = Depends(get_session)) -> Device:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "not logged in")
    device = await session.scalar(
        select(Device).options(selectinload(Device.user)).where(Device.token_hash == hash_token(token))
    )
    if device is None or device.revoked_at is not None or device.user.blocked:
        raise HTTPException(401, "not logged in")
    check_csrf(request)
    t = now()
    if t - device.last_seen_at > SEEN_EVERY:
        device.last_seen_at = t
        device.user.last_seen_at = t
        await session.commit()
    return device


async def optional_device(request: Request, session: AsyncSession = Depends(get_session)) -> Device | None:
    try:
        return await current_device(request, session)
    except HTTPException:
        return None


async def current_user(device: Device = Depends(current_device)) -> User:
    return device.user


async def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "admins only")
    return user


async def require_owner(user: User = Depends(current_user)) -> User:
    if user.role != "owner":
        raise HTTPException(403, "owner only")
    return user
