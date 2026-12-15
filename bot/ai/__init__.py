"""ИИ-движок помощника. Выбирается при установке переменной AI_ENGINE:

  api           — любой провайдер с OpenAI-совместимым API (chat/completions с инструментами):
                  AI_API_BASE_URL, AI_API_KEY, AI_API_MODEL;
  subscription  — CLI-агент по подписке: AI_CLI_BIN (+ токен подписки в переменных окружения).

Обоим движкам доступны только инструменты из bot/assistant_tools.py — ни файлов, ни команд.
"""

import asyncio
import os

from ..assistant_tools import ToolContext

TIMEOUT = 300   # секунд на один ответ
_sem = asyncio.Semaphore(int(os.environ.get("AI_MAX_PARALLEL") or 2))  # остальные ждут очереди


class AIError(Exception):
    pass


def engine_name() -> str:
    return (os.environ.get("AI_ENGINE") or "subscription").strip().lower()


async def ask(prompt: str, system: str, ctx: ToolContext) -> str:
    """Задать вопрос помощнику. Возвращает текст ответа или бросает AIError."""
    name = engine_name()
    if name == "api":
        from . import api as engine
    elif name == "subscription":
        from . import subscription as engine
    else:
        raise AIError(f"неизвестный AI_ENGINE={name!r}: нужен api или subscription")
    async with _sem:
        try:
            return await asyncio.wait_for(engine.ask(prompt, system, ctx), TIMEOUT)
        except asyncio.TimeoutError:
            raise AIError("timeout") from None
