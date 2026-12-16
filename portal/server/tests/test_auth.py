from sqlalchemy import select

from app import db
from app.models import LinkCode

from .conftest import make_invite, register


async def group_qr(owner, level=1, **kw) -> str:
    r = await owner.post("/api/admin/invites", json={"kind": "group", "level": level, **kw})
    assert r.status_code == 200, r.text
    return r.json()["url"].rsplit("/", 1)[1]


async def test_owner_and_employee_registration(owner, make_client):
    me = (await owner.get("/api/me")).json()
    assert me["role"] == "owner" and me["level"] == 2

    token = await group_qr(owner)
    info = (await make_client().get(f"/api/join/{token}")).json()
    assert info["kind"] == "group" and "Склад" in info["departments"]

    emp = make_client("employee-phone")
    me = await register(emp, token, "Иван", "Петров", "Склад")
    assert me["level"] == 1 and me["role"] == "member" and me["department"] == "Склад"

    events = (await owner.get("/api/admin/events")).json()
    reg = [e for e in events if e["event"] == "register"][0]
    assert reg["full_name"] == "Иван Петров" and reg["user_agent"] == "employee-phone"


async def test_join_validation(owner, make_client):
    token = await group_qr(owner)
    c = make_client()
    r = await c.post(f"/api/join/{token}", json={"first_name": "Иван", "last_name": "Петров", "department": "Нет"})
    assert r.status_code == 422
    r = await c.post(f"/api/join/{token}", json={"first_name": "123", "last_name": "Петров", "department": "Склад"})
    assert r.status_code == 422
    r = await c.get("/api/join/неттакого")
    assert r.status_code == 404


async def test_csrf_header_required(make_client):
    token = await make_invite(kind="group", level=1)
    c = make_client()
    r = await c.post(f"/api/join/{token}", json={"first_name": "А", "last_name": "Б", "department": "Склад"},
                     headers={"X-Portal": ""})
    assert r.status_code == 403


async def test_level2_qr_and_permissions(owner, make_client):
    token2 = await group_qr(owner, level=2)
    boss = make_client()
    assert (await register(boss, token2, "Анна", "Смирнова", "Офис"))["level"] == 2

    # админ без роли владельца не выпускает QR второго уровня
    token1 = await group_qr(owner)
    adm = make_client()
    adm_me = await register(adm, token1, "Пётр", "Админов", "Офис")
    r = await owner.patch(f"/api/admin/users/{adm_me['id']}", json={"role": "admin"})
    assert r.status_code == 200
    r = await adm.post("/api/admin/invites", json={"kind": "group", "level": 2})
    assert r.status_code == 403
    assert (await adm.post("/api/admin/invites", json={"kind": "group", "level": 1})).status_code == 200
    # и не меняет теги и уровень
    r = await adm.patch(f"/api/admin/users/{adm_me['id']}", json={"level": 2})
    assert r.status_code == 403
    # обычный сотрудник в админку не попадает
    emp = make_client()
    await register(emp, token1, "Иван", "Петров", "Склад")
    assert (await emp.get("/api/admin/users")).status_code == 403


async def test_logged_in_user_upgrades_with_level2_qr(owner, make_client):
    emp = make_client()
    me = await register(emp, await group_qr(owner), "Иван", "Петров", "Склад")
    r = await emp.post(f"/api/join/{await group_qr(owner, level=2)}", json={})
    assert r.status_code == 200 and r.json()["upgraded"] and r.json()["me"]["id"] == me["id"]
    assert (await emp.get("/api/me")).json()["level"] == 2


async def test_link_second_device_by_code(owner, make_client):
    phone = make_client("phone")
    me = await register(phone, await group_qr(owner), "Иван", "Петров", "Склад")

    laptop = make_client("laptop")
    r = await laptop.post("/api/auth/link/start", json={"first_name": "иван", "last_name": "ПЕТРОВ"})
    req_id = r.json()["request_id"]
    async with db.Session() as s:
        code = (await s.scalars(select(LinkCode))).one().code

    assert (await laptop.post("/api/auth/link/confirm", json={"request_id": req_id, "code": "00000" if code != "00000" else "11111"})).status_code == 400
    r = await laptop.post("/api/auth/link/confirm", json={"request_id": req_id, "code": code})
    assert r.status_code == 200 and r.json()["me"]["id"] == me["id"]
    devices = (await laptop.get("/api/devices")).json()
    assert len(devices) == 2 and sum(d["current"] for d in devices) == 1
    # код одноразовый
    assert (await make_client().post("/api/auth/link/confirm", json={"request_id": req_id, "code": code})).status_code == 400


