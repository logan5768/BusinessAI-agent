"""Администрирование: QR-приглашения, сотрудники и их устройства, журнал входов."""

import io
from datetime import timedelta

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response as RawResponse
from pydantic import BaseModel, Field
from qrcode.image.pure import PyPNGImage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .. import chats
from .. import tags
from ..company import company
from ..db import get_session
from ..deps import require_admin
from ..membership import sync_memberships
from ..models import AuthEvent, Device, Invite, Setting, User, now
from ..security import new_token
from ..settings import settings
from .auth import log_event

router = APIRouter(prefix="/api/admin", tags=["admin"])


def invite_url(inv: Invite) -> str:
    return f"{settings.public_url}/join/{inv.token}"


def qr_png(data: str) -> bytes:
    buf = io.BytesIO()
    qrcode.make(data, image_factory=PyPNGImage, box_size=10, border=2).save(buf)
    return buf.getvalue()


def invite_payload(inv: Invite) -> dict:
    return {"id": inv.id, "kind": inv.kind, "level": inv.level, "user_id": inv.user_id, "note": inv.note,
            "url": invite_url(inv), "created_at": inv.created_at, "expires_at": inv.expires_at,
            "max_uses": inv.max_uses, "uses": inv.uses, "revoked": inv.revoked, "usable": inv.usable()}


async def create_invite(session: AsyncSession, *, kind: str, level: int, created_by: int | None = None,
                        user_id: int | None = None, hours: float | None = None, max_uses: int | None = None,
                        note: str = "") -> Invite:
    inv = Invite(token=new_token(24), kind=kind, level=level, user_id=user_id, created_by=created_by,
                 expires_at=now() + timedelta(hours=hours) if hours else None, max_uses=max_uses, note=note[:120])
    session.add(inv)
    await session.flush()
    return inv


# --- QR-приглашения -------------------------------------------------------------------

class InviteForm(BaseModel):
    kind: str = Field("group", pattern="^(group|personal)$")
    level: int = Field(1, ge=1, le=2)
    user_id: int | None = None
    hours: float | None = Field(168, gt=0, le=24 * 365)   # по умолчанию неделя
    max_uses: int | None = Field(None, ge=1)
    note: str = ""


@router.post("/invites")
async def new_invite(form: InviteForm, admin: User = Depends(require_admin),
                     session: AsyncSession = Depends(get_session)) -> dict:
    if form.level == 2 and admin.role != "owner":
        raise HTTPException(403, "QR второго уровня выпускает только владелец")
    level = form.level
    if form.kind == "personal":
        user = await session.get(User, form.user_id) if form.user_id else None
        if user is None or user.assistant_level is not None:
            raise HTTPException(404, "Нет такого сотрудника")
        level, form.max_uses = user.level, 1
    inv = await create_invite(session, kind=form.kind, level=level, created_by=admin.id, user_id=form.user_id,
                              hours=form.hours, max_uses=form.max_uses, note=form.note)
    await session.commit()
    return invite_payload(inv)


@router.get("/invites")
async def list_invites(admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)) -> list:
    rows = (await session.scalars(select(Invite).where(Invite.kind != "owner").order_by(Invite.id.desc()))).all()
    return [invite_payload(i) for i in rows if admin.role == "owner" or i.level == 1]


@router.get("/invites/{invite_id}/qr.png")
async def invite_qr(invite_id: int, admin: User = Depends(require_admin),
                    session: AsyncSession = Depends(get_session)) -> RawResponse:
    inv = await session.get(Invite, invite_id)
    if inv is None or (inv.level == 2 and admin.role != "owner"):
        raise HTTPException(404, "Нет такого приглашения")
    return RawResponse(qr_png(invite_url(inv)), media_type="image/png", headers={"Cache-Control": "no-store"})


