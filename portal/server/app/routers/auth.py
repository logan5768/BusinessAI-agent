"""Вход: регистрация по QR, новое устройство по коду, устройства, выход."""

import re
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tags
from ..company import company
from ..db import get_session
from ..deps import current_device, current_user, optional_device
from ..membership import deliver_login_code, sync_memberships
from ..models import AuthEvent, Device, Invite, LinkCode, LinkRequest, Setting, User, now
from ..security import (COOKIE, COOKIE_MAX_AGE, RateLimit, check_csrf, client_ip, hash_token, new_code,
                        new_token, user_agent)
from ..settings import settings

router = APIRouter(prefix="/api", tags=["auth"])

join_limit = RateLimit(10, 60)
link_start_limit = RateLimit(5, 60)
link_confirm_limit = RateLimit(10, 60)

LINK_TTL = timedelta(minutes=5)
LINK_ATTEMPTS = 5


# --- общее ------------------------------------------------------------------------

def clean_name(value: str, what: str) -> str:
    name = " ".join((value or "").split())
    if not 1 <= len(name) <= 40 or not re.search(r"[^\W\d_]", name):
        raise HTTPException(422, f"Проверьте {what}")
    return name


def norm(value: str) -> str:
    return " ".join(value.casefold().replace("ё", "е").split())


async def new_device(session: AsyncSession, user: User, request: Request, response: Response) -> Device:
    token = new_token()
    user.last_seen_at = now()
    device = Device(user_id=user.id, token_hash=hash_token(token),
                    user_agent=user_agent(request), ip=client_ip(request))
    session.add(device)
    await session.flush()
    response.set_cookie(COOKIE, token, max_age=COOKIE_MAX_AGE, httponly=True,
                        secure=settings.cookie_secure, samesite="lax", path="/")
    return device


def log_event(session: AsyncSession, event: str, request: Request, user: User | None = None,
              device: Device | None = None, invite: Invite | None = None) -> None:
    session.add(AuthEvent(
        event=event, user_id=user.id if user else None, device_id=device.id if device else None,
        invite_id=invite.id if invite else None, full_name=user.full_name if user else "",
        department=(user.department or "") if user else "", ip=client_ip(request), user_agent=user_agent(request),
    ))


def me_payload(user: User, device: Device | None = None) -> dict:
    return {
        "id": user.id, "first_name": user.first_name, "last_name": user.last_name, "full_name": user.full_name,
        "department": user.department, "phone": user.phone, "tags": user.tags, "level": user.level, "role": user.role, "admin": user.is_admin,
        "device_id": device.id if device else None,
    }


async def festive_allowed(session: AsyncSession) -> bool:
    """Новогоднее оформление: администратор может выключить его для всей компании."""
    row = await session.get(Setting, "festive")
    return not (row and row.value == "off")


@router.get("/company")
async def company_info(session: AsyncSession = Depends(get_session)) -> dict:
    return {
        "name": company.name,
        "departments": tags.departments(),
        "special_tags": tags.special(),
        "tags": tags.all_tags(),
        "assistants": {lvl: {"name": a.name, "emoji": a.emoji} for lvl, a in company.assistants.items()},
        "links": [{"name": n.strip(), "url": u.strip().rstrip("/")} for n, u in settings.links],
        "demo": settings.demo,
        "festive": await festive_allowed(session),
    }


# --- регистрация по QR ------------------------------------------------------------

async def _invite(session: AsyncSession, token: str) -> Invite:
    inv = await session.scalar(select(Invite).where(Invite.token == token))
    if inv is None or not inv.usable():
        raise HTTPException(404, "Приглашение недействительно или истекло. Попросите администратора новый QR-код.")
    return inv


@router.get("/join/{token}")
async def join_info(token: str, session: AsyncSession = Depends(get_session),
                    device: Device | None = Depends(optional_device)) -> dict:
    inv = await _invite(session, token)
    info = {"kind": inv.kind, "level": inv.level, "company": company.name,
            "departments": tags.departments() if inv.level >= 2 else tags.public(), "logged_in_as": device.user.full_name if device else None}
    if inv.kind == "personal":
        user = await session.get(User, inv.user_id)
        info["user_name"] = user.full_name if user else ""
    return info


class JoinForm(BaseModel):
    first_name: str = ""
    last_name: str = ""
    department: str | None = None


@router.post("/join/{token}")
async def join(token: str, form: JoinForm, request: Request, response: Response,
               session: AsyncSession = Depends(get_session),
               device: Device | None = Depends(optional_device)) -> dict:
    check_csrf(request)
    join_limit.hit(client_ip(request))
    inv = await _invite(session, token)

    # Уже вошедший сотрудник открыл QR второго уровня — повышаем уровень, новый аккаунт не нужен.
    if device is not None and inv.kind == "group":
        user = device.user
        if inv.level > user.level:
            user.level = inv.level
            inv.uses += 1
            log_event(session, "level_up", request, user, device, inv)
            await sync_memberships(session, user)
            await session.commit()
        return {"ok": True, "me": me_payload(user, device), "upgraded": True}

    if inv.kind == "personal":
        user = await session.get(User, inv.user_id)
        if user is None or user.blocked:
            raise HTTPException(404, "Приглашение недействительно.")
        event = "personal_qr"
    else:
        first = clean_name(form.first_name, "имя")
        last = clean_name(form.last_name, "фамилию")
        dept = form.department
        if inv.kind == "group" and not dept:
            raise HTTPException(422, "Выберите тег из списка")
        if dept:
            tags.check_take(dept, inv.level, "owner" if inv.kind == "owner" else "member")
        user = User(first_name=first, last_name=last, department=dept or None, level=inv.level,
                    role="owner" if inv.kind == "owner" else "member", tags=[])
        session.add(user)
        await session.flush()
        event = "owner" if inv.kind == "owner" else "register"

    inv.uses += 1
    dev = await new_device(session, user, request, response)
    log_event(session, event, request, user, dev, inv)
    await sync_memberships(session, user)
    await session.commit()
    return {"ok": True, "me": me_payload(user, dev)}


