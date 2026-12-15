"""Звук только у нужных топиков: сотруднику оставляем уведомления от рабочего топика
его тега (config.TAG_TOPIC) и топика оповещений, все остальные топики группы глушим.

Bot API не умеет менять чужие уведомления, поэтому бот на минуту входит в аккаунт
сотрудника штатным способом Telegram (кнопка «Подтвердить вход»), выключает
звук нужных топиков и сразу выходит. Сессия живёт только в памяти, на диск не пишется.
Облачный пароль (2FA) бот не спрашивает — таким сотрудникам даём ссылки на топики.

Сотрудник:
  /mute — настроить звук (предлагается и сам после входа в группу).
Ссылки на топики для ручного режима бот узнаёт сам из сообщений в группе.
"""

import asyncio
import logging
import re
from contextlib import suppress

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from telethon import TelegramClient
from telethon.errors import (
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
    UserAlreadyParticipantError,
)
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateNotifySettingsRequest
from telethon.tl.functions.messages import GetForumTopicsRequest, ImportChatInviteRequest
from telethon.tl.types import InputNotifyForumTopic, InputPeerNotifySettings

from . import db
from .config import ANNOUNCE_TOPIC, API_HASH, API_ID, BOT_NAME, CHAT_ID, COMPANY_NAME, GROUPS, TAG_TOPIC

log = logging.getLogger(__name__)
router = Router()

CODE_TIMEOUT = 180           # сколько ждём ввод кода, сек
PWD_TIMEOUT = 120            # сколько ждём облачный пароль, сек
FOREVER = 2**31 - 1          # mute_until: «навсегда»
_busy: set[int] = set()      # у кого сейчас идёт вход — не запускаем второй
# Ждём облачный пароль одним сообщением. Значение держим только в этом Future,
# на диск и в логи не пишем, сообщение с паролем удаляем сразу после получения.
_awaiting_pwd: dict[int, asyncio.Future] = {}
_awaiting_phone: dict[int, str] = {}   # uid -> название рабочего топика, ждём номер
_code_entry: dict[int, dict] = {}      # uid -> {buf, len, fut, msg}: ввод кода цифрами


def topic_link(topic_id: int) -> str:
    return f"https://t.me/c/{str(CHAT_ID).removeprefix('-100')}/{topic_id}"


def norm(title: str) -> str:
    """Сравниваем названия без регистра, эмодзи и лишних пробелов."""
    return " ".join(re.sub(r"[^\w\s]", " ", title.casefold()).split())


def alerts_id() -> int | None:
    v = db.get_setting("alerts_topic_id")
    return int(v) if v else None


def work_topic(user_id: int) -> tuple[str | None, str | None]:
    """(тег, название рабочего топика). Топик None — звук не трогаем (особый тег, нет отдела)."""
    row = db.get_user(user_id)
    if row is None:
        return None, None
    return row["department"], TAG_TOPIC.get(row["department"])


def link_or_name(title: str, topic_id: int | None) -> str:
    return f"<a href=\"{topic_link(topic_id)}\">{title}</a>" if topic_id else f"«{title}»"


def manual_text(title: str) -> str:
    known = {norm(t["title"]): t["topic_id"] for t in db.all_topics()}
    return (
        "Как настроить вручную:\n"
        f"1. Выключите звук всей группы {COMPANY_NAME}: название группы сверху → «Выключить уведомления».\n"
        "2. Включите звук у двух топиков (откройте топик → ⋮ → «Включить уведомления»):\n"
        f"• {link_or_name(title, known.get(norm(title)))}\n"
        f"• {link_or_name(ANNOUNCE_TOPIC, alerts_id())}"
    )


# --- предложение сотруднику ------------------------------------------------------

