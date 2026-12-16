"""ИИ-движок помощника (AI_ENGINE): api — любой провайдер с OpenAI-совместимым API;
subscription — CLI-агент по подписке. Обоим доступны только инструменты помощника (kot.tools)."""

import asyncio
import os

from ..tools import Ctx

TIMEOUT = 480   # поиск в интернете через разведчика идёт 2–4 минуты
override = None   # подмена движка в тестах: объект с async ask(prompt, system, ctx)


class AIError(Exception):
    pass


async def ask(prompt: str, system: str, ctx: Ctx, on_step=None) -> str:
    """on_step(kind) — необязательный отклик о ходе работы (например, "web": пошёл искать в интернете)."""
    if override is not None:
        return await override.ask(prompt, system, ctx)
    name = (os.environ.get("AI_ENGINE") or "subscription").strip().lower()
    if name == "api":
        from . import api as engine
    elif name == "subscription":
        from . import subscription as engine
    else:
        raise AIError(f"неизвестный AI_ENGINE={name!r}: нужен api или subscription")
    try:
        return await asyncio.wait_for(engine.ask(prompt, system, ctx, on_step), TIMEOUT)
    except asyncio.TimeoutError:
        raise AIError("timeout") from None
