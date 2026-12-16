"""Вложения и файлы, реакции, опросы, закрепы, пересылка, поиск."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import chats as C
from .. import emoji, media, preview
from ..db import get_session
from ..deps import current_user
from ..hub import hub
from ..models import Attachment, ChatMember, Message, Pin, PollVote, Reaction, Topic, User
from ..storage import storage

router = APIRouter(prefix="/api", tags=["features"])


async def visible_message(session: AsyncSession, user: User, message_id: int):
    """Сообщение, которое пользователь видит: участник чата, не удалено, не чужое в топике-приёме."""
    msg = await session.get(Message, message_id)
    if msg is None or msg.deleted_at is not None:
        raise HTTPException(404, "Нет такого сообщения")
    chat = await C.membership(session, user, msg.chat_id)
    topic = await session.get(Topic, msg.topic_id) if msg.topic_id else None
    if not C.inbox_visible(user, topic, msg):
        raise HTTPException(404, "Нет такого сообщения")
    return msg, chat, topic


@router.get("/goto")
async def goto(m: int | None = None, a: int | None = None, user: User = Depends(current_user),
               session: AsyncSession = Depends(get_session)) -> dict:
    """Ссылка на источник (в ответах помощника): сообщение (m) или файл (a) → где его открыть.
    Только если сотрудник сам видит это сообщение; иначе — 404, как будто его нет."""
    if a:
        att = await session.get(Attachment, a)
        m = att.message_id if att else None
    if not m:
        raise HTTPException(404, "Нет такого сообщения")
    msg, chat, topic = await visible_message(session, user, m)
    return {"chat_id": chat.id, "topic_id": topic.id if topic else None, "message_id": msg.id}


async def payload(session: AsyncSession, msg: Message, user: User) -> dict:
    return (await C.messages_payload(session, [msg], user.id))[0]


# --- вложения -------------------------------------------------------------------------------

@router.post("/chats/{chat_id}/media")
async def send_media(chat_id: int, files: list[UploadFile] = File(...), text: str = Form(""),
                     topic_id: int | None = Form(None), reply_to_id: int | None = Form(None),
                     voice: bool = Form(False), duration: float | None = Form(None),
                     user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> dict:
    chat = await C.membership(session, user, chat_id)
    topic = await C.get_topic(session, chat, topic_id)
    if not C.can_write(user, chat, topic):
        raise HTTPException(403, "В этот топик пишут только назначенные сотрудники")
    if not 1 <= len(files) <= media.MAX_FILES:
        raise HTTPException(422, f"От 1 до {media.MAX_FILES} файлов за раз")
    level = await C.storage_level(session, chat)
    atts: list[Attachment] = []
    try:
        for i, f in enumerate(files):
            atts.append(await media.accept(f, level, user.id, voice=voice and len(files) == 1,
                                           duration=duration, position=i))
    except BaseException:
        for a in atts:
            storage.delete(a.level, a.key)
            storage.delete(a.level, a.thumb_key)
        raise
    msg = await C.send_message(session, user, chat, topic, text=text, kind="media", reply_to_id=reply_to_id,
                               attachments=atts, check=False)
    return await payload(session, msg, user)


@router.get("/files/{attachment_id}")
async def get_file(attachment_id: int, thumb: bool = False, download: bool = False,
                   user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> FileResponse:
    att = await session.get(Attachment, attachment_id)
    if att is None or att.message_id is None:
        raise HTTPException(404, "Нет такого файла")
    await visible_message(session, user, att.message_id)
    key = att.thumb_key if thumb and att.thumb_key else att.key
    path = storage.path(att.level, key)
    if not path.exists():
        raise HTTPException(404, "Файл не найден")
    inline = not download and (att.kind in ("photo", "video", "voice") or preview.kind(att.filename, att.mime) == "pdf")
    return FileResponse(path, media_type="image/jpeg" if key == att.thumb_key and thumb else att.mime,
                        filename=att.filename, content_disposition_type="inline" if inline else "attachment",
                        headers={"Cache-Control": "private, max-age=86400"})


@router.get("/files/{attachment_id}/preview")
async def file_preview(attachment_id: int, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict:
    """Содержимое документа для просмотра в портале (таблица или текст)."""
    att = await session.get(Attachment, attachment_id)
    if att is None or att.message_id is None:
        raise HTTPException(404, "Нет такого файла")
    await visible_message(session, user, att.message_id)
    k = preview.kind(att.filename, att.mime)
    if k in (None, "pdf"):
        return {"kind": k or "none"}
    path = storage.path(att.level, att.key)
    if not path.exists() or att.size > 20 * 1024 * 1024:
        return {"kind": "none"}
    return preview.build(att.filename, path.read_bytes())


# --- реакции --------------------------------------------------------------------------------

# быстрые реакции в меню сообщения; через «+» — любое эмодзи из набора портала
REACTIONS = ("👍", "❤️", "😂", "😮", "😢", "🙏", "🔥", "👏", "✅", "🎉")


@router.get("/reactions")
async def reactions() -> dict:
    return {"reactions": list(REACTIONS)}


class ReactForm(BaseModel):
    emoji: str


@router.post("/messages/{message_id}/react")
async def react(message_id: int, form: ReactForm, user: User = Depends(current_user),
                session: AsyncSession = Depends(get_session)) -> dict:
    if form.emoji not in REACTIONS and not emoji.known(form.emoji):
        raise HTTPException(422, "Нет такой реакции")
    msg, chat, topic = await visible_message(session, user, message_id)
    existing = await session.get(Reaction, (msg.id, user.id, form.emoji))
    if existing:
        await session.delete(existing)
    else:
        session.add(Reaction(message_id=msg.id, user_id=user.id, emoji=form.emoji))
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_updated")
    return await payload(session, msg, user)


# --- опросы ----------------------------------------------------------------------------------

class PollForm(BaseModel):
    topic_id: int | None = None
    question: str = Field(..., min_length=1, max_length=300)
    options: list[str] = Field(..., min_length=2, max_length=12)
    anonymous: bool = False
    multiple: bool = False


@router.post("/chats/{chat_id}/polls")
async def create_poll(chat_id: int, form: PollForm, user: User = Depends(current_user),
                      session: AsyncSession = Depends(get_session)) -> dict:
    options = [o.strip()[:100] for o in form.options if o.strip()]
    if len(options) < 2:
        raise HTTPException(422, "Нужно хотя бы два варианта")
    chat = await C.membership(session, user, chat_id)
    topic = await C.get_topic(session, chat, form.topic_id)
    msg = await C.send_message(session, user, chat, topic, kind="poll", text=form.question.strip(),
                               extra={"options": options, "anonymous": form.anonymous,
                                      "multiple": form.multiple, "closed": False})
    return await payload(session, msg, user)


class VoteForm(BaseModel):
    options: list[int] = Field(default_factory=list)   # пусто — отозвать голос


@router.post("/messages/{message_id}/vote")
async def vote(message_id: int, form: VoteForm, user: User = Depends(current_user),
               session: AsyncSession = Depends(get_session)) -> dict:
    msg, chat, topic = await visible_message(session, user, message_id)
    extra = msg.extra or {}
    if msg.kind != "poll" or extra.get("closed"):
        raise HTTPException(400, "Опрос закрыт")
    opts = sorted(set(form.options))
    if any(not 0 <= o < len(extra.get("options", [])) for o in opts) or (len(opts) > 1 and not extra.get("multiple")):
        raise HTTPException(422, "Неверный вариант")
    await session.execute(delete(PollVote).where(PollVote.message_id == msg.id, PollVote.user_id == user.id))
    for o in opts:
        session.add(PollVote(message_id=msg.id, user_id=user.id, option=o))
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_updated")
    return await payload(session, msg, user)


@router.post("/messages/{message_id}/close-poll")
async def close_poll(message_id: int, user: User = Depends(current_user),
                     session: AsyncSession = Depends(get_session)) -> dict:
    msg, chat, topic = await visible_message(session, user, message_id)
    if msg.kind != "poll" or (msg.sender_id != user.id and not user.is_admin):
        raise HTTPException(403, "Закрыть опрос может только автор")
    msg.extra = {**(msg.extra or {}), "closed": True}
    await session.commit()
    await C.broadcast(session, chat, topic, msg, "message_updated")
    return await payload(session, msg, user)


# --- закрепы ---------------------------------------------------------------------------------

def can_pin(user: User, chat) -> bool:
    return chat.kind in ("dm", "assistant") or user.is_admin


@router.post("/messages/{message_id}/pin")
async def pin(message_id: int, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> dict:
    msg, chat, topic = await visible_message(session, user, message_id)
    if not can_pin(user, chat) or (topic is not None and topic.inbox_tags):
        raise HTTPException(403, "Закреплять в группе могут администраторы")
    if not await session.get(Pin, msg.id):
        session.add(Pin(message_id=msg.id, chat_id=chat.id, topic_id=topic.id if topic else 0, pinned_by=user.id))
        await session.commit()
    await hub.to_users(await C.chat_member_ids(session, chat.id),
                       {"type": "pins", "chat_id": chat.id, "topic_id": topic.id if topic else None})
    return {"ok": True}


@router.delete("/messages/{message_id}/pin")
async def unpin(message_id: int, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> dict:
    msg, chat, topic = await visible_message(session, user, message_id)
    if not can_pin(user, chat):
        raise HTTPException(403, "Откреплять в группе могут администраторы")
    p = await session.get(Pin, msg.id)
    if p:
        await session.delete(p)
        await session.commit()
    await hub.to_users(await C.chat_member_ids(session, chat.id),
                       {"type": "pins", "chat_id": chat.id, "topic_id": topic.id if topic else None})
    return {"ok": True}


@router.get("/chats/{chat_id}/pins")
async def pins(chat_id: int, topic_id: int | None = None, user: User = Depends(current_user),
               session: AsyncSession = Depends(get_session)) -> list:
    chat = await C.membership(session, user, chat_id)
    msgs = (await session.scalars(
        select(Message).join(Pin, Pin.message_id == Message.id)
        .where(Pin.chat_id == chat.id, Pin.topic_id == (topic_id or 0), Message.deleted_at.is_(None))
        .order_by(Pin.created_at.desc()))).all()
    return await C.messages_payload(session, list(msgs), user.id)


# --- пересылка -------------------------------------------------------------------------------

class ForwardForm(BaseModel):
    chat_id: int
    topic_id: int | None = None


@router.post("/messages/{message_id}/forward")
async def forward(message_id: int, form: ForwardForm, user: User = Depends(current_user),
                  session: AsyncSession = Depends(get_session)) -> dict:
    msg, src_chat, _ = await visible_message(session, user, message_id)
    if msg.kind in ("service", "poll"):
        raise HTTPException(400, "Это сообщение нельзя переслать")
    dst = await C.membership(session, user, form.chat_id)
    topic = await C.get_topic(session, dst, form.topic_id)
    if not C.can_write(user, dst, topic):
        raise HTTPException(403, "В этот топик пишут только назначенные сотрудники")
    sender = await session.get(User, msg.sender_id) if msg.sender_id else None
    title, _ = await _chat_title(session, user, src_chat)
    level = await C.storage_level(session, dst)
    atts = []
    for a in (await session.scalars(select(Attachment).where(Attachment.message_id == msg.id)
                                    .order_by(Attachment.position))).all():
        # файл копируется в хранилище уровня чата-получателя: «домики» не смешиваются
        atts.append(Attachment(uploader_id=user.id, level=level, kind=a.kind, filename=a.filename, mime=a.mime,
                               size=a.size, key=storage.copy(a.level, a.key, level),
                               thumb_key=storage.copy(a.level, a.thumb_key, level) if a.thumb_key else None,
                               width=a.width, height=a.height, duration=a.duration, position=a.position))
    fwd = msg.forward or {"from": sender.full_name if sender else "", "chat": title}
    new = await C.send_message(session, user, dst, topic, text=msg.text, kind=msg.kind, forward=fwd,
                               extra={k: v for k, v in (msg.extra or {}).items() if k != "hint"} or None,
                               attachments=atts, check=False)
    return await payload(session, new, user)


async def _chat_title(session, user, chat):
    from .chats import chat_title
    return await chat_title(session, user, chat)


# --- поиск -----------------------------------------------------------------------------------

@router.get("/search")
async def search(q: str, chat_id: int | None = None, limit: int = 50, user: User = Depends(current_user),
                 session: AsyncSession = Depends(get_session)) -> list:
    q = " ".join(q.split())
    if len(q) < 2:
        return []
    chat_ids = list((await session.scalars(select(ChatMember.chat_id).where(ChatMember.user_id == user.id))).all())
    if chat_id is not None:
        if chat_id not in chat_ids:
            raise HTTPException(404, "Нет такого чата")
        chat_ids = [chat_id]
    hidden = [t.id for t in (await session.scalars(select(Topic).where(Topic.chat_id.in_(chat_ids)))).all()
              if t.inbox_tags and not C.has_tag(user, t.inbox_tags)]
    conds = [Message.chat_id.in_(chat_ids), Message.deleted_at.is_(None), Message.kind != "service"]
    if hidden:
        conds.append(or_(Message.topic_id.is_(None), Message.topic_id.not_in(hidden),
                         Message.audience_id == user.id, Message.sender_id == user.id))
    if session.bind.dialect.name == "postgresql":
        from sqlalchemy import func
        conds.append(func.to_tsvector("russian", Message.text).op("@@")(func.plainto_tsquery("russian", q)))
    else:
        conds.append(Message.text.contains(q))
    msgs = (await session.scalars(select(Message).where(and_(*conds))
                                  .order_by(Message.id.desc()).limit(max(1, min(limit, 100))))).all()
    return await C.messages_payload(session, list(msgs), user.id)


# --- кнопки под сообщениями ИИ помощника --------------------------------------------------------

class ButtonForm(BaseModel):
    data: str = Field(..., max_length=200)


@router.post("/messages/{message_id}/button")
async def press_button(message_id: int, form: ButtonForm, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict:
    """Нажатие уходит помощнику, который написал сообщение: он сам решает, что делать."""
    from .. import assistant as A
    msg, _, _ = await visible_message(session, user, message_id)
    sender = await session.get(User, msg.sender_id) if msg.sender_id else None
    if sender is None or sender.assistant_level is None or not msg.buttons:
        raise HTTPException(404, "У сообщения нет кнопок")
    if not any(b.get("data") == form.data for row in msg.buttons for b in row):
        raise HTTPException(422, "Нет такой кнопки")
    await A.enqueue(session, sender.assistant_level, "button",
                    {"message_id": msg.id, "data": form.data, "user_id": user.id})
    return {"ok": True}
