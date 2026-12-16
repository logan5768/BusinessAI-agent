"""MCP-сервер (stdio, JSON-RPC) с инструментами помощника — для движка `subscription`.
Контекст запроса приходит в KOT_CTX; доступ к порталу — токеном помощника из его окружения."""

import asyncio
import json
import os
import sys

from . import connectors
from .config import load
from .house import House
from .portal import Portal
from .tools import Ctx, call, tools_for

PROTOCOL = "2025-06-18"


def make_ctx(portal: Portal | None = None) -> Ctx:
    cfg = load()
    raw = json.loads(os.environ.get("KOT_CTX", "{}"))
    house = House(cfg.house)
    return Ctx(level=raw.get("level", 1), request=raw.get("request", ""), requester=raw.get("requester", {}),
               chat=raw.get("chat", {}), topic=raw.get("topic"), portal=portal or Portal(cfg.portal_url, cfg.token),
               house=house, connectors=connectors.load(house.root / "secrets"), message_id=raw.get("message_id"))


async def run_tool(name: str, args: dict) -> tuple[str, bool]:
    ctx = make_ctx()
    try:
        return await call(ctx, name, args)
    finally:
        await ctx.portal.close()


def handle(req: dict) -> dict | None:
    method, rid = req.get("method"), req.get("id")
    if rid is None:
        return None
    if method == "initialize":
        result = {"protocolVersion": req.get("params", {}).get("protocolVersion", PROTOCOL),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "kot", "version": "1.0"}}
    elif method == "tools/list":
        ctx = make_ctx(portal=Portal("http://unused", "-"))
        result = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (_, d, s) in tools_for(ctx).items()]}
    elif method == "tools/call":
        p = req.get("params", {})
        text, is_error = asyncio.run(run_tool(p.get("name", ""), p.get("arguments") or {}))
        result = {"content": [{"type": "text", "text": text}], **({"isError": True} if is_error else {})}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def main() -> None:
    out = sys.stdout.buffer
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            resp = handle(json.loads(line))
        except ValueError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False).encode("utf-8") + b"\n")
            out.flush()


if __name__ == "__main__":
    main()