# --- новое устройство по коду -----------------------------------------------------

class LinkStart(BaseModel):
    first_name: str
    last_name: str


@router.post("/auth/link/start")
async def link_start(form: LinkStart, request: Request, session: AsyncSession = Depends(get_session)) -> dict:
    """Ответ одинаковый, есть такой сотрудник или нет — чтобы нельзя было перебирать имена."""
    check_csrf(request)
    link_start_limit.hit(client_ip(request))
    first, last = norm(form.first_name), norm(form.last_name)
    req = LinkRequest(public_id=new_token(16), ip=client_ip(request), user_agent=user_agent(request),
                      expires_at=now() + LINK_TTL)
    session.add(req)
    await session.flush()
    users = (await session.scalars(select(User).where(User.blocked.is_(False), User.assistant_level.is_(None)))).all()
    for user in users:
        if norm(user.first_name) == first and norm(user.last_name) == last:
            has_device = await session.scalar(
                select(func.count()).select_from(Device).where(Device.user_id == user.id, Device.revoked_at.is_(None)))
            if has_device:
                code = new_code()
                session.add(LinkCode(request_id=req.id, user_id=user.id, code=code))
                await deliver_login_code(session, user, req, code)
    await session.commit()
    return {"request_id": req.public_id, "expires_in": int(LINK_TTL.total_seconds())}


class LinkConfirm(BaseModel):
    request_id: str
    code: str


@router.post("/auth/link/confirm")
async def link_confirm(form: LinkConfirm, request: Request, response: Response,
                       session: AsyncSession = Depends(get_session)) -> dict:
    check_csrf(request)
    link_confirm_limit.hit(client_ip(request))
    req = await session.scalar(select(LinkRequest).where(LinkRequest.public_id == form.request_id))
    if req is None or req.done or req.expires_at < now() or req.attempts >= LINK_ATTEMPTS:
        raise HTTPException(400, "Код устарел. Запросите новый.")
    req.attempts += 1
    match = await session.scalar(select(LinkCode).where(LinkCode.request_id == req.id,
                                                        LinkCode.code == form.code.strip()))
    if match is None:
        await session.commit()
        raise HTTPException(400, "Неверный код.")
    user = await session.get(User, match.user_id)
    if user is None or user.blocked:
        raise HTTPException(400, "Неверный код.")
    req.done = True
    dev = await new_device(session, user, request, response)
    log_event(session, "link_device", request, user, dev)
    await session.commit()
    return {"ok": True, "me": me_payload(user, dev)}


# --- я и мои устройства -------------------------------------------------------------

@router.get("/me")
async def me(device: Device = Depends(current_device)) -> dict:
    return me_payload(device.user, device)


class MePatch(BaseModel):
    department: str | None = None    # свой тег — один
    phone: str | None = None         # рабочий телефон; "" — убрать


@router.patch("/me")
async def patch_me(form: MePatch, request: Request, device: Device = Depends(current_device),
                   session: AsyncSession = Depends(get_session)) -> dict:
    """Сотрудник сам выбирает себе один тег из доступных: второго уровня — если вошёл по QR второго
    уровня, с правом редактировать портал — только владелец и администраторы."""
    check_csrf(request)
    user = await session.get(User, device.user_id)
    if form.department is not None:
        tags.check_take(form.department, user.level, user.role)
        user.department, user.tags = form.department, []
    if form.phone is not None:
        phone = " ".join(form.phone.split())
        if phone and not re.fullmatch(r"\+?[\d\s()\-]{5,24}", phone):
            raise HTTPException(422, "Телефон: только цифры, пробелы, скобки, дефис и «+» в начале")
        user.phone = phone or None
    await session.commit()
    return me_payload(user, device)


@router.get("/devices")
async def devices(device: Device = Depends(current_device), session: AsyncSession = Depends(get_session)) -> list:
    rows = (await session.scalars(select(Device).where(Device.user_id == device.user_id, Device.revoked_at.is_(None))
                                  .order_by(Device.last_seen_at.desc()))).all()
    return [{"id": d.id, "user_agent": d.user_agent, "ip": d.ip, "created_at": d.created_at,
             "last_seen_at": d.last_seen_at, "current": d.id == device.id} for d in rows]


@router.delete("/devices/{device_id}")
async def revoke_device(device_id: int, request: Request, response: Response,
                        device: Device = Depends(current_device), session: AsyncSession = Depends(get_session)) -> dict:
    target = await session.get(Device, device_id)
    if target is None or target.user_id != device.user_id:
        raise HTTPException(404, "Нет такого устройства")
    target.revoked_at = now()
    log_event(session, "logout", request, device.user, target)
    await session.commit()
    if target.id == device.id:
        response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/auth/logout")
async def logout(request: Request, response: Response, device: Device = Depends(current_device),
                 session: AsyncSession = Depends(get_session)) -> dict:
    device.revoked_at = now()
    log_event(session, "logout", request, device.user, device)
    await session.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}
