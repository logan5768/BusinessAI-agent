"""Учёт банов в группе и разбан админом: /bans -> список с инлайн-кнопками."""

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import KICKED, LEFT, ChatMemberUpdatedFilter, Command
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from . import db
from .config import CHAT_ID

log = logging.getLogger(__name__)
router = Router()

USER_COMMANDS = [
    BotCommand(command="start", description="Регистрация / сменить отдел"),
    BotCommand(command="mute", description="Выключить звук громких топиков"),
]
ADMIN_COMMANDS = USER_COMMANDS + [
    BotCommand(command="bans", description="Заблокированные — разбан"),
    BotCommand(command="docs_to", description="Кому пересылать документы из топика приёма"),
]
OWNER_COMMANDS = ADMIN_COMMANDS + [
    BotCommand(command="tag", description="Выдать или снять особый тег"),
]


async def is_admin(bot: Bot, user_id: int) -> bool:
    member = await bot.get_chat_member(CHAT_ID, user_id)
    return member.status in ("creator", "administrator")


async def is_owner(bot: Bot, user_id: int) -> bool:
    """Владелец (создатель) группы — только он выдаёт особые теги."""
    return (await bot.get_chat_member(CHAT_ID, user_id)).status == "creator"


async def refresh_admin_commands(bot: Bot) -> None:
    """Показать /bans в меню только админам группы (в их личке с ботом)."""
    for admin in await bot.get_chat_administrators(CHAT_ID):
        if admin.user.is_bot:
            continue
        try:
            cmds = OWNER_COMMANDS if admin.status == "creator" else ADMIN_COMMANDS
            await bot.set_my_commands(cmds, scope=BotCommandScopeChat(chat_id=admin.user.id))
        except (TelegramBadRequest, TelegramForbiddenError):
            pass  # админ ещё не писал боту — меню появится после /bans


async def sync_registered(bot: Bot) -> None:
    """Сверить статус зарегистрированных: ловит баны, поставленные до учёта."""
    for u in db.list_users():
        try:
            status = (await bot.get_chat_member(CHAT_ID, u["user_id"])).status
        except TelegramBadRequest:
            continue
        if status == "kicked":
            db.add_ban(u["user_id"], u["full_name"], u["username"])
        else:
            db.remove_ban(u["user_id"])


def render() -> tuple[str, InlineKeyboardMarkup | None]:
    rows = db.list_bans()
    if not rows:
        return "Заблокированных нет.", None
    lines, buttons = ["Заблокированные в группе:"], []
    for i, r in enumerate(rows, 1):
        who = r["full_name"] + (f" · {r['department']}" if r["department"] else "")
        if r["username"]:
            who += f" (@{r['username']})"
        lines.append(f"{i}. {who}")
        buttons.append([InlineKeyboardButton(text=f"Разбанить {i}. {r['full_name']}"[:60],
                                             callback_data=f"unban:{r['user_id']}")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


@router.chat_member(ChatMemberUpdatedFilter(KICKED), F.chat.id == CHAT_ID)
async def on_ban(event: ChatMemberUpdated) -> None:
    user = event.new_chat_member.user
    db.add_ban(user.id, user.full_name, user.username)
    log.info("ban recorded: user=%s by=%s", user.id, event.from_user.id)


@router.chat_member(ChatMemberUpdatedFilter(KICKED >> LEFT), F.chat.id == CHAT_ID)
async def on_unban(event: ChatMemberUpdated) -> None:
    db.remove_ban(event.new_chat_member.user.id)
    log.info("unban recorded: user=%s", event.new_chat_member.user.id)


@router.message(Command("bans"), F.chat.type == "private")
async def bans(msg: Message, bot: Bot) -> None:
    if not await is_admin(bot, msg.from_user.id):
        return  # не админ — молчим, команда для него не существует
    cmds = OWNER_COMMANDS if await is_owner(bot, msg.from_user.id) else ADMIN_COMMANDS
    await bot.set_my_commands(cmds, scope=BotCommandScopeChat(chat_id=msg.chat.id))
    await sync_registered(bot)
    text, kb = render()
    await msg.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("unban:"))
async def unban(cb: CallbackQuery, bot: Bot) -> None:
    if not await is_admin(bot, cb.from_user.id):
        await cb.answer("Только для администраторов", show_alert=True)
        return
    user_id = int(cb.data.split(":")[1])
    try:
        await bot.unban_chat_member(CHAT_ID, user_id, only_if_banned=True)
    except TelegramBadRequest as e:
        await cb.answer(f"Не вышло: {e.message}", show_alert=True)
        return
    db.remove_ban(user_id)
    log.info("unbanned via bot: user=%s by=%s", user_id, cb.from_user.id)
    text, kb = render()
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer("Разбанен. Пусть заново нажмёт /start у бота.")