async def offer(bot: Bot, user_id: int) -> None:
    """Вызывается после входа в группу и по /mute."""
    tag, title = work_topic(user_id)
    if tag is None:
        await bot.send_message(user_id, "Сначала зарегистрируйтесь: /start")
        return
    if title is None:
        if tag not in TAG_TOPIC:
            await bot.send_message(user_id, "Сначала выберите отдел: /start")
        else:
            await bot.send_message(user_id, f"С тегом «{tag}» вы получаете уведомления из всех топиков.")
        return
    intro = f"Оставлю звук только у «{title}» и «{ANNOUNCE_TOPIC}», остальное заглушу.\n\n"
    if not (API_ID and API_HASH):  # ключи приложения не заданы — только вручную
        await bot.send_message(user_id, intro + manual_text(title),
                               parse_mode="HTML", disable_web_page_preview=True)
        return
    await bot.send_message(
        user_id,
        intro +
        "Вход по коду: пришлёте номер, Telegram вышлет код, введёте кнопками. "
        "Я настрою и выйду из аккаунта.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔔 Настроить", callback_data="mute:auto")],
        ]),
    )


@router.message(Command("mute"), F.chat.type == "private")
async def mute_cmd(msg: Message, bot: Bot) -> None:
    await offer(bot, msg.from_user.id)


SETUP_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="🔔 Настроить уведомления", callback_data="mute:offer")]
])


async def suggest(bot: Bot, user_id: int, text: str = "") -> None:
    """Короткое сообщение с кнопкой — подробности по нажатию."""
    await bot.send_message(
        user_id,
        (text + "\n\n" if text else "") +
        f"Настройте уведомления, чтобы звук был только у топика вашего отдела и «{ANNOUNCE_TOPIC}».",
        reply_markup=SETUP_KB,
    )


@router.callback_query(F.data == "mute:offer")
async def mute_offer_btn(cb: CallbackQuery, bot: Bot) -> None:
    await cb.answer()
    await cb.message.edit_reply_markup(reply_markup=None)
    await offer(bot, cb.from_user.id)


# --- автоматически: вход по коду, ввод цифрами, mute, выход ------------------------

CANCEL_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="Отмена", callback_data="mute:cancel")],
])
PHONE_KB = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="\U0001f4f1 Поделиться номером", request_contact=True)]],
    resize_keyboard=True, one_time_keyboard=True,
)


@router.callback_query(F.data == "mute:auto")
async def mute_auto(cb: CallbackQuery, bot: Bot) -> None:
    uid = cb.from_user.id
    _, title = work_topic(uid)
    if title is None:
        await cb.answer("Сначала выберите отдел: /start", show_alert=True)
        return
    if uid in _busy:
        await cb.answer("Уже настраиваю \U0001f446")
        return
    _awaiting_phone[uid] = title
    await cb.answer()
    await cb.message.edit_reply_markup(reply_markup=None)
    await bot.send_message(
        uid,
        "Поделитесь своим номером кнопкой ниже — по нему Telegram пришлёт код для входа. "
        "Номер я нигде не сохраняю.",
        reply_markup=PHONE_KB,
    )


def _phone_waiting(msg: Message) -> bool:
    return msg.from_user is not None and msg.from_user.id in _awaiting_phone


@router.message(F.chat.type == "private", F.contact, _phone_waiting)
async def got_contact(msg: Message, bot: Bot) -> None:
    uid = msg.from_user.id
    title = _awaiting_phone.pop(uid, None)
    if title is None:
        return
    if msg.contact.user_id != uid:
        await msg.answer("Это чужой контакт. Нажмите /mute и поделитесь своим номером.",
                         reply_markup=ReplyKeyboardRemove())
        return
    await msg.answer("Спасибо, номер получен.", reply_markup=ReplyKeyboardRemove())
    if uid in _busy:
        return
    _busy.add(uid)
    try:
        await _run(bot, uid, title, msg.contact.phone_number)
    finally:
        _busy.discard(uid)


# --- ввод кода клавиатурой 3x3 ---------------------------------------------------

