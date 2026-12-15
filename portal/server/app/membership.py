"""Что происходит с сотрудником при входе в портал и при смене уровня доступа."""

from sqlalchemy.ext.asyncio import AsyncSession

from .hub import hub
from .models import LinkRequest, User


async def sync_memberships(session: AsyncSession, user: User) -> None:
    """Привести участие в группах к уровню доступа сотрудника.
    Наполняется вместе с группами (chats.sync_user_groups)."""
    from . import chats  # группы появляются на следующем слое
    if hasattr(chats, "sync_user_groups"):
        await chats.sync_user_groups(session, user)


async def deliver_login_code(session: AsyncSession, user: User, req: LinkRequest, code: str) -> None:
    """Код входа уходит на уже вошедшие устройства сотрудника (как служебное сообщение)."""
    from . import chats
    if hasattr(chats, "post_service_message"):
        await chats.post_service_message(
            session, user,
            f"Код для входа с нового устройства: {code}\n"
            f"Устройство: {req.user_agent or 'неизвестно'}, IP {req.ip or '—'}.\n"
            "Никому не сообщайте этот код. Если входите не вы — просто проигнорируйте.",
        )
    await hub.to_user(user.id, {"type": "login_code", "code": code, "ip": req.ip, "user_agent": req.user_agent})
