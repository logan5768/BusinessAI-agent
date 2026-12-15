"""Push-уведомления (Web Push, VAPID).

По умолчанию push приходит из: топика своего отдела, «громких» топиков (оповещения), личных чатов,
чатов с ИИ помощником и служебного чата; а ещё — когда отвечают на ваше сообщение или упоминают @вас.
Остальные топики молчат: непрочитанное считается, push нет. Любой чат и топик можно включить
или заглушить вручную (ReadState.push). Если вкладка портала открыта и активна, уведомление
не показывает сам браузер (service worker).
"""

import asyncio
import base64
import json
import logging
import os

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid
from pywebpush import WebPushException, webpush
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import chats as C
from .company import company
from .models import Chat, Device, Message, ReadState, Setting, Topic, User
from .settings import settings

log = logging.getLogger(__name__)

_vapid: tuple[Vapid, str] | None = None


async def vapid(session: AsyncSession) -> tuple[Vapid, str]:
    """(ключ для подписи, публичный ключ для браузера). Создаётся один раз и хранится в базе."""
    global _vapid
    if _vapid is not None:
        return _vapid
    row = await session.get(Setting, "vapid_private_pem")
    if row is None:
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        row = Setting(key="vapid_private_pem", value=pem)
        session.add(row)
        await session.commit()
    v = Vapid.from_pem(row.value.encode())
    raw = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    _vapid = (v, base64.urlsafe_b64encode(raw).rstrip(b"=").decode())
    return _vapid


def default_push(user: User, chat: Chat, topic: Topic | None) -> bool:
    if chat.kind != "group":
        return True
    if topic is None:
        return False
    if topic.loud:
        return True
    if topic.inbox_tags and C.has_tag(user, topic.inbox_tags):
        return True
    work = company.departments.get(user.department or "")
    return bool(work) and _norm(topic.title) == _norm(work)


def _norm(s: str) -> str:
    return " ".join(s.casefold().replace("ё", "е").split())


async def effective_push(session: AsyncSession, user: User, chat: Chat, topic: Topic | None) -> bool:
    rs = await session.get(ReadState, (user.id, chat.id, topic.id if topic else 0))
    if rs is not None and rs.push is not None:
        return rs.push
    return default_push(user, chat, topic)


async def _addressed_to(session: AsyncSession, user: User, msg: Message) -> bool:
    """Ответ на сообщение пользователя или упоминание @Имя."""
    if msg.reply_to_id:
        reply = await session.get(Message, msg.reply_to_id)
        if reply is not None and reply.sender_id == user.id:
            return True
    text = f" {(msg.text or '').casefold()} "
    return any(f"@{name.casefold()}" in text for name in (user.full_name, user.first_name) if name)


def send_webpush(subscription: dict, data: dict, signer: Vapid) -> None:
    """Отправка одного push (синхронно — вызывается в потоке). Отдельная функция для тестов."""
    webpush(subscription_info=subscription, data=json.dumps(data, ensure_ascii=False),
            vapid_private_key=signer, vapid_claims={"sub": os.environ.get("VAPID_SUBJECT") or settings.public_url},
            ttl=24 * 3600)


async def notify_user(session: AsyncSession, user: User, data: dict) -> int:
    devices = (await session.scalars(select(Device).where(Device.user_id == user.id, Device.revoked_at.is_(None),
                                                          Device.push_subscription.is_not(None)))).all()
    if not devices:
        return 0
    signer, _ = await vapid(session)
    sent = 0
    for d in devices:
        try:
            await asyncio.to_thread(send_webpush, d.push_subscription, data, signer)
            sent += 1
        except WebPushException as e:
            status = getattr(e.response, "status_code", None)
            if status in (404, 410):  # подписка больше не действует
                d.push_subscription = None
            log.info("push failed: user=%s device=%s status=%s", user.id, d.id, status)
        except Exception:  # noqa: BLE001 — push не должен ломать отправку сообщения
            log.exception("push failed: user=%s device=%s", user.id, d.id)
    await session.commit()
    return sent


def _preview(msg: Message) -> str:
    if msg.kind == "media":
        return ("📎 " + msg.text) if msg.text else "📎 Вложение"
    return {"sticker": "Стикер", "poll": f"📊 {msg.text}"}.get(msg.kind, msg.text)[:200]


async def on_message(session: AsyncSession, msg: Message, chat: Chat, topic: Topic | None) -> None:
    members = await C.names(session, await C.chat_member_ids(session, chat.id))
    sender = members.get(msg.sender_id)
    title = chat.title
    if chat.kind == "dm":
        title = sender.full_name if sender else "Личный чат"
    elif topic is not None:
        title = f"{chat.title} › {topic.title}"
    body = _preview(msg)
    if sender and chat.kind != "dm":
        body = f"{sender.full_name}: {body}"
    url = f"/chat/{chat.id}" + (f"?topic={topic.id}" if topic else "")
    for user in members.values():
        if user.id == msg.sender_id or user.assistant_level is not None or user.blocked:
            continue
        if not C.inbox_visible(user, topic, msg):
            continue
        if not (await effective_push(session, user, chat, topic) or await _addressed_to(session, user, msg)):
            continue
        await notify_user(session, user, {"title": title, "body": body, "url": url,
                                          "tag": f"chat-{chat.id}-{topic.id if topic else 0}"})


C.message_hooks.append(on_message)
