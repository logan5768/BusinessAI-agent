"""Движок `api`: любой провайдер с OpenAI-совместимым API (POST {base}/chat/completions).

Инструменты помощника передаются модели как functions и выполняются здесь же, в процессе бота.
Настройки: AI_API_BASE_URL (например https://api.example.com/v1), AI_API_KEY, AI_API_MODEL.
"""

import asyncio
import json
import os

import aiohttp

from ..assistant_tools import ToolContext, call_tool, tools_for
from . import AIError

MAX_STEPS = 12  # вызовов инструментов подряд, дальше — ошибка


def _settings() -> tuple[str, str, str]:
    base = (os.environ.get("AI_API_BASE_URL") or "").rstrip("/")
    key = os.environ.get("AI_API_KEY") or ""
    model = os.environ.get("AI_API_MODEL") or ""
    if not (base and key and model):
        raise AIError("для AI_ENGINE=api нужны AI_API_BASE_URL, AI_API_KEY и AI_API_MODEL")
    return base, key, model


async def ask(prompt: str, system: str, ctx: ToolContext) -> str:
    base, key, model = _settings()
    spec = [{"type": "function", "function": {"name": n, "description": d, "parameters": s}}
            for n, (_, d, s) in tools_for(ctx).items()]
    messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    headers = {"Authorization": f"Bearer {key}"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
        for _ in range(MAX_STEPS):
            body = {"model": model, "messages": messages}
            if spec:
                body["tools"] = spec
            async with session.post(f"{base}/chat/completions", json=body, headers=headers) as r:
                data = await r.json(content_type=None)
                if r.status >= 400:
                    raise AIError(f"http {r.status}: {str(data)[:300]}")
            try:
                msg = data["choices"][0]["message"]
            except (KeyError, IndexError, TypeError):
                raise AIError(f"неожиданный ответ: {str(data)[:300]}") from None
            calls = msg.get("tool_calls") or []
            if not calls:
                return (msg.get("content") or "").strip()
            messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for c in calls:
                fn = c.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                text, _ = await asyncio.to_thread(call_tool, ctx, fn.get("name", ""), args)
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": text})
    raise AIError("слишком много шагов с инструментами")
