"""Тесты помощника вместе с настоящим сервером портала (в одном процессе, без сети)."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]          # portal/
_tmp = Path(tempfile.mkdtemp(prefix="kot-test-"))
os.environ.update({
    "PORTAL_DATA_DIR": str(_tmp / "portal"), "DATABASE_URL": f"sqlite+aiosqlite:///{_tmp / 'portal.db'}",
    "PUBLIC_URL": "http://testserver", "COMPANY_CONFIG": str(ROOT / "config" / "company.example.yaml"),
    "PORTAL_WEB_DIR": str(_tmp / "no-web"), "ASSISTANT_TOKEN_1": "kot1-secret", "ASSISTANT_TOKEN_2": "kot2-secret",
    "EMOJI_DATA": str(ROOT / "server" / "tests" / "emoji_data.json"),
})
sys.path.insert(0, str(ROOT / "server"))

import httpx  # noqa: E402
from app import db  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import auth  # noqa: E402

from kot import engines  # noqa: E402
from kot.house import House  # noqa: E402
from kot.portal import Portal  # noqa: E402
from kot.worker import Kot  # noqa: E402


@pytest.fixture(autouse=True)
async def fresh_db():
    from app import models  # noqa: F401
    from app.chats import seed
    async with db.engine.begin() as conn:
        await conn.run_sync(db.Base.metadata.drop_all)
        await conn.run_sync(db.Base.metadata.create_all)
    async with db.Session() as s:
        await seed(s)
    for limit in (auth.join_limit, auth.link_start_limit, auth.link_confirm_limit):
        limit.reset()
    yield
    engines.override = None


def user_client(ua="test") -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                             headers={"X-Portal": "1", "User-Agent": ua})


async def invite(**kw) -> str:
    from app.routers.admin import create_invite
    async with db.Session() as s:
        inv = await create_invite(s, **kw)
        await s.commit()
        return inv.token


async def join(token, first, last, dept) -> tuple[httpx.AsyncClient, dict]:
    c = user_client()
    r = await c.post(f"/api/join/{token}", json={"first_name": first, "last_name": last, "department": dept})
    assert r.status_code == 200, r.text
    return c, r.json()["me"]


@pytest.fixture
async def people():
    """Владелец (уровень 2) и сотрудник склада (уровень 1)."""
    owner, mo = await join(await invite(kind="owner", level=2, max_uses=1), "Ольга", "Владелец", "Офис")
    emp, me = await join(await invite(kind="group", level=1), "Иван", "Петров", "Склад")
    return (owner, mo), (emp, me)


@pytest.fixture
def make_kot(tmp_path):
    def make(level: int) -> Kot:
        portal = Portal("http://testserver", f"kot{level}-secret", transport=httpx.ASGITransport(app=app))
        return Kot(portal, House(tmp_path / f"house{level}"))
    return make


class Script:
    """Сценарный ИИ-движок: функция (prompt, ctx) -> текст; может вызывать инструменты помощника."""

    def __init__(self, fn):
        self.fn, self.calls = fn, []

    async def ask(self, prompt, system, ctx):
        self.calls.append((prompt, system, ctx))
        return await self.fn(prompt, ctx)


async def drain(kot: Kot) -> list[dict]:
    if not kot.info:
        await kot.start()
    batch = await kot.portal.tasks(timeout=0)
    for t in batch:
        await kot.process(t)
    return batch


async def assistant_chat(client, level: int) -> int:
    return next(c["id"] for c in (await client.get("/api/chats")).json()
                if c["kind"] == "assistant" and c["peer"]["assistant_level"] == level)


async def last_messages(client, chat_id, topic_id=None, n=10) -> list[dict]:
    params = {"topic_id": topic_id} if topic_id else {}
    return (await client.get(f"/api/chats/{chat_id}/messages", params=params)).json()["messages"][-n:]