def code_kb() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=str(d), callback_data=f"mute:d:{d}") for d in row]
            for row in ((1, 2, 3), (4, 5, 6), (7, 8, 9))]
    rows.append([
        InlineKeyboardButton(text="⌫", callback_data="mute:del"),
        InlineKeyboardButton(text="0", callback_data="mute:d:0"),
        InlineKeyboardButton(text="✖️", callback_data="mute:cancel"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def code_text(buf: str, length: int) -> str:
    shown = " ".join(list(buf) + ["_"] * (length - len(buf)))
    return ("Введите код, который Telegram прислал в чат «Telegram» "
            "(официальный сервис с галочкой):\n\n"
            f"<code>{shown}</code>")


async def _ask_code(bot: Bot, uid: int, prompt: Message, length: int) -> str | None:
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    _code_entry[uid] = {"buf": "", "len": length, "fut": fut, "msg": prompt}
    await prompt.edit_text(code_text("", length), parse_mode="HTML", reply_markup=code_kb())
    try:
        code = await asyncio.wait_for(fut, timeout=CODE_TIMEOUT)
    except asyncio.TimeoutError:
        await prompt.edit_text("Время вышло. Нажмите /mute, чтобы попробовать снова.")
        return None
    finally:
        _code_entry.pop(uid, None)
    if code is None:
        with suppress(TelegramBadRequest):
            await prompt.edit_text("Отменено. Нажмите /mute, чтобы настроить звук.")
    return code


@router.callback_query(F.data.startswith("mute:d:"))
async def code_digit(cb: CallbackQuery) -> None:
    st = _code_entry.get(cb.from_user.id)
    if not st:
        await cb.answer()
        return
    if len(st["buf"]) < st["len"]:
        st["buf"] += cb.data.rsplit(":", 1)[1]
    await cb.answer()
    if len(st["buf"]) >= st["len"]:
        if not st["fut"].done():
            st["fut"].set_result(st["buf"])
    else:
        with suppress(TelegramBadRequest):
            await st["msg"].edit_text(code_text(st["buf"], st["len"]),
                                      parse_mode="HTML", reply_markup=code_kb())


@router.callback_query(F.data == "mute:del")
async def code_del(cb: CallbackQuery) -> None:
    st = _code_entry.get(cb.from_user.id)
    if st and st["buf"]:
        st["buf"] = st["buf"][:-1]
        with suppress(TelegramBadRequest):
            await st["msg"].edit_text(code_text(st["buf"], st["len"]),
                                      parse_mode="HTML", reply_markup=code_kb())
    await cb.answer()


@router.callback_query(F.data == "mute:cancel")
async def mute_cancel(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    _busy.discard(uid)
    _awaiting_phone.pop(uid, None)
    pwd_fut = _awaiting_pwd.get(uid)
    if pwd_fut and not pwd_fut.done():
        pwd_fut.set_result(None)
    st = _code_entry.get(uid)
    if st and not st["fut"].done():
        st["fut"].set_result(None)
    await cb.answer("Отменено")


# --- облачный пароль (2FA) -------------------------------------------------------

PWD_PROMPT = (
    "\U0001f512 У вас включён облачный пароль (2FA).\n\n"
    "Пришлите его <b>одним сообщением</b> сюда. Как только я его получу, я "
    "<b>сразу удалю ваше сообщение</b> из этого чата, настрою звук и выйду из аккаунта. "
    "Пароль нигде не сохраняется и не попадает в журналы.\n\n"
    "Не хотите присылать пароль — нажмите «Отмена»."
)


def _awaiting(msg: Message) -> bool:
    return msg.from_user is not None and msg.from_user.id in _awaiting_pwd


@router.message(F.chat.type == "private", F.text, _awaiting)
async def capture_password(msg: Message, bot: Bot) -> None:
    """Сообщение с облачным паролем: сразу удаляем его и передаём во вход."""
    with suppress(TelegramBadRequest):
        await bot.delete_message(msg.chat.id, msg.message_id)  # пароль не остаётся в чате
    fut = _awaiting_pwd.get(msg.from_user.id)
    if fut and not fut.done():
        fut.set_result(msg.text)


async def _ask_password(bot: Bot, uid: int, prompt: Message) -> str | None:
    """Показать запрос пароля и дождаться его одним сообщением. None — отмена/таймаут."""
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    _awaiting_pwd[uid] = fut
    await prompt.edit_text(PWD_PROMPT, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="mute:cancel")]]))
    try:
        pwd = await asyncio.wait_for(fut, timeout=PWD_TIMEOUT)
    except asyncio.TimeoutError:
        await prompt.edit_text("Время вышло. Нажмите /mute, чтобы попробовать снова.")
        return None
    finally:
        _awaiting_pwd.pop(uid, None)
    if pwd is None:
        with suppress(TelegramBadRequest):
            await prompt.edit_text("Отменено. Нажмите /mute, чтобы настроить звук.")
    return pwd


