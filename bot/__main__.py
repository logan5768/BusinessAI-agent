import asyncio
import logging
from logging.handlers import RotatingFileHandler

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommandScopeAllPrivateChats

from . import accounting, alerts, assistant, bans, cat_bot, db, mute
from .config import BOT_NAME, BOT_TOKEN, COMPANY_NAME, LOGS_DIR


def setup_logging() -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file = RotatingFileHandler(LOGS_DIR / "bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    console = logging.StreamHandler()
    for h in (file, console):
        h.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=[file, console])


async def main() -> None:
    setup_logging()
    db.init()
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher()
    dp.message.outer_middleware(mute.track_topics)  # запоминает названия топиков
    dp.include_router(mute.router)
    dp.include_router(bans.router)
    dp.include_router(accounting.router)
    dp.include_router(alerts.router)
    dp.include_router(cat_bot.router)
    dp.include_router(assistant.router)  # последним: ловит все остальные сообщения в личке

    await bot.set_my_commands(bans.USER_COMMANDS, scope=BotCommandScopeAllPrivateChats())
    await bans.refresh_admin_commands(bot)
    if (await bot.get_my_name()).name != BOT_NAME:
        await bot.set_my_name(BOT_NAME)
    await bot.set_my_short_description(f"{BOT_NAME} — ИИ помощник рабочей группы «{COMPANY_NAME}»")
    await bot.set_my_description(
        "Нажмите «Старт»: укажите имя и отдел — получите ссылку в рабочую группу "
        "и тег своего отдела."
    )

    me = await bot.get_me()
    logging.info("bot started: @%s", me.username)
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())
