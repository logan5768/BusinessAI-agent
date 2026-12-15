import hashlib
import os
import secrets
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

# имя cookie входа; у демо-портала своё, чтобы на одном адресе он не выходил из рабочего портала
COOKIE = os.environ.get("SESSION_COOKIE") or "sid"
COOKIE_MAX_AGE = 400 * 24 * 3600  # больше года: устройство остаётся в портале, пока его не завершат


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_code() -> str:
    return f"{secrets.randbelow(100000):05d}"


def client_ip(request: Request) -> str:
    # за обратным прокси (Caddy) настоящий адрес — первый в X-Forwarded-For
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else ""))[:64]


def user_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")[:300]


def check_csrf(request: Request) -> None:
    """Меняющие запросы — только из своего веб-интерфейса: он шлёт заголовок X-Portal."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-portal") != "1":
        raise HTTPException(403, "missing X-Portal header")


class RateLimit:
    """Простое ограничение частоты по ключу (IP): не больше limit событий за window секунд."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def hit(self, key: str) -> None:
        t = time.monotonic()
        q = self._hits[key]
        while q and q[0] < t - self.window:
            q.popleft()
        if len(q) >= self.limit:
            raise HTTPException(429, "Слишком много попыток. Подождите минуту.")
        q.append(t)

    def reset(self) -> None:
        self._hits.clear()