async def register(bot: Bot, uid: int, department: str, phone: str) -> None:
    """Регистрация: вход по коду, бот сам добавляет в группу и глушит лишние топики."""
    if uid in _busy:
        await bot.send_message(uid, "Уже настраиваю \U0001f446")
        return
    _busy.add(uid)
    try:
        await _run(bot, uid, TAG_TOPIC.get(department), phone, join=True)
    finally:
        _busy.discard(uid)


async def _run(bot: Bot, uid: int, title: str | None, phone: str, join: bool = False) -> None:
    client = TelegramClient(StringSession(), API_ID, API_HASH,
                            device_model=f"{BOT_NAME} {COMPANY_NAME} (звук топиков)", app_version="1.0")
    await client.connect()
    authorized = False
    prompt = await bot.send_message(uid, "Запрашиваю код у Telegram…", reply_markup=CANCEL_KB)
    try:
        sent = await client.send_code_request(phone)
        length = getattr(sent.type, "length", None) or 5
        code = await _ask_code(bot, uid, prompt, length)
        if code is None:
            return  # отмена/таймаут — текст уже показан
        try:
            await client.sign_in(phone=phone, code=code)
        except PhoneCodeInvalidError:
            await prompt.edit_text("Код неверный. Нажмите /mute и попробуйте ещё раз.")
            return
        except PhoneCodeExpiredError:
            await prompt.edit_text("Код устарел. Нажмите /mute и попробуйте ещё раз.")
            return
        except SessionPasswordNeededError:
            pwd = await _ask_password(bot, uid, prompt)
            if pwd is None:
                return
            try:
                await client.sign_in(password=pwd)
            except PasswordHashInvalidError:
                await prompt.edit_text("Пароль не подошёл. Нажмите /mute и попробуйте снова.")
                return
            finally:
                pwd = None  # не держим пароль в памяти дольше необходимого
        authorized = True
        await prompt.edit_text("Код принят, настраиваю звук…")

        me = await client.get_me()
        if me.id != uid:
            log.warning("mute: foreign account login: bot_user=%s account=%s", uid, me.id)
            await prompt.edit_text("Вход в другой аккаунт — ничего не менял.")
            return

        if join:
            try:
                link = await bot.create_chat_invite_link(CHAT_ID, member_limit=1)
                invite_hash = link.invite_link.rsplit("/", 1)[-1].lstrip("+")
                await client(ImportChatInviteRequest(invite_hash))
                log.info("mute: joined group: user=%s", uid)
            except UserAlreadyParticipantError:
                pass

        chat = None
        for _ in range(6):
            async for d in client.iter_dialogs():
                if d.id == CHAT_ID:
                    chat = d.input_entity
                    break
            if chat is not None:
                break
            await asyncio.sleep(1)
        if chat is None:
            await prompt.edit_text("Не нашёл рабочую группу в вашем аккаунте.")
            return

        if title is None:
            await prompt.edit_text("Готово \u2705 Вы в группе.")
            return

        res = await client(GetForumTopicsRequest(peer=chat, offset_date=None, offset_id=0,
                                                 offset_topic=0, limit=100))
        topics = [t for t in res.topics if getattr(t, "title", None)]
        for t in topics:
            db.set_topic_title(t.id, t.title)
        keep = {t.id for t in topics if t.id == alerts_id() or norm(t.title) == norm(title)}
        if not any(norm(t.title) == norm(title) for t in topics):
            log.warning("mute: work topic not found: user=%s title=%s", uid, title)
            await prompt.edit_text("Готово \u2705 Вы в группе. (Топик для звука не нашёл — скажите админу.)")
            return
        for t in topics:
            await client(UpdateNotifySettingsRequest(
                peer=InputNotifyForumTopic(peer=chat, top_msg_id=t.id),
                settings=InputPeerNotifySettings(mute_until=0 if t.id in keep else FOREVER),
            ))
        loud = [t.title for t in topics if t.id in keep]
        log.info("mute: user=%s keep=%s muted=%s", uid, sorted(keep), len(topics) - len(keep))
        await prompt.edit_text("Готово \u2705 Звук у «" + "», «".join(loud) + "», остальное без звука.")
    except Exception:
        # Код и пароль живут только в локальных переменных, в traceback их нет.
        log.exception("mute failed: user=%s", uid)
        with suppress(TelegramBadRequest):
            await bot.send_message(uid, "Не получилось \U0001f63f\n\n" + manual_text(title),
                                   parse_mode="HTML", disable_web_page_preview=True)
    finally:
        _awaiting_pwd.pop(uid, None)
        _code_entry.pop(uid, None)
        try:
            if authorized:
                await client.log_out()  # завершает сессию на серверах Telegram
        finally:
            await client.disconnect()
            client.session = StringSession()  # ключ авторизации не держим в памяти


