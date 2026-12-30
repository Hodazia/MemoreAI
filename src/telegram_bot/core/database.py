from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from telegram_bot.core.config import get_settings

settings = get_settings()

_LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1"}


def _build_engine_kwargs() -> tuple[Any, dict[str, Any]]:
    """Build engine URL and connect_args with asyncpg-safe SSL settings.

    - asyncpg rejects ?sslmode=... in the query string (TypeError), so SSL query
      parameters are removed from the URL and translated to connect_args.
    - Local Docker Postgres typically runs without SSL; Neon/managed Postgres
      requires SSL. Auto-detect by host unless DATABASE_SSL / sslmode overrides.
    """
    url = make_url(settings.database_url)
    query = dict(url.query)

    sslmode = query.pop("sslmode", None)
    query.pop("ssl", None)

    if settings.database_ssl is True:
        use_ssl = True
    elif settings.database_ssl is False:
        use_ssl = False
    elif sslmode:
        use_ssl = str(sslmode).lower() not in {"disable", "allow"}
    else:
        use_ssl = (url.host or "").lower() not in _LOCAL_HOSTS

    clean_url = url.set(query=query)
    connect_args: dict[str, Any] = {}
    if use_ssl:
        connect_args["ssl"] = "require"

    return clean_url, connect_args


_db_url, _connect_args = _build_engine_kwargs()

engine = create_async_engine(
    _db_url,
    echo=False,
    pool_pre_ping=True,
    connect_args=_connect_args,
)


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Declarative base class for all ORM models."""


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def create_tables() -> None:
    """Create any tables that do not already exist."""
    import telegram_bot.models  # noqa: F401 - register all models on metadata

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
