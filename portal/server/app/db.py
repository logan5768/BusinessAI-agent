import logging
from collections.abc import AsyncIterator

from sqlalchemy import event, inspect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .settings import settings

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


engine = create_async_engine(settings.database_url, pool_pre_ping=True)
Session = async_sessionmaker(engine, expire_on_commit=False)

if engine.dialect.name == "sqlite":
    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_fk(dbapi_conn, _):
        # каскадное удаление (ON DELETE CASCADE), как в PostgreSQL
        dbapi_conn.execute("PRAGMA foreign_keys=ON")


async def get_session() -> AsyncIterator[AsyncSession]:
    async with Session() as session:
        yield session


def _add_missing_columns(conn) -> None:
    """Новые столбцы (допускающие NULL) добавляются в существующие таблицы при запуске —
    обновление портала не требует пересоздания базы."""
    insp = inspect(conn)
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            if not col.nullable and col.server_default is None:
                log.warning("cannot add NOT NULL column %s.%s automatically", table.name, col.name)
                continue
            ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(dialect=conn.dialect)}'
            conn.exec_driver_sql(ddl)
            log.info("schema: added column %s.%s", table.name, col.name)


async def create_all() -> None:
    from . import models  # noqa: F401 — регистрирует таблицы
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)