# --- названия топиков: бот узнаёт их из сообщений в группе -------------------------

_known: dict[tuple[int, int], str] = {}


def _content(m: Message) -> str:
    """Текст сообщения для журнала; для вложений — пометка."""
    parts = []
    if m.photo:
        parts.append("[фото]")
    if m.video:
        parts.append("[видео]")
    if m.voice:
        parts.append("[голосовое]")
    if m.document:
        parts.append(f"[файл: {m.document.file_name or 'без имени'}]")
    if m.sticker:
        parts.append(f"[стикер {m.sticker.emoji or ''}]")
    if m.poll:
        parts.append(f"[опрос: {m.poll.question} — " + " / ".join(o.text for o in m.poll.options) + "]")
    if m.text or m.caption:
        parts.append(m.text or m.caption)
    return " ".join(parts)


def _author(m: Message) -> tuple[int | None, str]:
    if m.sender_chat:
        return None, m.sender_chat.title or "канал"
    u = m.from_user
    if u is None:
        return None, "?"
    row = db.get_user(u.id)
    return u.id, (f"{row['full_name']} ({row['department']})" if row else u.full_name)


async def track_topics(handler, event: Message, data):
    """Outer-middleware на сообщения групп: запоминает топики (id и название)
    и пишет сообщения в журнал — ИИ помощник читает и ищет по нему для второго уровня доступа."""
    chat_id = event.chat.id
    if chat_id in GROUPS.values():
        # «General» (без топика) у Telegram — топик №1
        thread = event.message_thread_id if event.is_topic_message and event.message_thread_id else 1
        try:
            if thread != 1:
                src = event.forum_topic_created or event.forum_topic_edited
                if src is None and event.reply_to_message:
                    src = event.reply_to_message.forum_topic_created
                name = getattr(src, "name", None)
                if name and _known.get((chat_id, thread)) != name:
                    _known[(chat_id, thread)] = name
                    db.set_topic_title(thread, name, chat_id)
                elif (chat_id, thread) not in _known:
                    _known[(chat_id, thread)] = ""
                    db.touch_topic(chat_id, thread)
            text = _content(event)
            if text:
                uid, author = _author(event)
                reply = event.reply_to_message
                reply_to = reply.message_id if reply and not reply.forum_topic_created else None
                db.log_message(chat_id, thread, event.message_id, uid, author, text, reply_to,
                               event.date.isoformat())
        except Exception:
            log.exception("message log failed: chat=%s msg=%s", chat_id, event.message_id)
    return await handler(event, data)
