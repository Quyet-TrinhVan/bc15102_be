"""PostgreSQL access: async engine, session factory and health check.

Nothing here connects at import time. ``Database`` is created by the
application lifespan (or a test) from ``Settings`` and disposed on shutdown.

Transactions are explicit: sessions handed out by ``Database.session()`` never
commit on their own. Services own the transaction boundary, for example::

    async with session.begin():
        ...  # repository calls; commit on success, rollback on error

Schema changes are made only through Alembic migrations; this module never
calls ``create_all()`` and never runs migrations.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from loguru import logger
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from configs.settings import Settings

HealthStatus = Literal["up", "down"]

# SQLSTATE classes/codes that mean "configuration is wrong", not "server is down".
_AUTH_SQLSTATES = frozenset({"28000", "28P01"})
_MISSING_DATABASE_SQLSTATE = "3D000"


@dataclass(frozen=True, slots=True)
class DatabaseHealth:
    """Result of a readiness probe. ``reason`` is a stable, non-sensitive code."""

    status: HealthStatus
    latency_ms: float
    reason: str | None = None


def _sqlstate(exc: BaseException) -> str | None:
    """Return the PostgreSQL SQLSTATE carried by an asyncpg error, if any."""
    original = exc.orig if isinstance(exc, DBAPIError) else exc
    for candidate in (original, getattr(original, "__cause__", None)):
        code = getattr(candidate, "sqlstate", None)
        if isinstance(code, str):
            return code
    return None


def classify_database_error(exc: BaseException) -> str:
    """Map a connection/query failure to a stable reason code for health output."""
    if isinstance(exc, TimeoutError):
        return "timeout"
    code = _sqlstate(exc)
    if code in _AUTH_SQLSTATES:
        return "authentication_failed"
    if code == _MISSING_DATABASE_SQLSTATE:
        return "database_not_found"
    if isinstance(exc, OSError) or isinstance(getattr(exc, "orig", None), OSError):
        return "unreachable"
    if isinstance(exc, SQLAlchemyError):
        return "database_error"
    return "unexpected_error"


def create_engine_from_settings(settings: Settings, *, application_name: str) -> AsyncEngine:
    """Create (but do not connect) the async engine. Parameters are hidden from logs."""
    return create_async_engine(
        settings.database_url(),
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        pool_recycle=settings.DB_POOL_RECYCLE,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "timeout": settings.DB_CONNECT_TIMEOUT_SECONDS,
            "server_settings": {"application_name": application_name},
        },
    )


class Database:
    """Owns the engine and session factory for one application instance."""

    def __init__(self, settings: Settings, *, application_name: str = "agriguard-api") -> None:
        self._health_timeout = settings.DB_HEALTH_TIMEOUT_SECONDS
        self._target = settings.database_target()
        self.engine = create_engine_from_settings(settings, application_name=application_name)
        self.session_factory = async_sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
            autoflush=False,
        )

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield a session; roll back on error and always close. Never commits."""
        async with self.session_factory() as session:
            try:
                yield session
            except BaseException:
                await session.rollback()
                raise

    async def check_health(self) -> DatabaseHealth:
        """Run ``SELECT 1`` with a hard timeout. Never raises for connectivity errors."""
        started = time.perf_counter()
        try:
            async with asyncio.timeout(self._health_timeout):
                async with self.engine.connect() as connection:
                    await connection.execute(text("SELECT 1"))
        except (TimeoutError, OSError, SQLAlchemyError) as exc:
            reason = classify_database_error(exc)
            logger.warning(
                "Database health check failed: reason={} error_type={} target={}",
                reason,
                type(exc).__name__,
                self._target,
            )
            return DatabaseHealth("down", _elapsed_ms(started), reason)
        return DatabaseHealth("up", _elapsed_ms(started))

    async def dispose(self) -> None:
        """Close every pooled connection."""
        await self.engine.dispose()
        logger.info("Database engine disposed")


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)