@router.delete("/invites/{invite_id}")
async def revoke_invite(invite_id: int, admin: User = Depends(require_admin),
                        session: AsyncSession = Depends(get_session)) -> dict:
    inv = await session.get(Invite, invite_id)
    if inv is None or (inv.level == 2 and admin.role != "owner"):
        raise HTTPException(404, "Нет такого приглашения")
    inv.revoked = True
    await session.commit()
    return {"ok": True}


# --- сотрудники ------------------------------------------------------------------------

def user_payload(u: User, with_devices: bool = False) -> dict:
    out = {"id": u.id, "full_name": u.full_name, "first_name": u.first_name, "last_name": u.last_name,
           "department": u.department, "phone": u.phone, "tags": u.tags, "level": u.level, "role": u.role,
           "blocked": u.blocked, "created_at": u.created_at, "last_seen_at": u.last_seen_at}
    if with_devices:
        out["devices"] = [{"id": d.id, "user_agent": d.user_agent, "ip": d.ip, "created_at": d.created_at,
                           "last_seen_at": d.last_seen_at} for d in u.devices if d.revoked_at is None]
    return out


@router.get("/users")
async def list_users(admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)) -> list:
    rows = (await session.scalars(select(User).options(selectinload(User.devices))
                                  .where(User.assistant_level.is_(None)).order_by(User.last_name))).all()
    return [user_payload(u, with_devices=True) for u in rows]


class UserPatch(BaseModel):
    department: str | None = None     # тег сотрудника — один
    level: int | None = Field(None, ge=1, le=2)
    role: str | None = Field(None, pattern="^(admin|member)$")
    blocked: bool | None = None


@router.patch("/users/{user_id}")
async def patch_user(user_id: int, form: UserPatch, request: Request, admin: User = Depends(require_admin),
                     session: AsyncSession = Depends(get_session)) -> dict:
    user = await session.get(User, user_id)
    if user is None or user.assistant_level is not None:
        raise HTTPException(404, "Нет такого сотрудника")
    if user.role == "owner" and admin.id != user.id:
        raise HTTPException(403, "Владельца меняет только он сам")
    t = tags.info(form.department) if form.department is not None else None
    owner_only = form.level is not None or form.role is not None or (t and (t["special"] or t["admin"]))
    if owner_only and admin.role != "owner":
        raise HTTPException(403, "Теги с правами, уровень доступа и роли меняет только владелец")
    if form.department is not None:
        if t is None:
            raise HTTPException(422, "Нет такого тега")
        if t["special"] and max(user.level, form.level or 0) < 2:
            raise HTTPException(422, "Тег второго уровня — только у сотрудников второго уровня (вход по QR второго уровня)")
        user.department, user.tags = form.department, []
    if form.level is not None:
        user.level = form.level
    if form.role is not None and user.role != "owner":
        user.role = form.role
    if form.blocked is not None and user.role != "owner":
        user.blocked = form.blocked
        if form.blocked:
            for d in (await session.scalars(select(Device).where(Device.user_id == user.id))).all():
                d.revoked_at = d.revoked_at or now()
    log_event(session, "admin_change", request, user)
    await sync_memberships(session, user)
    await session.commit()
    return user_payload(user)


@router.get("/events")
async def events(limit: int = 200, admin: User = Depends(require_admin),
                 session: AsyncSession = Depends(get_session)) -> list:
    rows = (await session.scalars(select(AuthEvent).order_by(AuthEvent.id.desc()).limit(min(limit, 1000)))).all()
    return [{"id": e.id, "event": e.event, "user_id": e.user_id, "full_name": e.full_name,
             "department": e.department, "ip": e.ip, "user_agent": e.user_agent, "created_at": e.created_at}
            for e in rows]


# --- группы и топики ----------------------------------------------------------------------------

