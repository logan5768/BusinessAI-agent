"""Топик приёма документов: сообщения сотрудников пересылаются получателю (тег DOCS_TAG) в личку,
бот отвечает «дошло», через 3 секунды удаляет и сообщение, и свой ответ.

Настройка (только админы группы):
  /docs_here — отправить внутри топика приёма документов, запоминает топик;
  /docs_to   — в личке с ботом, выбрать получателя кнопкой.
"""

import asyncio
import logging
from contextlib import suppress

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from . import db
from .bans import is_admin
from .config import CHAT_ID, DOCS_TAG, DOCS_TOPIC

log = logging.getLogger(__name__)
router = Router()

READ_DELAY = 3  # секунд на прочтение ответа бота
ALBUM_WAIT = 1.5  # секунд на сбор всех файлов альбома
_albums: dict[str, list[Message]] = {}


def topic_id() -> int | None:
    v = db.get_setting("buh_topic_id")
    return int(v) if v else None


def accountant_id() -> int | None:
    v = db.get_setting("accountant_id")
    return int(v) if v else None


def in_buh_topic(msg: Message) -> bool:
    t = topic_id()
    return t is not None and msg.is_topic_message and msg.message_thread_id == t


# --- настройка ---------------------------------------------------------------

@router.message(Command("docs_here"), F.chat.id == CHAT_ID)
async def buh_here(msg: Message, bot: Bot) -> None:
    if not await is_admin(bot, msg.from_user.id):
        return
    if not msg.is_topic_message:
        await msg.reply("Отправь эту команду внутри топика приёма документов.")
        return
    db.set_setting("buh_topic_id", str(msg.message_thread_id))
    log.info("buh topic set: %s by=%s", msg.message_thread_id, msg.from_user.id)
    acc = accountant_id()
    note = "" if acc else "\nТеперь выбери получателя: /docs_to в личке с ботом."
    reply = await msg.reply("✅ Этот топик — приём документов." + note)
    await asyncio.sleep(READ_DELAY + 2)
    await _delete(bot, [msg.message_id, reply.message_id])


@router.message(Command("docs_to"), F.chat.type == "private")
async def choose_accountant(msg: Message, bot: Bot) -> None:
    if not await is_admin(bot, msg.from_user.id):
        return
    users = db.list_users()
    buh = [u for u in users if u["department"] == DOCS_TAG] or users
    if not buh:
        await msg.answer("Пока никто не зарегистрирован. Получатель должен нажать /start у бота.")
        return
    current = accountant_id()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=("✅ " if u["user_id"] == current else "") + f"{u['full_name']} · {u['department']}"[:60],
            callback_data=f"acc:{u['user_id']}",
        )]
        for u in buh
    ])
    await msg.answer(
        f"Кому пересылать документы из топика «{DOCS_TOPIC}»?\n"
        "(В списке те, кто прошёл /start у бота.)",
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("acc:"))
async def set_accountant(cb: CallbackQuery, bot: Bot) -> None:
    if not await is_admin(bot, cb.from_user.id):
        await cb.answer("Только для администраторов", show_alert=True)
        return
    user_id = int(cb.data.split(":")[1])
    row = db.get_user(user_id)
    try:
        await bot.send_message(user_id, f"Теперь сюда будут приходить документы из топика «{DOCS_TOPIC}».")
    except (TelegramBadRequest, TelegramForbiddenError):
        await cb.answer("Не могу написать этому человеку — пусть нажмёт /start у бота.", show_alert=True)
        return
    db.set_setting("accountant_id", str(user_id))
    log.info("accountant set: %s by=%s", user_id, cb.from_user.id)
    name = row["full_name"] if row else str(user_id)
    await cb.message.edit_text(f"Получатель документов: {name} ✅")
    await cb.answer()


# --- приём документов ----------------------------------------------------------

@router.message(F.chat.id == CHAT_ID, in_buh_topic)
async def on_buh_message(msg: Message, bot: Bot) -> None:
    if msg.from_user is None or msg.from_user.is_bot or msg.from_user.id == accountant_id():
        return  # ответы самого получателя в топике не трогаем
    if msg.text and msg.text.startswith("/"):
        return
    if msg.media_group_id:
        group = _albums.setdefault(msg.media_group_id, [])
        group.append(msg)
        if len(group) > 1:
            return  # альбом обработает первое сообщение
        await asyncio.sleep(ALBUM_WAIT)
        await handle(bot, _albums.pop(msg.media_group_id))
    else:
        await handle(bot, [msg])


async def handle(bot: Bot, msgs: list[Message]) -> None:
    first = msgs[0]
    user = first.from_user
    ids = sorted(m.message_id for m in msgs)
    acc = accountant_id()

    row = db.get_user(user.id)
    who = row["full_name"] if row else user.full_name
    if row:
        who += f" · {row['department']}"
    if user.username:
        who += f" (@{user.username})"

    try:
        if acc is None:
            raise RuntimeError("accountant not set")
        await bot.forward_messages(acc, CHAT_ID, ids)
        await bot.send_message(acc, f"📄 Документы выше — от: {who}")
    except (TelegramBadRequest, TelegramForbiddenError, RuntimeError) as e:
        if "no messages to forward" in str(e):
            log.info("buh skipped: msgs=%s already deleted", ids)
            return  # сотрудник успел удалить сообщение — пересылать нечего
        log.error("buh forward failed: user=%s msgs=%s err=%s", user.id, ids, e)
        with suppress(TelegramBadRequest):
            await first.reply(
                "⚠️ Не получилось передать документы. Сообщение оставлено здесь, "
                "администратор разберётся."
            )
        return

    log.info("buh forwarded: user=%s msgs=%s", user.id, ids)
    name = (row["full_name"] if row else user.first_name).split()[0]
    reply = await first.reply(f"✅ {name}, ваши документы дошли.")
    await asyncio.sleep(READ_DELAY)
    await _delete(bot, ids + [reply.message_id])


async def _delete(bot: Bot, ids: list[int]) -> None:
    try:
        await bot.delete_messages(CHAT_ID, ids)
    except TelegramBadRequest as e:
        log.warning("delete failed: msgs=%s err=%s", ids, e.message)