async def test_link_unknown_name_looks_the_same(make_client):
    r = await make_client().post("/api/auth/link/start", json={"first_name": "Нет", "last_name": "Такого"})
    assert r.status_code == 200 and "request_id" in r.json()
    async with db.Session() as s:
        assert (await s.scalars(select(LinkCode))).first() is None


async def test_link_attempts_limited(owner, make_client):
    await register(make_client(), await group_qr(owner), "Иван", "Петров", "Склад")
    c = make_client()
    req_id = (await c.post("/api/auth/link/start", json={"first_name": "Иван", "last_name": "Петров"})).json()["request_id"]
    async with db.Session() as s:
        code = (await s.scalars(select(LinkCode))).one().code
    wrong = "00000" if code != "00000" else "11111"
    for _ in range(5):
        await c.post("/api/auth/link/confirm", json={"request_id": req_id, "code": wrong})
    assert (await c.post("/api/auth/link/confirm", json={"request_id": req_id, "code": code})).status_code == 400


async def test_revoke_device_and_logout(owner, make_client):
    phone = make_client()
    await register(phone, await group_qr(owner), "Иван", "Петров", "Склад")
    dev_id = (await phone.get("/api/me")).json()["device_id"]
    assert (await phone.delete(f"/api/devices/{dev_id}")).status_code == 200
    assert (await phone.get("/api/me")).status_code == 401


async def test_personal_qr_and_block(owner, make_client):
    phone = make_client()
    me = await register(phone, await group_qr(owner), "Иван", "Петров", "Склад")
    r = await owner.post("/api/admin/invites", json={"kind": "personal", "user_id": me["id"]})
    token = r.json()["url"].rsplit("/", 1)[1]
    assert r.json()["max_uses"] == 1
    png = await owner.get(f"/api/admin/invites/{r.json()['id']}/qr.png")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"

    new_phone = make_client()
    assert (await new_phone.get(f"/api/join/{token}")).json()["user_name"] == "Иван Петров"
    r = await new_phone.post(f"/api/join/{token}", json={})
    assert r.json()["me"]["id"] == me["id"]
    assert (await make_client().post(f"/api/join/{token}", json={})).status_code == 404  # одноразовый

    assert (await owner.patch(f"/api/admin/users/{me['id']}", json={"blocked": True})).status_code == 200
    assert (await phone.get("/api/me")).status_code == 401
    assert (await new_phone.get("/api/me")).status_code == 401


async def test_one_tag_with_rights(owner, make_client):
    emp = make_client()
    me = await register(emp, await group_qr(owner), "Иван", "Петров", "Склад")
    # тег второго уровня — только второму уровню (QR второго уровня или уровень от владельца)
    assert (await owner.patch(f"/api/admin/users/{me['id']}", json={"department": "Руководитель"})).status_code == 422
    assert (await emp.patch("/api/me", json={"department": "Руководитель"})).status_code == 403
    r = await owner.patch(f"/api/admin/users/{me['id']}", json={"department": "Руководитель", "level": 2})
    assert r.status_code == 200 and r.json()["level"] == 2 and r.json()["department"] == "Руководитель"
    # тег один: выбор нового заменяет прежний
    r = await emp.patch("/api/me", json={"department": "Документы"})
    assert r.status_code == 200 and r.json()["department"] == "Документы" and r.json()["tags"] == []
    assert (await emp.patch("/api/me", json={"department": "Нет такого"})).status_code == 422
    # тег с правом редактировать портал: создаёт владелец, сам взять сотрудник не может, выдаёт владелец
    assert (await owner.post("/api/admin/tags", json={"name": "Мастер", "admin": True})).status_code == 200
    assert not (await emp.get("/api/me")).json()["admin"]
    assert (await emp.patch("/api/me", json={"department": "Мастер"})).status_code == 403
    assert (await owner.patch(f"/api/admin/users/{me['id']}", json={"department": "Мастер"})).status_code == 200
    assert (await emp.get("/api/me")).json()["admin"]
    assert (await emp.get("/api/admin/users")).status_code == 200            # тег дал право редактировать портал
    assert (await emp.post("/api/admin/tags", json={"name": "Кадры", "admin": True})).status_code == 403
    assert (await emp.post("/api/admin/tags", json={"name": "Кадры"})).status_code == 200


async def test_admin_turns_off_festive_look(owner, make_client):
    emp = make_client()
    await register(emp, await group_qr(owner), "Пётр", "Сидоров", "Склад")
    assert (await emp.get("/api/company")).json()["festive"] is True
    assert (await emp.patch("/api/admin/look", json={"festive": False})).status_code == 403
    assert (await owner.patch("/api/admin/look", json={"festive": False})).status_code == 200
    assert (await emp.get("/api/company")).json()["festive"] is False
    await owner.patch("/api/admin/look", json={"festive": True})
    assert (await emp.get("/api/company")).json()["festive"] is True