@router.get("/groups")
async def groups(admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)) -> list:
    from ..models import Chat, Topic
    rows = (await session.scalars(select(Chat).where(Chat.kind == "group").order_by(Chat.level, Chat.position))).all()
    out = []
    for c in rows:
        if c.level > 1 and admin.role != "owner" and admin.level < 2:
            continue
        ts = (await session.scalars(select(Topic).where(Topic.chat_id == c.id).order_by(Topic.position))).all()
        out.append({"id": c.id, "title": c.title, "icon": c.icon, "level": c.level,
                    "topics": [chats.topic_payload(t) for t in ts]})
    return out


class GroupForm(BaseModel):
    title: str
    level: int = Field(1, ge=1, le=2)
    icon: str | None = None


@router.post("/groups")
async def new_group(form: GroupForm, admin: User = Depends(require_admin),
                    session: AsyncSession = Depends(get_session)) -> dict:
    if admin.role != "owner":
        raise HTTPException(403, "Группы создаёт владелец")
    chat = await chats.create_group(session, form.title, form.level)
    if form.icon:
        chat = await chats.update_group(session, chat, icon=form.icon)
    return {"id": chat.id, "title": chat.title, "level": chat.level, "icon": chat.icon}


class GroupPatch(BaseModel):
    title: str | None = None
    icon: str | None = None


async def managed_group(session: AsyncSession, admin: User, chat_id: int):
    from ..models import Chat
    chat = await session.get(Chat, chat_id)
    if chat is None or chat.kind != "group" or (chat.level > 1 and admin.level < 2 and admin.role != "owner"):
        raise HTTPException(404, "Нет такой группы")
    return chat


@router.patch("/groups/{chat_id}")
async def patch_group(chat_id: int, form: GroupPatch, admin: User = Depends(require_admin),
                      session: AsyncSession = Depends(get_session)) -> dict:
    chat = await chats.update_group(session, await managed_group(session, admin, chat_id), form.title, form.icon)
    return {"id": chat.id, "title": chat.title, "level": chat.level, "icon": chat.icon}


class TopicForm(BaseModel):
    title: str | None = None
    icon: str | None = None
    pinned: bool | None = None
    write_tags: list[str] | None = None
    inbox_tags: list[str] | None = None
    assistant: bool | None = None
    loud: bool | None = None
    department: bool | None = None   # топик отдела: цветной шарик и тег с таким же названием


@router.post("/groups/{chat_id}/topics")
async def new_topic(chat_id: int, form: TopicForm, admin: User = Depends(require_admin),
                    session: AsyncSession = Depends(get_session)) -> dict:
    chat = await managed_group(session, admin, chat_id)
    t = await chats.create_topic(session, chat, form.title or "", write_tags=form.write_tags or [],
                                 inbox_tags=form.inbox_tags or [], assistant=bool(form.assistant), loud=bool(form.loud),
                                 icon=None if form.department else form.icon)
    if form.department:
        await tags.ensure_department(session, t.title, special_=chat.level > 1)
        await _tags_changed(session)
        await chats.notify_structure(session, chat)
    return chats.topic_payload(t)


class TopicOrder(BaseModel):
    ids: list[int]


@router.put("/groups/{chat_id}/topics/order")
async def order_topics(chat_id: int, form: TopicOrder, admin: User = Depends(require_admin),
                       session: AsyncSession = Depends(get_session)) -> dict:
    """Порядок топиков, как его выставил администратор, — у всех сотрудников."""
    chat = await managed_group(session, admin, chat_id)
    await chats.reorder_topics(session, chat, form.ids)
    return {"ok": True}


@router.patch("/topics/{topic_id}")
async def patch_topic(topic_id: int, form: TopicForm, admin: User = Depends(require_admin),
                      session: AsyncSession = Depends(get_session)) -> dict:
    from ..models import Topic
    t = await session.get(Topic, topic_id)
    if t is None:
        raise HTTPException(404, "Нет такого топика")
    chat = await managed_group(session, admin, t.chat_id)
    changes = form.model_dump()
    dept = changes.pop("department")
    tag = next((n for n in tags.departments() if tags.department_color(t.title) is not None
                and n.casefold() == t.title.casefold()), None)
    if tag and changes.get("title") and changes["title"].strip() != t.title:
        await tags.update(session, tag, name=changes["title"])   # тег отдела — вместе с топиком
        await session.refresh(t)
    t = await chats.update_topic(session, t, **changes)
    if dept:
        await tags.ensure_department(session, t.title, special_=chat.level > 1)
        await _tags_changed(session)
        await chats.notify_structure(session, chat)
    return chats.topic_payload(t)


