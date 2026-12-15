"""Рассылка событий по открытым WebSocket-соединениям.

По умолчанию — в памяти процесса (один экземпляр сервера). Для нескольких экземпляров
интерфейс тот же, реализация через Redis pub/sub подключается переменной REDIS_URL.
"""

import asyncio
import json
import logging
from collections import defaultdict

from fastapi import WebSocket

log = logging.getLogger(__name__)


class Hub:
    def __init__(self) -> None:
        self._conns: dict[int, set[WebSocket]] = defaultdict(set)   # user_id -> соединения

    def connect(self, user_id: int, ws: WebSocket) -> None:
        self._conns[user_id].add(ws)

    def disconnect(self, user_id: int, ws: WebSocket) -> None:
        self._conns[user_id].discard(ws)
        if not self._conns[user_id]:
            self._conns.pop(user_id, None)

    def online(self, user_id: int) -> bool:
        return bool(self._conns.get(user_id))

    def online_users(self) -> set[int]:
        return set(self._conns)

    async def to_users(self, user_ids, event: dict) -> None:
        data = json.dumps(event, ensure_ascii=False, default=str)
        sends = [ws.send_text(data) for uid in set(user_ids) for ws in list(self._conns.get(uid, ()))]
        if sends:
            for res in await asyncio.gather(*sends, return_exceptions=True):
                if isinstance(res, Exception):
                    log.debug("ws send failed: %s", res)

    async def to_user(self, user_id: int, event: dict) -> None:
        await self.to_users([user_id], event)


hub = Hub()
