"""Команды обслуживания.

  python -m app.cli init-owner     — одноразовый QR для первого владельца портала
  python -m app.cli demo-save      — сохранить демо (база и файлы) в снимок DEMO_SNAPSHOT
  python -m app.cli demo-restore   — при пустой базе развернуть демо из снимка (запускается перед сервером)
"""

import asyncio
import sys

import qrcode
from sqlalchemy import func, select

from . import db
from .models import Invite, User
from .routers.admin import create_invite, invite_url


async def init_owner() -> None:
    await db.create_all()
    async with db.Session() as session:
        owners = await session.scalar(select(func.count()).select_from(User).where(User.role == "owner"))
        if owners:
            print("Владелец уже есть. Новые QR выпускайте в админке.")
            return
        for old in (await session.scalars(select(Invite).where(Invite.kind == "owner"))).all():
            old.revoked = True
        inv = await create_invite(session, kind="owner", level=2, hours=24, max_uses=1, note="владелец")
        await session.commit()
    url = invite_url(inv)
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.print_ascii(invert=True)
    print(f"\nСсылка для владельца (действует сутки, один раз):\n{url}")


def _snapshot():
    import os
    from pathlib import Path
    return Path(os.environ.get("DEMO_SNAPSHOT") or "/snapshot/demo.tar.gz")


def demo_save() -> None:
    """Снимок демо: копия базы SQLite (через backup — без остановки сервера) и файлы вложений."""
    import sqlite3
    import tarfile
    import tempfile
    from pathlib import Path

    from .settings import settings
    db_file = settings.data_dir / "portal.db"
    if not db_file.exists():
        sys.exit("Демо-база не найдена: снимок делается только для демо на SQLite")
    out = _snapshot()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "portal.db"
        src, dst = sqlite3.connect(db_file), sqlite3.connect(copy)
        src.backup(dst)
        src.close()
        dst.close()
        part = out.with_suffix(".part")
        with tarfile.open(part, "w:gz") as tar:
            tar.add(copy, "portal.db")
            files = settings.data_dir / "files"
            if files.exists():
                tar.add(files, "files")
        part.replace(out)
    print(f"Демо сохранено: {out} ({out.stat().st_size // 1024} КБ)")


def demo_restore() -> None:
    import tarfile

    from .settings import settings
    snap = _snapshot()
    if (settings.data_dir / "portal.db").exists() or not snap.exists():
        return
    with tarfile.open(snap) as tar:
        tar.extractall(settings.data_dir, filter="data")
    print(f"Демо развёрнуто из снимка {snap}")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "init-owner":
        asyncio.run(init_owner())
    elif cmd == "demo-save":
        demo_save()
    elif cmd == "demo-restore":
        demo_restore()
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
