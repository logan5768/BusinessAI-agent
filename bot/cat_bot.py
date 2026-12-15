"""Регистрация сотрудника: имя -> отдел -> ссылка в группу -> тег отдела."""

import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import JOIN_TRANSITION, ChatMemberUpdatedFilter, Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardRemove,
)

from . import assistant, db, mute
from .config import (ADMIN_TAGS, AI_NAME, API_HASH, API_ID, BOT_EMOJI, BOT_NAME, CHAT_ID, COMPANY_NAME,
                     DEPARTMENTS, INVITE_TTL_HOURS)

log = logging.getLogger(__name__)
router = Router()


class Reg(StatesGroup):
    phone = State()
    name = State()
    department = State()


async def trash(state: FSMContext, *msgs: Message) -> None:
    """Запомнить сообщения регистрации — после выбора отдела бот их сотрёт из чата."""
    data = await state.get_data()
    await state.update_data(trash=data.get("trash", []) + [m.message_id for m in msgs])


def dept_keyboard() -> InlineKeyboardMarkup:
    rows, row = [], []
    for i, d in enumerate(DEPARTMENTS):
        row.append(InlineKeyboardButton(text=d, callback_data=f"dept:{i}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def apply_tag(bot: Bot, user_id: int, department: str) -> bool:
    member = await bot.get_chat_member(CHAT_ID, user_id)
    if getattr(member, "tag", None) in ADMIN_TAGS:
        log.info("tag kept: user=%s tag=%s", user_id, member.tag)
        return True  # тег выдал владелец группы — отделом не перетираем
    try:
        await bot.set_chat_member_tag(CHAT_ID, user_id, department)
        log.info("tag set: user=%s tag=%s", user_id, department)
        return True
    except TelegramBadRequest as e:
        log.warning("tag failed: user=%s tag=%s err=%s", user_id, department, e.message)
        return False


AI_WELCOME = (
    f"{BOT_EMOJI} Я {AI_NAME} — помощник компании <b>{COMPANY_NAME}</b>.\n"
    "Можете написать мне здесь и дать задание.\n\n"
    "Это личный чат: ваши задачи видите только вы. Под каждым ответом будут кнопки:\n"
    "✏️ Дополнить запрос — уточнить задачу, я обновлю ответ\n"
    "👍 Полезно — задача закрыта\n"
    "👎 Не полезно — удалю ответ и задачу"
)


@router.message(CommandStart(), F.chat.type == "private")
async def start(msg: Message, state: FSMContext, command: CommandObject) -> None:
    # Пришёл по кнопке «Перейти в бота» из группы и уже зарегистрирован — сразу к ИИ помощнику.
    if command.args and db.get_user(msg.from_user.id):
        await state.clear()
        await msg.answer(AI_WELCOME, parse_mode="HTML")
        return
    await state.set_data({})
    if API_ID and API_HASH:
        await state.set_state(Reg.phone)
        reply = await msg.answer(
            f"Здравствуйте! Я {BOT_NAME}{BOT_EMOJI}, ИИ помощник компании <b>{COMPANY_NAME}</b>.\n\n"
            "Добавлю вас в рабочий чат, отвечу на вопросы.\n"
            "📱 Зарегистрируем ваш номер — нажмите кнопку 👇",
            parse_mode="HTML", reply_markup=mute.PHONE_KB,
        )
    else:
        await state.set_state(Reg.name)
        reply = await msg.answer(
            f"Здравствуйте! Я {BOT_NAME}{BOT_EMOJI}, ИИ помощник компании <b>{COMPANY_NAME}</b>.\n\n"
            "Добавим вас в чат. Как вас зовут?\n"
            "✏️ Напишите имя и фамилию, например: Иван Петров",
            parse_mode="HTML",
        )
    await trash(state, msg, reply)


@router.message(Reg.phone, F.contact)
async def got_phone(msg: Message, state: FSMContext) -> None:
    if msg.contact.user_id != msg.from_user.id:
        await trash(state, msg, await msg.answer("Зарегистрируем ваш номер — нажмите кнопку 👇"))
        return
    await state.update_data(phone=msg.contact.phone_number)
    await state.set_state(Reg.name)
    reply = await msg.answer(
        "Добавим вас в чат. Как вас зовут?\n"
        "✏️ Напишите имя и фамилию, например: Иван Петров",
        reply_markup=ReplyKeyboardRemove(),
    )
    await trash(state, msg, reply)


@router.message(Reg.phone)
async def phone_expected(msg: Message, state: FSMContext) -> None:
    await trash(state, msg, await msg.answer("Поделитесь номером кнопкой 👇", reply_markup=mute.PHONE_KB))


@router.message(Reg.name, F.text)
async def got_name(msg: Message, state: FSMContext) -> None:
    name = " ".join(msg.text.split())
    if not (2 <= len(name) <= 64) or name.startswith("/"):
        await trash(state, msg, await msg.answer("Напишите, пожалуйста, имя и фамилию обычным текстом."))
        return
    await state.update_data(name=name)
    await state.set_state(Reg.department)
    await trash(state, msg, await msg.answer(f"{name}, из какого вы отдела?", reply_markup=dept_keyboard()))


@router.callback_query(Reg.department, F.data.startswith("dept:"))
async def got_department(cb: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    department = DEPARTMENTS[int(cb.data.split(":")[1])]
    name = data["name"]
    phone = data.get("phone")
    user = cb.from_user
    member = await bot.get_chat_member(CHAT_ID, user.id)
    if getattr(member, "tag", None) in ADMIN_TAGS:
        department = member.tag  # особый тег выдал владелец — выбором отдела не меняем
    db.save_user(user.id, name, department, user.username)
    await state.clear()
    await cb.message.edit_text(f"{name} · {department} ✅")  # итог регистрации остаётся
    ids = [i for i in data.get("trash", []) if i != cb.message.message_id]
    if ids:  # вопросы и ответы регистрации стираем из чата
        try:
            await bot.delete_messages(user.id, ids[:100])
        except TelegramBadRequest as e:
            log.warning("reg cleanup failed: user=%s err=%s", user.id, e.message)
    await cb.answer()
    has_api = bool(API_ID and API_HASH)

    if member.status in ("creator", "administrator"):
        await mute.suggest(bot, user.id, "Вы админ — тег вам Telegram не даёт. Отдел запомнил.")
        return
    if member.status == "kicked":
        log.warning("banned user asked for invite: user=%s", user.id)
        await cb.message.answer("Вы заблокированы в группе. Попросите админа снять блок, затем /start.")
        return
    if member.status in ("member", "restricted"):
        await apply_tag(bot, user.id, department)
        if has_api and phone:
            await mute.register(bot, user.id, department, phone)
        else:
            await mute.suggest(bot, user.id, f"Тег «{department}» поставлен.")
        return

    # новый участник
    if has_api and phone:
        await mute.register(bot, user.id, department, phone)  # бот сам войдёт в группу
        return
    link = await bot.create_chat_invite_link(
        CHAT_ID, name=f"{department}: {name}"[:32], member_limit=1,
        expire_date=datetime.now(timezone.utc) + timedelta(hours=INVITE_TTL_HOURS),
    )
    log.info("invite created: user=%s dept=%s", user.id, department)
    await cb.message.answer(
        "Ваша ссылка в группу (одноразовая, на сутки). После входа появится тег "
        f"«{department}».",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Войти в группу", url=link.invite_link)]]
        ),
    )


@router.message(Reg.department)
async def dept_expected(msg: Message, state: FSMContext) -> None:
    await trash(state, msg, await msg.answer("Выберите отдел кнопкой выше 👆", reply_markup=dept_keyboard()))


@router.chat_member(ChatMemberUpdatedFilter(JOIN_TRANSITION), F.chat.id == CHAT_ID)
async def on_join(event: ChatMemberUpdated, bot: Bot) -> None:
    user = event.new_chat_member.user
    db.remove_ban(user.id)
    row = db.get_user(user.id)
    if row is None:
        log.info("joined without registration: user=%s", user.id)
        return
    await apply_tag(bot, user.id, row["department"])
    if user.id in mute._busy:
        return  # регистрация сама войдёт и настроит звук
    try:
        await mute.suggest(bot, user.id, f"Добро пожаловать в группу {COMPANY_NAME}!")
    except Exception:
        log.exception("mute offer failed: user=%s", user.id)


@router.message(Command("bot_button"), F.chat.type.in_({"group", "supergroup"}))
async def bot_button(msg: Message, bot: Bot) -> None:
    """Админ этой группы пишет /bot_button в нужном топике (в любой группе, где есть бот) —
    там начинает отвечать ИИ помощник, и бот публикует приветствие с кнопкой «Перейти в бота»."""
    try:
        await msg.delete()
    except TelegramBadRequest:
        pass
    member = await bot.get_chat_member(msg.chat.id, msg.from_user.id)
    if member.status not in ("creator", "administrator"):
        return
    me = await bot.get_me()
    await bot.send_message(
        msg.chat.id,
        f"{BOT_EMOJI} Я {AI_NAME} — помощник компании <b>{COMPANY_NAME}</b>.\n"
        "Можете написать мне здесь и дать задание",
        parse_mode="HTML",
        message_thread_id=msg.message_thread_id if msg.is_topic_message else None,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Перейти в бота", url=f"https://t.me/{me.username}?start=ai")
        ]]),
    )
    thread = msg.message_thread_id if msg.is_topic_message else None
    assistant.add_ai_place(msg.chat.id, thread)  # здесь теперь отвечает ИИ помощник
    log.info("bot button posted: chat=%s (%s) thread=%s by=%s",
             msg.chat.id, msg.chat.title, thread, msg.from_user.id)
