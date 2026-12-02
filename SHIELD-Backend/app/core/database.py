from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.core.config import Settings


class Base(DeclarativeBase):
    """Declarative base for S.H.I.E.L.D protected PostgreSQL tables."""


def build_async_engine(settings: Settings, *, use_null_pool: bool = False) -> AsyncEngine:
    common_kwargs: dict[str, object] = {
        "hide_parameters": True,
        "connect_args": {"connect_timeout": 5},
    }
    if use_null_pool:
        return create_async_engine(
            settings.database_url,
            poolclass=NullPool,
            **common_kwargs,
        )
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_pre_ping=True,
        **common_kwargs,
    )


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


async def get_db_session_iter(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with factory() as session:
        yield session
