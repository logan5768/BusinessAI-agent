import os
import tempfile
from pathlib import Path

import pytest

_tmp = Path(tempfile.mkdtemp(prefix="portal-test-"))
os.environ["PORTAL_DATA_DIR"] = str(_tmp)
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp / 'test.db'}"
os.environ["PUBLIC_URL"] = "http://testserver"
os.environ["COMPANY_CONFIG"] = str(Path(__file__).resolve().parents[2] / "config" / "company.example.yaml")
os.environ["PORTAL_WEB_DIR"] = str(_tmp / "no-web")
os.environ["EMOJI_DATA"] = str(Path(__file__).with_name("emoji_data.json"))
os.environ["ASSISTANT_TOKEN_1"] = "kot1-secret"
os.environ["ASSISTANT_TOKEN_2"] = "kot2-secret"

import httpx  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import auth  # noqa: E402

HEADERS = {"X-Portal": "1"}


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


@pytest.fixture
def make_client():
    clients = []

    def make(ua: str = "test-agent") -> httpx.AsyncClient:
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                              headers={**HEADERS, "User-Agent": ua})
        clients.append(c)
        return c
    yield make


async def make_invite(**kw):
    from app.routers.admin import create_invite
    async with db.Session() as s:
        inv = await create_invite(s, **kw)
        await s.commit()
        return inv.token


async def register(client, token, first="Иван", last="Петров", dept="Склад"):
    r = await client.post(f"/api/join/{token}", json={"first_name": first, "last_name": last, "department": dept})
    assert r.status_code == 200, r.text
    return r.json()["me"]


@pytest.fixture
async def owner(make_client):
    c = make_client("owner-phone")
    token = await make_invite(kind="owner", level=2, max_uses=1)
    await register(c, token, "Ольга", "Владелец", "Офис")
    return c
