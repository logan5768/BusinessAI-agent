from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, TypeDecorator
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


class TZDateTime(TypeDecorator):
    """Время всегда в UTC и с часовым поясом (SQLite его не хранит — восстанавливаем)."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if isinstance(value, datetime):
            # местное время (с поясом) переводим в UTC: SQLite пояс не хранит
            value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return value

    def process_result_value(self, value, dialect):
        if isinstance(value, datetime) and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


# --- люди и устройства --------------------------------------------------------------

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(40))
    last_name: Mapped[str] = mapped_column(String(40))
    department: Mapped[str | None] = mapped_column(String(32))   # тег сотрудника — один
    phone: Mapped[str | None] = mapped_column(String(32))        # рабочий телефон — видят второй уровень и админы
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)   # устарело: раньше теги складывались
    level: Mapped[int] = mapped_column(Integer, default=1)       # уровень доступа: 1 или 2
    role: Mapped[str] = mapped_column(String(16), default="member")  # owner | admin | member
    assistant_level: Mapped[int | None] = mapped_column(Integer)  # не None — это ИИ помощник
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
    last_seen_at: Mapped[datetime | None] = mapped_column(TZDateTime())

    devices: Mapped[list["Device"]] = relationship(back_populates="user")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def is_admin(self) -> bool:
        """Редактировать портал: владелец, администратор или тег с правом редактирования."""
        from .tags import grants_admin
        return self.role in ("owner", "admin") or grants_admin(self.department)


class Device(Base):
    """Вошедшее устройство: сессия (cookie) привязана к нему."""
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_agent: Mapped[str] = mapped_column(String(300), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
    last_seen_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    push_subscription: Mapped[dict | None] = mapped_column(JSON)

    user: Mapped[User] = relationship(back_populates="devices")


# --- вход ----------------------------------------------------------------------------

class Invite(Base):
    """QR-приглашение. kind: group — новый сотрудник; personal — новое устройство сотрудника user_id;
    owner — первый владелец (одноразовое)."""
    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16), default="group")
    level: Mapped[int] = mapped_column(Integer, default=1)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    note: Mapped[str] = mapped_column(String(120), default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
    expires_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    max_uses: Mapped[int | None] = mapped_column(Integer)
    uses: Mapped[int] = mapped_column(Integer, default=0)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)

    def usable(self) -> bool:
        if self.revoked:
            return False
        if self.expires_at and self.expires_at < now():
            return False
        return self.max_uses is None or self.uses < self.max_uses


class AuthEvent(Base):
    """Журнал входов: регистрация, новое устройство, выход."""
    __tablename__ = "auth_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    event: Mapped[str] = mapped_column(String(24))   # register | link_device | personal_qr | owner | logout
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))
    invite_id: Mapped[int | None] = mapped_column(ForeignKey("invites.id", ondelete="SET NULL"))
    full_name: Mapped[str] = mapped_column(String(90), default="")
    department: Mapped[str] = mapped_column(String(32), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    user_agent: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)


class LinkRequest(Base):
    """Запрос входа с нового устройства: код уходит на уже вошедшие устройства сотрудника."""
    __tablename__ = "link_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(32), unique=True)
    ip: Mapped[str] = mapped_column(String(64), default="")
    user_agent: Mapped[str] = mapped_column(String(300), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
    expires_at: Mapped[datetime] = mapped_column(TZDateTime())
    done: Mapped[bool] = mapped_column(Boolean, default=False)


class LinkCode(Base):
    __tablename__ = "link_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("link_requests.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(8))


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


# --- чаты и сообщения ---------------------------------------------------------------

class Chat(Base):
    """kind: group — группа с топиками; dm — личный чат двоих; assistant — чат с ИИ помощником;
    service — служебные уведомления сотруднику (коды входа и т. п.)."""
    __tablename__ = "chats"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    key: Mapped[str | None] = mapped_column(String(64), unique=True)  # группа из настроек / dm:1:2 / assistant:1:5
    title: Mapped[str] = mapped_column(String(120), default="")
    icon: Mapped[str | None] = mapped_column(String(16))               # эмодзи группы
    custom_title: Mapped[str | None] = mapped_column(String(120))   # своё имя чата с ИИ помощником
    level: Mapped[int] = mapped_column(Integer, default=1)          # группа: минимальный уровень участников
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
    last_message_at: Mapped[datetime | None] = mapped_column(TZDateTime())

    topics: Mapped[list["Topic"]] = relationship(back_populates="chat", order_by="Topic.position")


class Topic(Base):
    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(80))
    icon: Mapped[str | None] = mapped_column(String(16))               # эмодзи топика
    position: Mapped[int] = mapped_column(Integer, default=0)
    write_tags: Mapped[list[str]] = mapped_column(JSON, default=list)   # писать могут только эти теги и админы
    inbox_tags: Mapped[list[str]] = mapped_column(JSON, default=list)   # приём: видят автор и эти теги
    assistant: Mapped[bool] = mapped_column(Boolean, default=False)     # здесь отвечает ИИ помощник
    loud: Mapped[bool] = mapped_column(Boolean, default=False)          # push у всех (оповещения)
    pinned_at: Mapped[datetime | None] = mapped_column(TZDateTime())   # закреплён администратором наверху
    system: Mapped[str | None] = mapped_column(String(16))   # системный топик: alerts (оповещения) | assistant (Кот)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)

    chat: Mapped[Chat] = relationship(back_populates="topics")


class ChatMember(Base):
    __tablename__ = "chat_members"

    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    joined_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
    hidden_at: Mapped[datetime | None] = mapped_column(TZDateTime())   # личный чат скрыт у себя (до нового сообщения)


class ReadState(Base):
    """Прочитано и уведомления — по чату и топику (topic_id 0 — чат без топиков)."""
    __tablename__ = "read_states"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), primary_key=True)
    topic_id: Mapped[int] = mapped_column(Integer, primary_key=True, default=0)
    last_read_id: Mapped[int] = mapped_column(Integer, default=0)
    push: Mapped[bool | None] = mapped_column(Boolean)   # None — по умолчанию (по отделу)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int | None] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), index=True)
    sender_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(16), default="text")  # text | media | sticker | poll | service
    text: Mapped[str] = mapped_column(Text, default="")
    reply_to_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id", ondelete="SET NULL"))
    forward: Mapped[dict | None] = mapped_column(JSON)          # {"from": имя, "chat": название}
    audience_id: Mapped[int | None] = mapped_column(Integer)    # топик-приём: чей это разговор
    buttons: Mapped[list | None] = mapped_column(JSON)          # кнопки под сообщением [[{text, data|url}]]
    extra: Mapped[dict | None] = mapped_column(JSON)            # стикер, данные опроса и т. п.
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
    edited_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    deleted_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class Attachment(Base):
    """Вложение. Файл лежит в хранилище своего уровня доступа (level) — по уровню чата."""
    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    uploader_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    level: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(16))          # photo | video | voice | file
    filename: Mapped[str] = mapped_column(String(255), default="")
    mime: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    key: Mapped[str] = mapped_column(String(255))          # путь в хранилище
    thumb_key: Mapped[str | None] = mapped_column(String(255))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration: Mapped[float | None] = mapped_column()
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)


class Reaction(Base):
    __tablename__ = "reactions"

    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    emoji: Mapped[str] = mapped_column(String(16), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)


class PollVote(Base):
    __tablename__ = "poll_votes"

    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    option: Mapped[int] = mapped_column(Integer, primary_key=True)


class Pin(Base):
    __tablename__ = "pins"

    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(Integer, default=0)
    pinned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)


class AssistantTask(Base):
    """Задача для ИИ помощника своего уровня: сообщение ему (task), нажатие кнопки (button),
    новый файл в чатах его уровня для домика (file). Помощник забирает задачи сам."""
    __tablename__ = "assistant_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    level: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)   # new | taken | done
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
    taken_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class Event(Base):
    """Событие календаря группы. tags — для кого (теги и отделы); пусто — для всех участников группы."""
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(TZDateTime(), index=True)
    ends_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    all_day: Mapped[bool] = mapped_column(Boolean, default=False)
    place: Mapped[str] = mapped_column(String(200), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)


class Tag(Base):
    """Тег сотрудника. Обычный тег — отдел: сотрудник выбирает его сам; топик группы с таким же
    названием — рабочий топик отдела (цветной шарик того же цвета). Особый тег (special) выдаёт
    только владелец, он даёт второй уровень доступа."""
    __tablename__ = "tags"

    name: Mapped[str] = mapped_column(String(60), primary_key=True)
    color: Mapped[int] = mapped_column(Integer, default=0)       # номер цвета в общей палитре
    special: Mapped[bool] = mapped_column(Boolean, default=False)   # нужен второй уровень доступа
    admin: Mapped[bool | None] = mapped_column(Boolean, default=False)  # даёт право редактировать портал
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)


class Reminder(Base):
    """Напоминание сотруднику: в срок ИИ помощник пишет его в чат сотрудника с помощником."""
    __tablename__ = "reminders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    due_at: Mapped[datetime] = mapped_column(TZDateTime(), index=True)
    sent_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    seen_at: Mapped[datetime | None] = mapped_column(TZDateTime())   # сотрудник увидел карточку в портале
    author_id: Mapped[int | None] = mapped_column(Integer)     # кто поставил (None или сам — напоминание себе)
    on_online: Mapped[bool | None] = mapped_column(Boolean, default=False)   # «когда появится в портале»
    group_key: Mapped[str | None] = mapped_column(String(40))  # «Ире или Бечиной»: сработало у одного — у других снято
    source_message_id: Mapped[int | None] = mapped_column(Integer)   # из какого сообщения выросло (Кот следит)
    source_chat_id: Mapped[int | None] = mapped_column(Integer)
    source_topic_id: Mapped[int | None] = mapped_column(Integer)
    cancelled_at: Mapped[datetime | None] = mapped_column(TZDateTime())   # снято (можно вернуть)
    cancel_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=now)
