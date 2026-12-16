"""Демо-режим (PORTAL_DEMO=1): пустой портал наполняется сотрудниками и перепиской, которая
показывает все возможности — топики, ответы, правки, фото, видео, голосовые, файлы, опросы,
реакции, закрепы, пересылку, приём документов, личные чаты, группу второго уровня и ИИ помощника.
Вход без QR: на первом экране выбирается сотрудник. ИИ помощник в демо отвечает заготовкой.

Демо запускается отдельным порталом со своей базой (deploy/docker-compose.demo.yml).
"""

import asyncio
import io
import logging
import random
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import UploadFile
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from . import chats as C
from . import db, media
from .models import Chat, ChatMember, Message, Pin, PollVote, Reaction, Topic, User, now
from .settings import settings

log = logging.getLogger(__name__)

# имя, фамилия, отдел, особые теги, уровень доступа, роль, кто это (для экрана входа)
PEOPLE = [
    ("Анна", "Соколова", "Офис", ["Руководитель"], 2, "owner", "Руководитель, владелец портала"),
    ("Игорь", "Лебедев", "Производство", [], 1, "admin", "Мастер цеха, администратор"),
    ("Мария", "Ковалёва", "Продажи", [], 1, "member", "Менеджер по продажам"),
    ("Дмитрий", "Орлов", "Склад", [], 1, "member", "Кладовщик"),
    ("Елена", "Морозова", "Офис", ["Документы"], 2, "member", "Документы и оплаты, второй уровень доступа"),
    ("Сергей", "Павлов", "Производство", [], 1, "member", "Оператор станка"),
    # остальной коллектив — чтобы демо выглядело как живая компания
    ("Алексей", "Кузнецов", "Производство", [], 1, "member", "Оператор ЧПУ"),
    ("Павел", "Смирнов", "Производство", [], 1, "member", "Оператор ЧПУ"),
    ("Роман", "Васильев", "Производство", [], 1, "member", "Оператор ЧПУ"),
    ("Олег", "Зайцев", "Производство", [], 1, "member", "Оператор ЧПУ"),
    ("Николай", "Попов", "Производство", [], 1, "member", "Сборщик"),
    ("Виктор", "Новиков", "Производство", [], 1, "member", "Сборщик"),
    ("Андрей", "Фёдоров", "Производство", [], 1, "member", "Сборщик"),
    ("Максим", "Волков", "Производство", [], 1, "member", "Сборщик"),
    ("Юрий", "Алексеев", "Производство", [], 1, "member", "Сборщик"),
    ("Владимир", "Егоров", "Производство", [], 1, "member", "Бригадир"),
    ("Артём", "Николаев", "Склад", [], 1, "member", "Кладовщик"),
    ("Евгений", "Макаров", "Склад", [], 1, "member", "Водитель погрузчика"),
    ("Илья", "Андреев", "Склад", [], 1, "member", "Грузчик"),
    ("Ольга", "Степанова", "Продажи", [], 1, "member", "Менеджер по продажам"),
    ("Татьяна", "Яковлева", "Продажи", [], 1, "member", "Менеджер по продажам"),
    ("Кирилл", "Белов", "Продажи", [], 1, "member", "Менеджер по работе с сетями"),
    ("Светлана", "Романова", "Офис", [], 1, "member", "Дизайнер"),
    ("Денис", "Григорьев", "Офис", [], 1, "member", "Конструктор"),
    ("Анастасия", "Лазарева", "Офис", [], 1, "member", "Дизайнер"),
    ("Михаил", "Медведев", "Склад", [], 1, "member", "Закупки и логистика"),
    ("Ксения", "Ершова", "Склад", [], 1, "member", "Закупки и логистика"),
    ("Наталья", "Никитина", "Офис", [], 1, "member", "Офис-менеджер"),
    ("Ирина", "Соболева", "Офис", ["Документы"], 2, "member", "Бухгалтер, второй уровень доступа"),
    ("Юлия", "Королёва", "Офис", ["Документы"], 2, "member", "Кадры, второй уровень доступа"),
]


def people_payload(users: list[User]) -> list[dict]:
    about = {f"{p[0]} {p[1]}": p[6] for p in PEOPLE}
    return [{"id": u.id, "name": u.full_name, "department": u.department, "tags": u.tags, "level": u.level,
             "role": u.role, "about": about.get(u.full_name, "")} for u in users]


async def demo_people(session: AsyncSession) -> list[User]:
    names = [f"{p[0]} {p[1]}" for p in PEOPLE]
    users = (await session.scalars(select(User).where(User.assistant_level.is_(None), User.blocked.is_(False)))).all()
    return sorted([u for u in users if u.full_name in names], key=lambda u: names.index(u.full_name))


# --- картинки, документы, голос и видео для демо -------------------------------------------------

