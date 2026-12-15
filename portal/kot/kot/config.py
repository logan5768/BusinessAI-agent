"""Настройки помощника из окружения. Секреты помощника лежат в его домике: HOUSE_DIR/secrets/kot.env."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    portal_url: str      # адрес сервера портала, например http://server:8000
    token: str           # токен помощника (ASSISTANT_TOKEN_1 / _2 на сервере)
    house: Path          # домик помощника
    max_parallel: int    # сколько задач одновременно


def load() -> Config:
    house = Path(os.environ.get("HOUSE_DIR") or "/house")
    secrets = house / "secrets" / "kot.env"
    if secrets.exists():
        load_dotenv(secrets, override=False)   # ключи и токены этого домика
    token = os.environ.get("ASSISTANT_TOKEN", "")
    if not token:
        raise SystemExit("Нужен ASSISTANT_TOKEN (в окружении или в HOUSE_DIR/secrets/kot.env)")
    return Config(
        portal_url=(os.environ.get("PORTAL_URL") or "http://localhost:8000").rstrip("/"),
        token=token,
        house=house,
        max_parallel=int(os.environ.get("AI_MAX_PARALLEL") or 2),
    )
