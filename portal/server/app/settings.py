"""Настройки сервера из переменных окружения."""

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # portal/server


@dataclass(frozen=True)
class Settings:
    database_url: str
    public_url: str          # https://portal.example.com — для ссылок в QR
    company_config: Path
    data_dir: Path           # вложения и прочие файлы
    web_dir: Path            # собранный веб-интерфейс
    max_upload_mb: int       # предел одного файла
    assistant_tokens: dict   # уровень -> токен ИИ помощника (ASSISTANT_TOKEN_1, ASSISTANT_TOKEN_2)
    links: list              # другие порталы на экране входа [(название, адрес)] (PORTAL_LINKS)
    demo: bool               # демо-режим: портал с примером переписки, вход без QR (PORTAL_DEMO=1)

    @property
    def cookie_secure(self) -> bool:
        return self.public_url.startswith("https://")


def load() -> Settings:
    data_dir = Path(os.environ.get("PORTAL_DATA_DIR") or ROOT / "data")
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        database_url=os.environ.get("DATABASE_URL") or f"sqlite+aiosqlite:///{data_dir / 'portal.db'}",
        public_url=(os.environ.get("PUBLIC_URL") or "http://localhost:8000").rstrip("/"),
        company_config=Path(os.environ.get("COMPANY_CONFIG") or ROOT.parent / "config" / "company.yaml"),
        data_dir=data_dir,
        web_dir=Path(os.environ.get("PORTAL_WEB_DIR") or ROOT.parent / "web" / "dist"),
        max_upload_mb=int(os.environ.get("MAX_UPLOAD_MB") or 200),
        assistant_tokens={lvl: tok for lvl in (1, 2) if (tok := os.environ.get(f"ASSISTANT_TOKEN_{lvl}", ""))},
        links=[tuple(x.split("|", 1)) for x in (os.environ.get("PORTAL_LINKS") or "").split(";") if "|" in x],
        demo=os.environ.get("PORTAL_DEMO", "").lower() in ("1", "true", "yes"),
    )


settings = load()