def _font(size: int):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def picture(caption: str, top: tuple, bottom: tuple, scene: str, size=(1280, 960)) -> bytes:
    """Простая иллюстрация: градиент, предметы сцены и подпись."""
    w, h = size
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im)
    for y in range(h):
        k = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] * (1 - k) + bottom[i] * k) for i in range(3)))
    rnd = random.Random(caption)
    if scene == "boards":          # стопки панелей
        for s in range(3):
            x0 = 120 + s * 360
            for i in range(9):
                y0 = 760 - i * 52
                shade = 200 - i * 6 + rnd.randint(-8, 8)
                d.rounded_rectangle([x0, y0, x0 + 300, y0 + 44], 6, fill=(shade, int(shade * 0.78), int(shade * 0.55)),
                                    outline=(90, 60, 40), width=2)
    elif scene == "swatches":      # образцы цвета
        colors = [(229, 57, 53), (251, 140, 0), (253, 216, 53), (67, 160, 71), (30, 136, 229), (142, 36, 170)]
        for i, c in enumerate(colors):
            x0, y0 = 110 + (i % 3) * 370, 180 + (i // 3) * 330
            d.rounded_rectangle([x0, y0, x0 + 320, y0 + 280], 28, fill=c, outline=(255, 255, 255), width=6)
    elif scene == "shelves":       # стеллажи склада
        for r in range(4):
            y0 = 160 + r * 190
            d.rectangle([80, y0 + 150, w - 80, y0 + 165], fill=(70, 80, 95))
            for b in range(rnd.randint(4, 7)):
                bw = rnd.randint(110, 170)
                x0 = 100 + b * 175
                if x0 + bw > w - 100:
                    break
                d.rectangle([x0, y0 + 150 - rnd.randint(70, 130), x0 + bw, y0 + 150], fill=(196, 160, 110),
                            outline=(120, 90, 60), width=3)
    elif scene == "sheets":        # листы пластика и вырезанные детали
        for i in range(5):
            x0, y0 = 160 + i * 70, 220 + i * 60
            d.rounded_rectangle([x0, y0, x0 + 700, y0 + 420], 18, fill=tuple(min(255, c + 12) for c in bottom),
                                outline=(255, 255, 255), width=4)
        for i in range(3):
            cx = 360 + i * 270
            d.ellipse([cx - 90, 560, cx + 90, 740], outline=(90, 100, 110), width=5)
    elif scene == "files":         # окно с папкой файлов резки и печати
        d.rounded_rectangle([90, 170, w - 90, h - 90], 20, fill=(255, 255, 255), outline=(210, 216, 224), width=3)
        f = _font(38)
        for i, name in enumerate(["📁 резка", "📁 печать", "Меню А4 — резка.dxf", "Меню А5 — резка.dxf", "Макет печати.pdf"]):
            y = 230 + i * 110
            d.rounded_rectangle([140, y, 200, y + 60], 10, fill=(51, 144, 236) if i < 2 else (120, 130, 140))
            d.text((230, y + 8), name.replace("📁 ", ""), font=f, fill=(40, 50, 60))
            d.line([(140, y + 85), (w - 140, y + 85)], fill=(232, 236, 240), width=2)
    elif scene == "box":           # упакованная продукция
        d.polygon([(640, 220), (980, 360), (640, 500), (300, 360)], fill=(214, 178, 128))
        d.polygon([(300, 360), (640, 500), (640, 820), (300, 680)], fill=(184, 146, 98))
        d.polygon([(640, 500), (980, 360), (980, 680), (640, 820)], fill=(160, 124, 80))
        d.line([(470, 290), (810, 430)], fill=(240, 220, 190), width=18)
    if caption:
        f = _font(54)
        box = d.textbbox((0, 0), caption, font=f)
        tw = box[2] - box[0]
        d.rounded_rectangle([(w - tw) / 2 - 30, 40, (w + tw) / 2 + 30, 130], 24, fill=(255, 255, 255))
        d.text(((w - tw) / 2, 52), caption, font=f, fill=(30, 40, 50))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=86)
    return buf.getvalue()


def pdf(title: str, lines: list[str]) -> bytes:
    im = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(im)
    d.text((100, 110), title, font=_font(52), fill=(20, 30, 40))
    d.line([(100, 200), (1140, 200)], fill=(51, 144, 236), width=6)
    f = _font(32)
    for i, line in enumerate(lines):
        d.text((100, 260 + i * 62), line, font=f, fill=(50, 60, 70))
    buf = io.BytesIO()
    im.save(buf, "PDF", resolution=150)
    return buf.getvalue()


def _zip(files: dict[str, str]) -> bytes:
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def _x(s) -> str:
    from xml.sax.saxutils import escape
    return escape(str(s))


def docx(title: str, paragraphs: list[str]) -> bytes:
    """Простой документ Word: заголовок и абзацы (строка с «# » — подзаголовок)."""
    def para(text: str, style: str | None = None) -> str:
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        rpr = "<w:rPr><w:b/><w:sz w:val=\"32\"/></w:rPr>" if style else ""
        return f"<w:p>{ppr}<w:r>{rpr}<w:t xml:space=\"preserve\">{_x(text)}</w:t></w:r></w:p>"
    body = para(title, "Heading1") + "".join(para(t[2:], "Heading2") if t.startswith("# ") else para(t) for t in paragraphs)
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    return _zip({
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/document.xml": f'<?xml version="1.0" encoding="UTF-8"?><w:document {ns}><w:body>{body}</w:body></w:document>',
    })


