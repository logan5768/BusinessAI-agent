"""Демо-режим: наполнение пустого портала и вход без QR."""
from dataclasses import replace

from sqlalchemy import func, select

from app import db, demo
from app.models import Message, PollVote, Reaction, User
from app.routers import demo as demo_router
from app.settings import settings


async def test_demo_seed_and_login(make_client, monkeypatch):
    async with db.Session() as s:
        assert await demo.seed_demo(s)
        assert not await demo.seed_demo(s)             # второй раз ничего не делает
        assert await s.scalar(select(func.count()).select_from(User).where(User.assistant_level.is_(None))) == 30
        assert await s.scalar(select(func.count()).select_from(Message)) > 40
        assert await s.scalar(select(func.count()).select_from(PollVote)) > 0
        assert await s.scalar(select(func.count()).select_from(Reaction)) > 0

    c = make_client()
    assert (await c.get("/api/demo")).status_code == 404    # обычный портал: входа без QR нет

    monkeypatch.setattr(demo_router, "settings", replace(settings, demo=True))
    people = (await c.get("/api/demo")).json()["people"]
    maria = next(p for p in people if p["name"] == "Мария Ковалёва")
    r = await c.post(f"/api/demo/login/{maria['id']}")
    assert r.status_code == 200 and r.json()["me"]["full_name"] == "Мария Ковалёва"
    chats = (await c.get("/api/chats")).json()
    assert [x["kind"] for x in chats][:2] == ["assistant", "group"]
    assert not any(x["kind"] == "group" and x["level"] == 2 for x in chats)   # второй уровень ей не виден
    group = next(x for x in chats if x["kind"] == "group")
    topics = (await c.get(f"/api/chats/{group['id']}")).json()["topics"]
    assert topics[0]["title"] == "Оповещения" and topics[0]["pinned"]
    work = next(t for t in topics if t["title"] == "Производство")
    msgs = (await c.get(f"/api/chats/{group['id']}/messages", params={"topic_id": work["id"]})).json()["messages"]
    kinds = {a["kind"] for m in msgs for a in m["attachments"]}
    assert {"photo", "file"} <= kinds
    assert (await c.post("/api/demo/login/999999")).status_code == 404
