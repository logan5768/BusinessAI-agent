"""Команды обслуживания.

  python -m app.cli init-owner   — одноразовый QR для первого владельца портала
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


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "init-owner":
        asyncio.run(init_owner())
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
