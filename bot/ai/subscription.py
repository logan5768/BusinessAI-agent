"""Движок `subscription`: CLI-агент по подписке (AI_CLI_BIN), запускается на каждый запрос.

Агент работает в пустой папке data/assistant/work, без встроенных инструментов (--tools ""),
они же запрещены поимённо, а всё, что не разрешено явно, отклоняется (dontAsk).
Ему доступен только MCP-сервер помощника (bot/ai/mcp_server.py) с инструментами из assistant_tools.
Настройки проекта агент не читает (--setting-sources ""), git выше рабочей папки не ищется.
"""

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

from ..assistant_tools import ASSISTANT_DIR, ToolContext
from ..config import ROOT
from . import AIError

WORKDIR = ASSISTANT_DIR / "work"
DENIED = "Bash,PowerShell,Read,Edit,Write,Glob,Grep,NotebookEdit,WebFetch,WebSearch"


def _cli() -> str:
    name = os.environ.get("AI_CLI_BIN") or ""
    if not name:
        raise AIError("для AI_ENGINE=subscription нужен AI_CLI_BIN")
    return shutil.which(name) or name


def _mcp_config(ctx: ToolContext) -> Path:
    path = WORKDIR / f"mcp_{ctx.request}.json"
    path.write_text(json.dumps({"mcpServers": {"assistant": {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-X", "utf8", "-m", "bot.ai.mcp_server"],
        "env": {"AI_REQUEST": ctx.request, "AI_LEVEL": "2" if ctx.level2 else "1",
                "AI_DEPT": ctx.dept, "PYTHONPATH": str(ROOT)},
    }}}), encoding="utf-8")
    return path


async def ask(prompt: str, system: str, ctx: ToolContext) -> str:
    WORKDIR.mkdir(parents=True, exist_ok=True)
    cfg = _mcp_config(ctx)
    args = ["-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
            "--setting-sources", "", "--no-session-persistence",
            "--permission-mode", "dontAsk", "--disallowedTools", DENIED,
            "--mcp-config", str(cfg), "--allowedTools", "mcp__assistant",
            "--system-prompt", system]
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(WORKDIR.parent)}
    proc = await asyncio.create_subprocess_exec(
        _cli(), *args, cwd=WORKDIR, env=env,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await proc.communicate(prompt.encode("utf-8"))
    except asyncio.CancelledError:
        proc.kill()
        raise
    finally:
        cfg.unlink(missing_ok=True)
    try:
        data = json.loads(out.decode("utf-8"))
    except ValueError:
        raise AIError(f"bad output: {out[:300]!r} {err[:300]!r}") from None
    if data.get("is_error"):
        raise AIError(str(data.get("result"))[:500])
    return str(data.get("result", "")).strip()
