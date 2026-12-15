"""Топик оповещений: писать могут только участник с тегом ANNOUNCER_TAG и админы группы.
Остальным бот отвечает, что сюда нельзя, и через 3 секунды удаляет сообщение и ответ.

Настройка (только админы группы):
  /alerts_here — отправить внутри топика оповещений, запоминает топик;
  /tag         — только владелец группы, в личке с ботом: выдать или снять особый тег (ADMIN_TAGS).
"""

import asyncio
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from . import db
from .bans import is_admin, is_owner
from .config import ADMIN_TAGS, ANNOUNCE_TOPIC, ANNOUNCER_TAG, CHAT_ID

log = logging.getLogger(__name__)
router = Router()

READ_DELAY = 3


def topic_id() -> int | None:
    v = db.get_setting("alerts_topic_id")
    return int(v) if v else None


def in_alerts_topic(msg: Message) -> bool:
    t = topic_id()
    return t is not None and msg.is_topic_message and msg.message_thread_id == t


async def _delete(bot: Bot, ids: list[int]) -> None:
    try:
        await bot.delete_messages(CHAT_ID, ids)
    except TelegramBadRequest as e:
        log.warning("delete failed: msgs=%s err=%s", ids, e.message)


# --- настройка ---------------------------------------------------------------

@router.message(Command("alerts_here"), F.chat.id == CHAT_ID)
async def alerts_here(msg: Message, bot: Bot) -> None:
    if not await is_admin(bot, msg.from_user.id):
        return
    if not msg.is_topic_message:
        await msg.reply(f"Отправь эту команду внутри топика «{ANNOUNCE_TOPIC}».")
        return
    db.set_setting("alerts_topic_id", str(msg.message_thread_id))
    log.info("alerts topic set: %s by=%s", msg.message_thread_id, msg.from_user.id)
    reply = await msg.reply(f"✅ В этом топике теперь пишет только «{ANNOUNCER_TAG}» и админы.")
    await asyncio.sleep(READ_DELAY + 2)
    await _delete(bot, [msg.message_id, reply.message_id])


NO_DEPT = "Не выбран"


@router.message(Command("tag"), F.chat.type == "private")
async def choose_person(msg: Message, bot: Bot) -> None:
    if not await is_owner(bot, msg.from_user.id):
        return
    admins = {m.user.id for m in await bot.get_chat_administrators(CHAT_ID)}
    users = [u for u in db.list_users() if u["user_id"] not in admins]  # админам теги ставить нельзя
    if not users:
        await msg.answer("Нет сотрудников без прав админа, прошедших /start.")
        return
    rows = [[InlineKeyboardButton(text=f"{u['full_name']} · {u['department']}"[:60],
                                  callback_data=f"tag:u:{u['user_id']}")] for u in users]
    await msg.answer("Кому выдать или снять тег " + " / ".join(f"«{t}»" for t in ADMIN_TAGS) + "?",
                     reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("tag:"))
async def tag_action(cb: CallbackQuery, bot: Bot) -> None:
    if not await is_owner(bot, cb.from_user.id):
        await cb.answer("Эти теги выдаёт только владелец группы", show_alert=True)
        return
    parts = cb.data.split(":")
    action, user_id = parts[1], int(parts[2])
    row = db.get_user(user_id)
    name = row["full_name"] if row else str(user_id)
    member = await bot.get_chat_member(CHAT_ID, user_id)
    if member.status in ("creator", "administrator"):
        await cb.answer("Это админ: Telegram не даёт ставить теги админам.", show_alert=True)
        return
    current = getattr(member, "tag", None)

    if action == "u":  # выбрали человека — показываем теги
        kb = [[InlineKeyboardButton(text=("✅ " if t == current else "") + t,
                                    callback_data=f"tag:set:{user_id}:{i}")]
              for i, t in enumerate(ADMIN_TAGS)]
        if current in ADMIN_TAGS:
            kb.append([InlineKeyboardButton(text=f"Снять «{current}»", callback_data=f"tag:clr:{user_id}")])
        await cb.message.edit_text(f"{name}: сейчас тег «{current or '—'}». Какой выдать?",
                                   reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
        await cb.answer()
        return

    new_tag = ADMIN_TAGS[int(parts[3])] if action == "set" else None
    try:
        await bot.set_chat_member_tag(CHAT_ID, user_id, new_tag)
    except TelegramBadRequest as e:
        await cb.answer(f"Не вышло: {e.message}", show_alert=True)
        return
    if row:  # отдел в базе = тег: по нему бот решает, у какого топика оставить звук
        db.set_department(user_id, new_tag or NO_DEPT)
    log.info("admin tag %s: user=%s by=%s", new_tag or "removed", user_id, cb.from_user.id)
    if new_tag:
        await cb.message.edit_text(f"{name}: тег «{new_tag}» выдан ✅")
    else:
        await cb.message.edit_text(f"{name}: тег «{current}» снят. Пусть выберет отдел заново через /start.")
    await cb.answer()


# --- охрана топика -------------------------------------------------------------

@router.message(F.chat.id == CHAT_ID, in_alerts_topic)
async def guard_alerts(msg: Message, bot: Bot) -> None:
    user = msg.from_user
    if msg.sender_chat is not None or user is None or user.is_bot:
        return  # анонимные админы (от имени группы) и боты
    member = await bot.get_chat_member(CHAT_ID, user.id)
    if member.status in ("creator", "administrator") or getattr(member, "tag", None) == ANNOUNCER_TAG:
        return
    log.info("alerts: removed message from user=%s", user.id)
    reply = await msg.reply(f"В «{ANNOUNCE_TOPIC}» пишут только «{ANNOUNCER_TAG}» и админы. Вопросы — в тему своего отдела.")
    await asyncio.sleep(READ_DELAY)
    await _delete(bot, [msg.message_id, reply.message_id])