# --- теги ---------------------------------------------------------------------------------------

class TagForm(BaseModel):
    name: str | None = None
    special: bool | None = None      # второй уровень доступа
    admin: bool | None = None        # право редактировать портал
    color: int | None = None


def _tag_rights(admin: User, *rights) -> None:
    if any(rights) and admin.role != "owner":
        raise HTTPException(403, "Теги с правами (второй уровень, редактирование портала) создаёт и меняет только владелец")


@router.post("/tags")
async def new_tag(form: TagForm, admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)) -> dict:
    _tag_rights(admin, form.special, form.admin)
    await tags.create(session, form.name or "", bool(form.special), bool(form.admin))
    await _tags_changed(session)
    return {"tags": tags.all_tags()}


@router.patch("/tags/{name}")
async def patch_tag(name: str, form: TagForm, admin: User = Depends(require_admin),
                    session: AsyncSession = Depends(get_session)) -> dict:
    t = tags.info(name) or {}
    _tag_rights(admin, t.get("special"), t.get("admin"), form.special, form.admin)
    await tags.update(session, name, name=form.name, color=form.color, special_=form.special, admin=form.admin)
    await _tags_changed(session)
    return {"tags": tags.all_tags()}


@router.delete("/tags/{name}")
async def delete_tag(name: str, admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)) -> dict:
    t = tags.info(name) or {}
    _tag_rights(admin, t.get("special"), t.get("admin"))
    await tags.delete(session, name)
    await _tags_changed(session)
    return {"tags": tags.all_tags()}


async def _tags_changed(session: AsyncSession) -> None:
    """Цвета и названия тегов видят все: обновить группы и списки."""
    from ..hub import hub
    await hub.to_users(hub.online_users(), {"type": "tags_changed"})


@router.delete("/groups/{chat_id}")
async def remove_group(chat_id: int, admin: User = Depends(require_admin),
                       session: AsyncSession = Depends(get_session)) -> dict:
    """Удалить группу со всем содержимым — только владелец компании."""
    from ..models import Chat
    if admin.role != "owner":
        raise HTTPException(403, "Удалять группы может только владелец")
    chat = await session.get(Chat, chat_id)
    if chat is None or chat.kind != "group":
        raise HTTPException(404, "Нет такой группы")
    await chats.delete_group(session, chat)
    return {"ok": True}


@router.delete("/topics/{topic_id}")
async def remove_topic(topic_id: int, admin: User = Depends(require_admin),
                       session: AsyncSession = Depends(get_session)) -> dict:
    from ..models import Topic
    t = await session.get(Topic, topic_id)
    if t is None:
        raise HTTPException(404, "Нет такого топика")
    await managed_group(session, admin, t.chat_id)
    if t.system:
        raise HTTPException(403, "Системный топик удалить нельзя")
    await chats.delete_topic(session, t)
    return {"ok": True}


# --- оформление для всей компании ------------------------------------------------------

class LookForm(BaseModel):
    festive: bool


@router.patch("/look")
async def company_look(form: LookForm, admin: User = Depends(require_admin),
                       session: AsyncSession = Depends(get_session)) -> dict:
    """Разрешить или выключить новогоднее оформление у всех сотрудников."""
    row = await session.get(Setting, "festive")
    value = "on" if form.festive else "off"
    if row is None:
        session.add(Setting(key="festive", value=value))
    else:
        row.value = value
    await session.commit()
    await _tags_changed(session)          # все клиенты перечитают /api/company
    return {"festive": form.festive}