def xlsx(sheets: dict[str, list[list]]) -> bytes:
    """Простая книга Excel: листы с ячейками (числа — числами, остальное — текстом)."""
    def col(i: int) -> str:
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s

    def cell(ref: str, v) -> str:
        if isinstance(v, (int, float)):
            return f'<c r="{ref}"><v>{v}</v></c>'
        return f'<c r="{ref}" t="inlineStr"><is><t>{_x(v)}</t></is></c>'
    files = {}
    names = list(sheets)
    for n, rows in enumerate(sheets.values(), 1):
        data = "".join(f'<row r="{r}">' + "".join(cell(f"{col(c)}{r}", v) for c, v in enumerate(row)) + "</row>"
                       for r, row in enumerate(rows, 1))
        files[f"xl/worksheets/sheet{n}.xml"] = ('<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                                               f"<sheetData>{data}</sheetData></worksheet>")
    over = "".join(f'<Override PartName="/xl/worksheets/sheet{n}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                   for n in range(1, len(names) + 1))
    files["[Content_Types].xml"] = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                                    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                                    '<Default Extension="xml" ContentType="application/xml"/>'
                                    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                                    f"{over}</Types>")
    files["_rels/.rels"] = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    files["xl/workbook.xml"] = ('<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                                + "".join(f'<sheet name="{_x(nm)}" sheetId="{n}" r:id="rId{n}"/>' for n, nm in enumerate(names, 1))
                                + "</sheets></workbook>")
    files["xl/_rels/workbook.xml.rels"] = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                           + "".join(f'<Relationship Id="rId{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{n}.xml"/>'
                                                     for n in range(1, len(names) + 1)) + "</Relationships>")
    return _zip(files)


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _ffmpeg(args: list[str], suffix: str) -> bytes | None:
    if not shutil.which("ffmpeg"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / f"out{suffix}"
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, str(out)], check=True, timeout=60)
            return out.read_bytes()
        except (subprocess.SubprocessError, OSError) as e:
            log.info("demo: ffmpeg failed: %s", e)
            return None


def voice(seconds: float) -> bytes | None:
    # «голос»: тон с переливами — показывает плеер голосовых
    return _ffmpeg(["-f", "lavfi", "-i", f"sine=frequency=190:duration={seconds}",
                    "-af", "vibrato=f=5:d=0.6,tremolo=f=3:d=0.7,volume=0.4", "-c:a", "libopus", "-b:a", "32k"], ".webm")


