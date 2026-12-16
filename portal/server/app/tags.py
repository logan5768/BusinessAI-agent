"""Теги сотрудников (хранятся в базе, в памяти — копия для быстрых проверок).

Правила: у сотрудника один тег (User.department), теги не складываются. Топик с шариком — отдел;
его тег называется так же, как топик, и цвет у них один. Тег может существовать без топика,
топик отдела без тега — нет. У тега свои права: второй уровень доступа (special — взять тег можно
только войдя по QR второго уровня) и редактирование портала (admin). Теги создают администраторы,
теги с правами — только владелец. Сотрудник выбирает себе тег сам из доступных ему.
При первом запуске теги берутся из настроек компании (departments, special_tags)."""

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .company import company
from .models import Event, Tag, Topic, User

PALETTE = 12
_cache: list[dict] = []


def _norm(s: str) -> str:
    return " ".join((s or "").casefold().replace("ё", "е").split())


def all_tags() -> list[dict]:
    return list(_cache)


def departments() -> list[str]:
    """Все теги: любой может стать тегом сотрудника и отдела."""
    return [t["name"] for t in _cache]


def public() -> list[str]:
    """Теги без особых прав — их можно выбрать при входе по общему QR."""
    return [t["name"] for t in _cache if not t["special"] and not t["admin"]]


def special() -> list[str]:
    return [t["name"] for t in _cache if t["special"]]


def names() -> set[str]:
    return {t["name"] for t in _cache}


def is_department(name: str | None) -> bool:
    return bool(name) and name in departments()


def info(name: str | None) -> dict | None:
    return next((t for t in _cache if t["name"] == name), None)


def grants_admin(name: str | None) -> bool:
    t = info(name)
    return bool(t and t["admin"])


def check_take(name: str | None, level: int, role: str) -> None:
    """Можно ли сотруднику (уровень доступа, роль) носить этот тег."""
    t = info(name)
    if t is None:
        raise HTTPException(422, "Нет такого тега")
    if t["special"] and level < 2:
        raise HTTPException(403, "Тег второго уровня — только по QR второго уровня")
    if t["admin"] and role not in ("owner", "admin"):
        raise HTTPException(403, "Тег с правом редактировать портал выдаёт владелец")


def department_color(title: str) -> int | None:
    """Цвет шарика топика: если есть тег с таким же названием."""
    key = _norm(title)
    return next((t["color"] for t in _cache if _norm(t["name"]) == key), None)


async def refresh(session: AsyncSession) -> None:
    rows = (await session.scalars(select(Tag).order_by(Tag.special, Tag.position, Tag.created_at))).all()
    _cache[:] = [{"name": t.name, "color": t.color, "special": bool(t.special), "level": 2 if t.special else 1,
                  "admin": bool(t.admin)} for t in rows]


async def load(session: AsyncSession) -> None:
    """Теги из базы; в пустую базу — из настроек компании (со старых названий отделов на названия топиков)."""
    if not await session.scalar(select(func.count()).select_from(Tag)):
        rename = {}
        names_: list[str] = []
        for tag, topic in company.departments.items():
            if topic not in names_:
                names_.append(topic)
            if tag != topic:
                rename[tag] = topic
        for i, n in enumerate(names_):
            session.add(Tag(name=n[:60], color=i % PALETTE, special=False, position=i))
        for i, n in enumerate(company.special_tags):
            session.add(Tag(name=n[:60], color=(len(names_) + i) % PALETTE, special=True, position=i))
        await session.flush()
        if rename:
            await _rename_everywhere(session, rename)
        await session.commit()
    # раньше теги складывались: оставить один — особый (он важнее), иначе отдел
    for u in (await session.scalars(select(User).where(User.assistant_level.is_(None)))).all():
        if u.tags:
            u.department, u.tags = u.tags[0], []
    await session.commit()
    await refresh(session)


async def _rename_everywhere(session: AsyncSession, rename: dict[str, str | None]) -> None:
    """Переименовать (или убрать — None) теги у сотрудников, в правилах топиков и в событиях."""
    def fix(lst):
        out = []
        for t in lst or []:
            n = rename.get(t, t)
            if n and n not in out:
                out.append(n)
        return out
    for u in (await session.scalars(select(User))).all():
        if u.department in rename:
            u.department = rename[u.department]
        if any(t in rename for t in u.tags or []):
            u.tags = fix(u.tags)
    for t in (await session.scalars(select(Topic))).all():
        if any(x in rename for x in (t.write_tags or []) + (t.inbox_tags or [])):
            t.write_tags, t.inbox_tags = fix(t.write_tags), fix(t.inbox_tags)
    for e in (await session.scalars(select(Event))).all():
        if any(x in rename for x in e.tags or []):
            e.tags = fix(e.tags)


def _clean(name: str) -> str:
    name = " ".join((name or "").split())[:32]
    if not name:
        raise HTTPException(422, "Нужно название тега")
    return name


async def _free_color(session: AsyncSession) -> int:
    used = [t["color"] for t in _cache]
    return min(range(PALETTE), key=lambda c: (used.count(c), c))


async def create(session: AsyncSession, name: str, special_: bool = False, admin: bool = False) -> Tag:
    name = _clean(name)
    if any(_norm(n) == _norm(name) for n in names()):
        raise HTTPException(409, "Такой тег уже есть")
    pos = (await session.scalar(select(func.max(Tag.position)).where(Tag.special.is_(special_)))) or 0
    tag = Tag(name=name, color=await _free_color(session), special=special_, admin=admin, position=pos + 1)
    session.add(tag)
    await session.commit()
    await refresh(session)
    return tag


async def update(session: AsyncSession, old: str, name: str | None = None, color: int | None = None,
                 special_: bool | None = None, admin: bool | None = None) -> Tag:
    tag = await session.get(Tag, old)
    if tag is None:
        raise HTTPException(404, "Нет такого тега")
    if color is not None:
        tag.color = int(color) % PALETTE
    if special_ is not None:
        tag.special = special_
    if admin is not None:
        tag.admin = admin
    if name is not None and _clean(name) != old:
        new = _clean(name)
        if any(_norm(n) == _norm(new) for n in names() if n != old):
            raise HTTPException(409, "Такой тег уже есть")
        # топик отдела переименовывается вместе с тегом
        for t in (await session.scalars(select(Topic))).all():
            if _norm(t.title) == _norm(old):
                t.title = new
        await session.delete(tag)
        await session.flush()
        session.add(Tag(name=new, color=tag.color, special=tag.special, admin=tag.admin, position=tag.position,
                        created_at=tag.created_at))
        await _rename_everywhere(session, {old: new})
    await session.commit()
    await refresh(session)
    return await session.get(Tag, name and _clean(name) or old)


async def delete(session: AsyncSession, name: str) -> None:
    """Удалить тег: снимается с сотрудников и из правил; топик отдела становится обычным топиком."""
    tag = await session.get(Tag, name)
    if tag is None:
        raise HTTPException(404, "Нет такого тега")
    await session.delete(tag)
    await _rename_everywhere(session, {name: None})
    await session.commit()
    await refresh(session)


async def ensure_department(session: AsyncSession, title: str, special_: bool = False) -> None:
    """Топик создан как топик отдела — у него должен быть тег с таким же названием.
    Топик отдела в группе второго уровня — тег второго уровня: взять его можно только по QR второго уровня."""
    if department_color(title) is None:
        await create(session, title, special_=special_)
