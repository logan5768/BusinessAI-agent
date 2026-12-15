"""MCP-сервер (stdio, JSON-RPC) с инструментами помощника — для движка `subscription`.

Запускается CLI-агентом на время одного запроса. Контекст приходит в окружении:
AI_REQUEST (id запроса), AI_LEVEL (1 или 2), AI_DEPT (отдел сотрудника).
"""

import json
import os
import sys

from ..assistant_tools import ToolContext, call_tool, tools_for

PROTOCOL = "2025-06-18"

CTX = ToolContext(
    request=os.environ.get("AI_REQUEST", ""),
    level2=os.environ.get("AI_LEVEL") == "2",
    dept=os.environ.get("AI_DEPT", ""),
)


def handle(req: dict) -> dict | None:
    method, rid = req.get("method"), req.get("id")
    if rid is None:
        return None  # уведомление
    if method == "initialize":
        result = {"protocolVersion": req.get("params", {}).get("protocolVersion", PROTOCOL),
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "assistant", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": s}
                            for n, (_, d, s) in tools_for(CTX).items()]}
    elif method == "tools/call":
        p = req.get("params", {})
        text, is_error = call_tool(CTX, p.get("name", ""), p.get("arguments") or {})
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
