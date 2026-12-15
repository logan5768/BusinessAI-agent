"""Движок `subscription`: CLI-агент по подписке (AI_CLI_BIN), один запуск на запрос.

Агент работает в пустой папке домика (work/), встроенные инструменты выключены и запрещены
поимённо, всё не разрешённое явно отклоняется. Ему доступен только MCP-сервер помощника
(kot.mcp_server), а тот — только API портала с токеном этого помощника и его домик.
"""

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

from ..tools import Ctx
from . import AIError

DENIED = "Bash,PowerShell,Read,Edit,Write,Glob,Grep,NotebookEdit,WebFetch,WebSearch"
PACKAGE_ROOT = Path(__file__).resolve().parents[2]


async def ask(prompt: str, system: str, ctx: Ctx) -> str:
    cli = os.environ.get("AI_CLI_BIN") or ""
    if not cli:
        raise AIError("для AI_ENGINE=subscription нужен AI_CLI_BIN")
    work = ctx.house.root / "work"
    work.mkdir(parents=True, exist_ok=True)
    cfg = work / f"mcp_{ctx.request}.json"
    cfg.write_text(json.dumps({"mcpServers": {"kot": {
        "type": "stdio", "command": sys.executable, "args": ["-X", "utf8", "-m", "kot.mcp_server"],
        "env": {"KOT_CTX": ctx.dump(), "PYTHONPATH": str(PACKAGE_ROOT)},
    }}}), encoding="utf-8")
    args = ["-p", "--output-format", "json", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
            "--no-session-persistence", "--permission-mode", "dontAsk", "--disallowedTools", DENIED,
            "--mcp-config", str(cfg), "--allowedTools", "mcp__kot", "--system-prompt", system]
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(work.parent)}
    proc = await asyncio.create_subprocess_exec(shutil.which(cli) or cli, *args, cwd=work, env=env,
                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE)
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