def video(seconds: float) -> bytes | None:
    for src in (f"gradients=size=960x540:duration={seconds}:speed=0.03", f"testsrc2=size=960x540:duration={seconds}"):
        data = _ffmpeg(["-f", "lavfi", "-i", src, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart"], ".mp4")
        if data:
            return data
    return None


def real(name: str) -> bytes | None:
    """Фото для демо из локальной папки (DEMO_PHOTOS, по умолчанию рядом со снимком демо): name.jpg.
    Нет папки или файла — демо рисует картинку само. Метаданные фото (место съёмки и т. п.) убираются."""
    import os
    folder = Path(os.environ.get("DEMO_PHOTOS") or "/snapshot/photos")
    path = folder / f"{name}.jpg"
    if not path.is_file():
        return None
    with Image.open(path) as im:
        im = im.convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)   # без EXIF
        return buf.getvalue()


# --- сценарий ------------------------------------------------------------------------------------

class Writer:
    """Пишет сообщения от лица сотрудников, двигая «часы» вперёд — у переписки реальное время."""

    def __init__(self, session: AsyncSession, start: datetime):
        self.s, self.t = session, start
        self.rnd = random.Random(7)

    def later(self, minutes: tuple[int, int] = (3, 25)) -> datetime:
        self.t += timedelta(minutes=self.rnd.randint(*minutes))
        return self.t

    def next_day(self, hour: int = 9) -> None:
        self.t = (self.t + timedelta(days=1)).replace(hour=hour, minute=self.rnd.randint(0, 20))

    async def say(self, user: User, chat: Chat, topic: Topic | None, text: str = "", **kw) -> Message:
        msg = await C.send_message(self.s, user, chat, topic, text=text, check=False, run_hooks=False, **kw)
        msg.created_at = self.later()
        chat.last_message_at = msg.created_at
        await self.s.commit()
        return msg

    async def files(self, user: User, chat: Chat, topic: Topic | None, items: list[tuple[str, str, bytes | None]],
                    text: str = "", voice_secs: float | None = None, **kw) -> Message | None:
        level = await C.storage_level(self.s, chat)
        atts = []
        for i, (name, mime, data) in enumerate(items):
            if not data:
                continue
            up = UploadFile(file=io.BytesIO(data), filename=name, headers=Headers({"content-type": mime}))
            atts.append(await media.accept(up, level, user.id, voice=voice_secs is not None, duration=voice_secs, position=i))
        if not atts:
            return await self.say(user, chat, topic, text, **kw) if text else None
        msg = await self.say(user, chat, topic, text, kind="media", attachments=atts, **kw)
        from . import assistant as A
        flevel = A.file_level(chat, topic)
        if flevel is not None:
            for a in atts:
                await A.enqueue(self.s, flevel, "file", {"attachment_id": a.id})
        return msg

    async def event(self, chat: Chat, by: User, title: str, day: int, hour: int | None, minute: int = 0,
                    hours: float = 1, tags=(), place: str = "", notes: str = "") -> None:
        from . import calendar as K
        base = datetime.now().astimezone().replace(hour=hour or 0, minute=minute, second=0, microsecond=0) + timedelta(days=day)
        await K.create(self.s, by, chat, title=title, starts_at=base, all_day=hour is None, tags=list(tags),
                       ends_at=None if hour is None else base + timedelta(hours=hours), place=place, notes=notes)

    async def react(self, msg: Message, pairs: list[tuple[User, str]]) -> None:
        for u, e in pairs:
            self.s.add(Reaction(message_id=msg.id, user_id=u.id, emoji=e))
        await self.s.commit()

    async def poll(self, user: User, chat: Chat, topic: Topic, question: str, options: list[str],
                   votes: list[tuple[User, list[int]]], anonymous=False, multiple=False) -> Message:
        msg = await self.say(user, chat, topic, question, kind="poll",
                             extra={"options": options, "anonymous": anonymous, "multiple": multiple, "closed": False})
        for u, opts in votes:
            for o in opts:
                self.s.add(PollVote(message_id=msg.id, user_id=u.id, option=o))
        await self.s.commit()
        return msg

    async def pin(self, msg: Message, by: User) -> None:
        self.s.add(Pin(message_id=msg.id, chat_id=msg.chat_id, topic_id=msg.topic_id or 0, pinned_by=by.id))
        await self.s.commit()


async def _topic(session: AsyncSession, chat: Chat, title: str) -> Topic:
    t = await session.scalar(select(Topic).where(Topic.chat_id == chat.id, Topic.title == title))
    if t is None:
        t = await C.create_topic(session, chat, title)
    return t


async def _read_all(session: AsyncSession, users: list[User]) -> None:
    """Всё написанное до этого момента прочитано — непрочитанным останется только свежее."""
    rows = (await session.execute(select(Message.chat_id, func.coalesce(Message.topic_id, 0), func.max(Message.id))
                                  .group_by(Message.chat_id, func.coalesce(Message.topic_id, 0)))).all()
    for u in users:
        member = set((await session.scalars(select(ChatMember.chat_id).where(ChatMember.user_id == u.id))).all())
        for chat_id, topic_id, last in rows:
            if chat_id in member:
                rs = await C.read_state(session, u.id, chat_id, topic_id)
                rs.last_read_id = max(rs.last_read_id or 0, last)
    await session.commit()


async def seed_demo(session: AsyncSession) -> bool:
    """Наполнить пустой портал. Если сотрудники уже есть — ничего не делает."""
    exists = await session.scalar(select(func.count()).select_from(User).where(User.assistant_level.is_(None)))
    if exists:
        return False
    log.info("demo: seeding")
    users: dict[str, User] = {}
    for i, (first, last, dept, tags, level, role, _) in enumerate(PEOPLE, 1):
        u = User(first_name=first, last_name=last, department=(tags or [dept])[0], tags=[], level=level, role=role,
                 phone=f"+7 900 100-0{i}-0{i}" if i < 7 else f"+7 900 1{i:02d}-{i:02d}-{i:02d}")   # вымышленные
        session.add(u)
        await session.flush()
        await C.sync_user_groups(session, u)
        users[first] = u
    await session.commit()
    anna, igor, maria, dima, elena, sergey = (users[n] for n in ("Анна", "Игорь", "Мария", "Дмитрий", "Елена", "Сергей"))

    groups = (await session.scalars(select(Chat).where(Chat.kind == "group").order_by(Chat.position))).all()
    main = next(g for g in groups if g.level == 1)
    second = next((g for g in groups if g.level == 2), None)
    t = {title: await _topic(session, main, title) for title in
         ("Общий", "Оповещения", "Документы", "Продажи", "Производство", "Склад", "Офис", "Кот ИИ")}
    ideas = await C.create_topic(session, main, "Идеи и предложения", icon="💡")
    bot1, bot2 = await C.assistant_user(session, 1), await C.assistant_user(session, 2)

    start = (datetime.now().astimezone() - timedelta(days=4)).replace(hour=8, minute=40, second=0, microsecond=0)
    w = Writer(session, start)
    jpg = "image/jpeg"

    # день 1: заказы в работу, привезли ДСП ------------------------------------------------------------
    ann = await w.say(anna, main, t["Оповещения"],
                      "Коллеги, в пятницу в 16:00 общее собрание в переговорной.\n"
                      "Повестка: план на январь и новогодний праздник 🎄\nПрисутствие всех отделов обязательно.")
    await w.react(ann, [(igor, "👍"), (maria, "👍"), (dima, "👍"), (elena, "🙏"), (sergey, "🎉")])
    await w.pin(ann, anna)
    hello = await w.say(maria, main, t["Общий"], "Всем доброе утро! ☕️")
    await w.react(hello, [(dima, "👍"), (sergey, "❤️"), (anna, "👍")])
    first = await w.say(maria, main, t["Производство"],
                        "31249.1 — готовьте файл к резке.\n"
                        "31247 — стойка «глобус» полукруглая: вырезать и собрать один предсерийный образец, потом партия.")
    delivery = await w.files(igor, main, t["Склад"], [
        ("ДСП 1.jpg", jpg, real("plates-1") or picture("ДСП 2750×1830", (236, 232, 224), (200, 186, 160), "boards")),
        ("ДСП 2.jpg", jpg, real("plates-2") or picture("46 листов", (238, 232, 222), (196, 180, 150), "boards")),
        ("ДСП 3.jpg", jpg, real("plates-3") or picture("Выгрузка", (230, 236, 242), (190, 198, 206), "shelves"))],
        "Привезли ДСП: 46 листов 2750×1830")
    outside = await w.say(sergey, main, t["Склад"], "А почему на улице? Надо было сразу погрузчиком занести",
                          reply_to_id=delivery.id)
    await w.say(dima, main, t["Склад"], "Погрузчик был занят, ждали минут 30", reply_to_id=outside.id)
    cut = await w.say(sergey, main, t["Производство"],
                      "ДСП и мешковина — режем по старому файлу.\nГлавное — отверстия без смещения и точный размер.",
                      reply_to_id=first.id)
    await w.react(cut, [(igor, "👌")])
    rest = await w.say(dima, main, t["Склад"], "Остатки на сегодня — в файле. ПЭТ 1,5 мм заканчивается.")
    await w.files(dima, main, t["Склад"], [("Остатки.csv", "text/csv",
                  "Материал;Остаток;Ед.\nДСП 16 мм;46;лист\nПЭТ 2 мм;2;лист\nПЭТ 1,5 мм;6;лист\n"
                  "ПС жёлтый тёплый;4;лист\nЦенникодержатель DBR 39×100;23;коробки по 150 шт\n".encode())],
                  reply_to_id=rest.id)
    await w.files(maria, main, t["Продажи"], [("Коммерческое предложение.pdf", "application/pdf",
                  pdf("Коммерческое предложение", ["Дисплей напольный на 6 SKU — 40 шт.", "Печать — УФ, 4+0",
                                                   "Срок изготовления — 10 рабочих дней", "Доставка — включена"]))],
                  "Отправила клиенту КП по дисплеям 👇")
    await w.files(maria, main, t["Продажи"], [("voice.webm", "audio/webm", voice(7))], voice_secs=7.0)
    trolley = await w.say(dima, main, t["Общий"], "Кто брал тележку со склада? Верните, пожалуйста 🙏")
    ok = await w.say(sergey, main, t["Общий"], "Я, через 10 минут привезу", reply_to_id=trolley.id)
    thanks = await w.say(dima, main, t["Общий"], "Спасибо!", reply_to_id=ok.id)
    thanks.text, thanks.edited_at = "Спасибо! Поставь у ворот №2", w.later((1, 2))
    oops = await w.say(sergey, main, t["Общий"], "не туда написал")
    oops.deleted_at = w.later((1, 1))
    await session.commit()
    await w.files(elena, main, t["Офис"], [("Регламент приёмки товара.docx", DOCX, docx("Регламент приёмки товара", [
        "Документ определяет порядок приёмки материалов на склад.",
        "# 1. Проверка документов", "Кладовщик сверяет накладную с заказом: наименование, количество, цену.",
        "# 2. Осмотр", "Листы осматриваются на сколы и влагу. Брак фотографируется и отправляется в топик «Склад».",
        "# 3. Разгрузка", "Материал сразу заносится в цех погрузчиком — на улице не оставляем.",
        "# 4. Оприходование", "Принятый товар вносится в остатки в тот же день."]))],
        "Обновила регламент приёмки — посмотрите, пожалуйста 📄")

    # день 2: файлы резки и печати, учёт листов ---------------------------------------------------------
    w.next_day()
    menu = await w.files(maria, main, t["Производство"], [("Файлы резки.jpg", jpg,
                         picture("Файлы резки и печати: меню А4 и А5", (244, 246, 250), (214, 222, 234), "files"))],
                         "Выложены файлы резки и печати: меню А4 и А5. Нужно вырезать.")
    parts = await w.files(igor, main, t["Производство"], [
        ("Резка 1.jpg", jpg, picture("Меню А4", (240, 244, 248), (196, 208, 222), "sheets")),
        ("Резка 2.jpg", jpg, picture("Меню А5", (240, 244, 248), (196, 208, 222), "sheets"))], reply_to_id=menu.id)
    rule = await w.say(sergey, main, t["Производство"],
                       "Ведите учёт: каждый лист материала — куда идёт и что из него режется.\n"
                       "Записываем в тетрадь, учёт по программе резки не годится.", reply_to_id=parts.id)
    await w.react(rule, [(igor, "👍"), (anna, "👍")])
    await w.pin(rule, igor)
    await w.files(maria, main, t["Производство"], [("31259.jpg", jpg,
                  picture("31259 · ПС жёлтый тёплый", (255, 248, 220), (245, 214, 120), "sheets"))],
                  "31259 — вырежьте из ПС жёлтого тёплого, завтра утром на печать. Файл резки проверен.")
    sku = await w.say(maria, main, t["Производство"], "31259, дисплей на 6 SKU: печать выложена, прошу сделать с утра сразу")
    await w.react(sku, [(igor, "👌")])
    await w.files(igor, main, t["Производство"], [("План производства.xlsx", XLSX, xlsx({
        "Неделя": [["Заказ", "Изделие", "Пн", "Вт", "Ср", "Чт", "Пт", "Итого"],
                   ["31247", "Стойка «глобус», образец", 1, 0, 0, 0, 0, 1],
                   ["31259", "Дисплей на 6 SKU", 0, 20, 20, 0, 0, 40],
                   ["31260", "Образец по согласованному файлу", 0, 0, 1, 0, 0, 1],
                   ["31249.4", "Подвес пластиковый", 0, 0, 0, 310, 310, 620]],
        "Станки": [["Станок", "Смена", "Оператор"], ["ЧПУ №1", "Утро", "Сергей Павлов"], ["ЧПУ №2", "Профилактика", "—"]]}))],
        "План на неделю 👇")
    await w.files(igor, main, t["Производство"], [("Станок.mp4", "video/mp4", video(5))], "Новый станок в работе 💪")
    shifts = await w.poll(igor, main, t["Производство"], "Какие смены удобнее на следующей неделе?",
                          ["Утро 8:00–16:00", "День 12:00–20:00", "Без разницы"],
                          [(sergey, [0]), (igor, [0, 1])], multiple=True)
    party = await w.poll(anna, main, t["Оповещения"], "Когда удобнее провести новогодний праздник?",
                         ["26 декабря", "27 декабря", "28 декабря"],
                         [(igor, [1]), (maria, [1]), (dima, [0]), (sergey, [1])], anonymous=True)
    await w.react(party, [(maria, "🎉"), (elena, "🎉")])
    idea = await w.say(dima, main, ideas, "Предлагаю клеить на каждый лист QR-наклейку — учёт материала будет в один клик, "
                                          "без тетради 📦")
    await w.react(idea, [(anna, "👍"), (igor, "👍"), (sergey, "🔥")])
    await w.say(anna, main, ideas, "Хорошая идея! Дмитрий, посчитай, сколько нужно наклеек 👍", reply_to_id=idea.id)
    fwd = await w.say(dima, main, t["Офис"], "31259 — вырежьте из ПС жёлтого тёплого, завтра утром на печать. Файл резки проверен.",
                      forward={"from": maria.full_name, "chat": f"{main.title} › Производство"})
    await w.say(dima, main, t["Офис"], "Елена, ПС жёлтого осталось 4 листа — под этот заказ нужно докупить.", reply_to_id=fwd.id)

    # день 3: образец, печать, колеровка --------------------------------------------------------------
    w.next_day()
    await w.say(maria, main, t["Производство"], "31260 — выложена печать и согласован файл резки, прошу сделать образец")
    sample = await w.files(maria, main, t["Производство"], [("Образец.jpg", jpg,
                           picture("Заготовка для образца", (246, 242, 236), (214, 196, 170), "sheets"))],
                           "Печатайте сразу заготовку для образца, в понедельник только склеим")
    wrong = await w.say(maria, main, t["Производство"], "Напечатали неправильно — должно быть наоборот: подложка под текст.",
                        reply_to_id=sample.id)
    wrong.text, wrong.edited_at = "Напечатали неправильно — должно быть наоборот: матовая подложка под текст.", w.later((1, 3))
    await session.commit()
    stand = await w.files(maria, main, t["Производство"], [("Подставка.jpg", jpg,
                          picture("Подставка — колеровать", (240, 236, 230), (196, 170, 140), "box"))],
                          "Вон та подставка должна быть колерована")
    await w.say(igor, main, t["Производство"], "В какой цвет? Договаривались сделать как на прошлом образце — в офисе обсуждали.",
                reply_to_id=stand.id)
    bill = await w.files(maria, main, t["Документы"], [("Счёт поставщика.pdf", "application/pdf",
                  pdf("Счёт № 418", ["ПС жёлтый тёплый — 10 листов", "ПЭТ 1,5 мм — 12 листов", "Сумма — 86 400 ₽",
                                     "Оплатить до 18 числа"]))],
                  "Счёт от поставщика пластика — видят только я и ответственные за документы")
    await w.say(elena, main, t["Документы"], "Получила, оплачу сегодня ✅", reply_to_id=bill.id)

    # день 4: совещание, ПЭТ, подвесы ---------------------------------------------------------------
    w.next_day()
    await w.say(igor, main, t["Общий"], "Всем доброго дня. Совещание в 11:00")
    pet = await w.say(maria, main, t["Производство"], "Сколько на производстве ПЭТ 2 или 1,5 мм? Мне всё равно — это на меню.")
    if bot1 is not None:   # подсказка Кота под вопросом — до того, как ответил коллега
        pet.extra = {"hint": {"text": "В «Остатки.csv» от понедельника: 2 листа ПЭТ 2 мм и 6 листов ПЭТ 1,5 мм.",
                              "by": bot1.full_name, "level": 1}}
    await w.say(igor, main, t["Производство"], "2 листа ПЭТ-2, 6 листов ПЭТ-1,5", reply_to_id=pet.id)
    work = await w.say(maria, main, t["Производство"], "Завтра пускаем на печать и резку подвесы из пластика — как раз работа")
    await w.react(work, [(igor, "👍"), (sergey, "👍")])
    await w.say(maria, main, t["Общий"], "@Игорь Лебедев, клиент просит фото готовых дисплеев — пришлёшь?")
    await w.say(igor, main, t["Общий"], "😂")
    await w.say(igor, main, t["Общий"], "Шучу, уже отправил в «Производство» 🙂")
    await w.say(elena, main, t["Офис"], "Напоминаю: до 25 числа сдать отчёты по командировкам 🧾")
    await w.say(sergey, main, t["Кот ИИ"], "Кот, сколько ПЭТ осталось и хватит ли на меню?")
    await w.say(bot1, main, t["Кот ИИ"], "По переписке в «Производстве»: 2 листа ПЭТ-2 и 6 листов ПЭТ-1,5. "
                                          "Мария написала, что толщина для меню не важна — хватит. 🛠️")

    # группа второго уровня ------------------------------------------------------------------------
    if second is not None:
        g2 = await _topic(session, second, "Общий")
        a2 = await session.scalar(select(Topic).where(Topic.chat_id == second.id, Topic.assistant.is_(True)))
        await w.say(anna, second, g2, "Елена, подготовь, пожалуйста, сводку по расходам за квартал к пятнице.")
        await w.files(elena, second, g2, [("Сводка за квартал.pdf", "application/pdf",
                      pdf("Сводка расходов за квартал", ["Материалы — 1 240 000 ₽", "Зарплата — 2 100 000 ₽",
                                                         "Аренда — 450 000 ₽", "Прочее — 180 000 ₽"]))],
                      "Готово. Расходы на материалы выросли на 8% — из-за пластика.")
        if a2 is not None and bot2 is not None:
            await w.say(anna, second, a2, "Кот, сравни расходы на материалы с прошлым кварталом.")
            await w.say(bot2, second, a2, "По сводке Елены: материалы — 1 240 000 ₽, в прошлом квартале — 1 148 000 ₽. "
                                          "Рост на 8%, основная причина — подорожание ПС и ПЭТ. "
                                          "Эти данные видны только помощнику второго уровня 🔒")

    # личные чаты --------------------------------------------------------------------------------------
    dm1 = await C.dm_chat(session, anna, igor)
    await w.say(anna, dm1, None, "Игорь, зайди, пожалуйста, после обеда — обсудим график на январь.")
    await w.say(igor, dm1, None, "Хорошо, буду в 14:00 👍")
    dm2 = await C.dm_chat(session, maria, dima)
    await w.files(dima, dm2, None, [("Упаковка.jpg", jpg, real("boxes-2") or
                  picture("Так упаковываем?", (240, 236, 230), (200, 188, 170), "box"))], "Мария, так упаковываем?")
    await w.say(maria, dm2, None, "Да, отлично! Только добавь уголки 🙏")

    # чаты с ИИ помощником -------------------------------------------------------------------------
    for u, ask, answer in [
        (anna, "Подготовь пост в «Оповещения»: в пятницу короткий день, до 16:00.",
         "📝 Черновик поста → Оповещения\n\nКоллеги, в эту пятницу у нас короткий день — работаем до 16:00. "
         "Хороших выходных! 🎄\n\nВ рабочем портале здесь кнопки «Отправить», «Изменить» и «Отмена»."),
        (maria, "Какие заказы сейчас в работе?",
         "По переписке: 31247 — образец стойки «глобус», 31259 — дисплеи на 6 SKU (печать с утра), "
         "31260 — образец по согласованному файлу, 31249.4 — подвесы 620 шт."),
        (dima, "Сколько ПЭТ 1,5 мм осталось?", "В последнем файле «Остатки.csv»: 6 листов ПЭТ 1,5 мм и 2 листа ПЭТ 2 мм."),
        (sergey, "Когда собрание?", "В пятницу в 16:00 в переговорной — сообщение закреплено в «Оповещениях» 📌"),
        (igor, "Напомни, кто голосовал в опросе про смены", "Сергей — утро, Игорь — утро и день. Остальные пока не голосовали."),
        (elena, "Какие счета пришли за неделю?", "В «Документах»: счёт № 418 от поставщика пластика на 86 400 ₽, оплатить до 18 числа."),
    ]:
        chat = await session.scalar(select(Chat).where(Chat.key == f"assistant:{u.id}"))
        bot = await session.get(User, next(m for m in (await C.chat_member_ids(session, chat.id)) if m != u.id))
        await w.say(u, chat, None, ask)
        await w.say(bot, chat, None, answer)

    # календарь: события для всех и для отделов --------------------------------------------------
    await w.event(main, anna, "Общее собрание", 2, 16, place="Переговорная", notes="План на январь, новогодний праздник")
    await w.event(main, anna, "Новогодний праздник 🎄", 9, 18, hours=4, place="Кафе «Сосны»")
    await w.event(main, igor, "Профилактика станка ЧПУ №2", 0, 8, hours=4, tags=["Производство"])
    await w.event(main, igor, "Печать и резка подвесов 31249.4", 1, 9, hours=6, tags=["Производство"])
    await w.event(main, igor, "Склейка образца 31260", 3, 10, hours=2, tags=["Производство"])
    await w.event(main, dima, "Инвентаризация склада", 4, None, tags=["Склад"], notes="Остатки до 12:00, учёт по листам")
    await w.event(main, maria, "Сдача дисплеев 31259 клиенту", 3, 15, tags=["Продажи"], place="Цех")
    await w.event(main, anna, "Сдать отчёты по командировкам", 6, None, notes="Все сотрудники, кто был в поездках")
    if second is not None:
        await w.event(second, anna, "Совещание руководства", 1, 10, place="Кабинет директора")
        await w.event(second, elena, "Срок оплаты счёта № 418", 2, None, tags=["Документы"])
        await w.event(second, anna, "Сводка расходов за год", 12, None, tags=["Руководитель", "Документы"])

    main_pinned = t["Оповещения"]
    main_pinned.pinned_at = now()
    await session.commit()
    await _read_all(session, list(users.values()))

    # свежее (сегодня) — непрочитанное ---------------------------------------------------------------------
    w.t = datetime.now().astimezone() - timedelta(hours=3)
    await w.say(maria, main, t["Производство"],
                "31249.4 Подвес пластиковый, 620 шт. В течение часа выложу ТЗ. Прошу вырезать 1 шт, напечатать "
                "и из остатков ПЭТ 2 или 1,5 мм нарезать партию.")
    dbr = await w.say(maria, main, t["Производство"],
                      "Ценникодержатель DBR 39×100, длина 1250 мм (отрезок 100 мм, 8 отрезков на изделие).\n"
                      "Скажите, сколько DBR осталось на производстве?")
    await w.files(igor, main, t["Производство"], [("Заявка на закупку.xlsx", XLSX, xlsx({
        "Заявка": [["Наименование", "Количество", "Примечание"],
                   ["Шлифовальная машинка", "5 шт.", "плюс ремкомплект к ней"], ["Шуруповёрт + биты магнитные", "5 шт.", ""],
                   ["Воздушный пневмоавтомат", "1 шт.", ""], ["Шлифовальные диски 180 / 240 / 400 мм", "по 6 упаковок", ""],
                   ["Сверла 3 мм", "5 шт.", ""], ["Комплект свёрл по металлу и дереву", "1 компл.", ""],
                   ["Фольга", "3 рулона", ""], ["Плоскогубцы", "3 шт.", ""], ["Молотки", "4 шт.", ""],
                   ["Комплектующие для заказа 31260 (винты, гайки, уголки, саморезы, упаковка)", "", "по расчётам на партию"]]}))],
        "Для выполнения заказов нужно закупить для производства всё, что указал в таблице. "
        "Мария и Елена, прошу заказать счета на свои партии.")
    found = await w.files(igor, main, t["Производство"], [
        ("DBR 1.jpg", jpg, real("boxes-1") or picture("Ценникодержатели DBR", (238, 232, 222), (200, 180, 150), "box")),
        ("DBR 2.jpg", jpg, real("boxes-2") or picture("23 коробки по 150 шт", (238, 232, 222), (200, 180, 150), "box"))],
        "Нашёл. 23 коробки по 150 шт, некоторые вскрыты.", reply_to_id=dbr.id)
    await w.react(found, [(maria, "🙏")])
    await w.say(igor, main, t["Производство"], "Станок ЧПУ №2 на профилактике до обеда, работаем на первом 🔧")
    await w.say(dima, main, t["Склад"], "ПС жёлтый привезли, 10 листов принял ✅")
    log.info("demo: ready")
    return True


# --- ИИ помощник в демо отвечает заготовкой ---------------------------------------------------------

DEMO_ANSWER = ("Это демо-режим, поэтому отвечаю заготовкой 🙂\n\nВ рабочем портале я читаю переписку и файлы "
               "своего уровня доступа, отвечаю на вопросы, ищу документы, готовлю посты, опросы и новые топики "
               "(отправляются только после подтверждения кнопкой).")


async def _answer(chat_id: int, topic_id: int | None, reply_to: int, level: int) -> None:
    await asyncio.sleep(1.2)
    async with db.Session() as session:
        chat = await session.get(Chat, chat_id)
        topic = await session.get(Topic, topic_id) if topic_id else None
        bot = await C.assistant_user(session, level)
        if chat is not None and bot is not None:
            await C.send_message(session, bot, chat, topic, text=DEMO_ANSWER, reply_to_id=reply_to,
                                 check=False, run_hooks=False)


DEMO_HINT = "Демо: здесь Кот коротко подсказал бы ответ из переписки и документов — если он там есть."


async def _hint(message_id: int, level: int) -> None:
    await asyncio.sleep(1.5)
    async with db.Session() as session:
        msg = await session.get(Message, message_id)
        bot = await C.assistant_user(session, level)
        if msg is None or msg.deleted_at is not None or bot is None:
            return
        msg.extra = {**(msg.extra or {}), "hint": {"text": DEMO_HINT, "by": bot.full_name, "level": level}}
        await session.commit()
        chat = await session.get(Chat, msg.chat_id)
        topic = await session.get(Topic, msg.topic_id) if msg.topic_id else None
        await C.broadcast(session, chat, topic, msg, "message_updated")


_tasks: set = set()


async def on_message(session: AsyncSession, msg: Message, chat: Chat, topic: Topic | None) -> None:
    sender = await session.get(User, msg.sender_id) if msg.sender_id else None
    if sender is None or sender.assistant_level is not None or msg.kind == "service":
        return
    from . import assistant as A
    if chat.kind == "assistant":
        level = chat.level
    elif topic is not None and topic.assistant and chat.kind == "group":
        level = chat.level
    else:
        hlevel = A.hint_level(chat, topic, msg)
        if hlevel is not None and not A.connected(hlevel):
            task = asyncio.create_task(_hint(msg.id, hlevel))
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)
        return
    if A.connected(level):   # настоящий ИИ помощник подключён — он и ответит
        return
    task = asyncio.create_task(_answer(chat.id, topic.id if topic else None, msg.id, level))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


if settings.demo:
    C.message_hooks.append(on_message)
