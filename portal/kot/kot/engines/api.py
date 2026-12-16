"""Движок `api`: OpenAI-совместимый chat/completions с инструментами (AI_API_BASE_URL, AI_API_KEY, AI_API_MODEL)."""

import json
import os

import httpx

from ..tools import Ctx, call, tools_for
from . import AIError

MAX_STEPS = 12


async def ask(prompt: str, system: str, ctx: Ctx, on_step=None) -> str:
    base = (os.environ.get("AI_API_BASE_URL") or "").rstrip("/")
    key, model = os.environ.get("AI_API_KEY") or "", os.environ.get("AI_API_MODEL") or ""
    if not (base and key and model):
        raise AIError("для AI_ENGINE=api нужны AI_API_BASE_URL, AI_API_KEY и AI_API_MODEL")
    spec = [{"type": "function", "function": {"name": n, "description": d, "parameters": s}}
            for n, (_, d, s) in tools_for(ctx).items()]
    messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    async with httpx.AsyncClient(timeout=120) as http:
        for _ in range(MAX_STEPS):
            r = await http.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"},
                                json={"model": model, "messages": messages, "tools": spec})
            if r.status_code >= 400:
                raise AIError(f"http {r.status_code}: {r.text[:300]}")
            try:
                msg = r.json()["choices"][0]["message"]
            except (KeyError, IndexError, ValueError):
                raise AIError(f"неожиданный ответ: {r.text[:300]}") from None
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
                text, _ = await call(ctx, fn.get("name", ""), args)
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": text})
    raise AIError("слишком много шагов с инструментами")
