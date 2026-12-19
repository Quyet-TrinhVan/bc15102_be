"""REAL_POSTGRESQL_INTEGRATION: against the PostgreSQL of the agriguard-test stack.

Requires `docker compose -p agriguard-test --env-file .env.test up -d postgres`.
Uses only the dedicated test database; tables are created in a throwaway schema
and dropped afterwards. Fails (not skips) when the database is unavailable.
"""

from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import AsyncIterator
from contextlib import redirect_stdout
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text

from configs.database import Database
from configs.settings import PROJECT_ROOT, Settings
from src.core.dependencies import get_db_session
from tests.support import free_port, real_settings, silent_tcp_server

pytestmark = pytest.mark.real_postgresql


@pytest.fixture
def settings() -> Settings:
    return real_settings()


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    db = Database(settings, application_name="agriguard-pytest")
    health = await db.check_health()
    if health.status != "up":
        await db.dispose()
        pytest.fail(f"Test PostgreSQL is not available ({health.reason}); start the test stack")
    yield db
    await db.dispose()


@pytest.fixture
async def scratch_table(database: Database) -> AsyncIterator[str]:
    schema = f"pytest_{uuid.uuid4().hex[:8]}"
    async with database.engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(
            text(f'CREATE TABLE "{schema}".probe (id int PRIMARY KEY, at timestamptz NOT NULL)')
        )
    yield f'"{schema}".probe'
    async with database.engine.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


async def _count(database: Database, table: str) -> int:
    async with database.engine.connect() as conn:
        value = (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        return int(value)


def _alembic_config(settings: Settings) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["settings"] = settings
    config.attributes["configure_logger"] = False
    return config


async def test_health_up(database: Database) -> None:
    health = await database.check_health()
    assert health.status == "up"
    assert health.reason is None
    assert health.latency_ms >= 0


async def test_server_version_and_application_name(database: Database) -> None:
    async with database.engine.connect() as conn:
        version = (await conn.execute(text("SHOW server_version"))).scalar_one()
        app_name = (
            await conn.execute(text("SELECT current_setting('application_name')"))
        ).scalar_one()
    assert str(version).startswith("16.")
    assert app_name == "agriguard-pytest"


async def test_explicit_transaction_commits(database: Database, scratch_table: str) -> None:
    async with database.session() as session, session.begin():
        await session.execute(
            text(f"INSERT INTO {scratch_table} VALUES (1, :at)"), {"at": datetime.now(UTC)}
        )
    assert await _count(database, scratch_table) == 1


async def test_error_inside_transaction_rolls_back(database: Database, scratch_table: str) -> None:
    with pytest.raises(RuntimeError):
        async with database.session() as session, session.begin():
            await session.execute(
                text(f"INSERT INTO {scratch_table} VALUES (2, :at)"), {"at": datetime.now(UTC)}
            )
            raise RuntimeError("service failure")
    assert await _count(database, scratch_table) == 0


async def test_session_never_commits_implicitly(database: Database, scratch_table: str) -> None:
    async with database.session() as session:
        await session.execute(
            text(f"INSERT INTO {scratch_table} VALUES (3, :at)"), {"at": datetime.now(UTC)}
        )
    assert await _count(database, scratch_table) == 0


async def test_request_dependency_does_not_commit(database: Database, scratch_table: str) -> None:
    dependency = get_db_session(database)
    session = await anext(dependency)
    await session.execute(
        text(f"INSERT INTO {scratch_table} VALUES (4, :at)"), {"at": datetime.now(UTC)}
    )
    await dependency.aclose()
    assert await _count(database, scratch_table) == 0


async def test_dependency_rolls_back_on_error(database: Database, scratch_table: str) -> None:
    dependency = get_db_session(database)
    session = await anext(dependency)
    await session.execute(
        text(f"INSERT INTO {scratch_table} VALUES (5, :at)"), {"at": datetime.now(UTC)}
    )
    with pytest.raises(ValueError):
        await dependency.athrow(ValueError("endpoint failed"))
    assert await _count(database, scratch_table) == 0


async def test_timestamps_round_trip_as_utc_aware(database: Database, scratch_table: str) -> None:
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    async with database.session() as session, session.begin():
        await session.execute(text(f"INSERT INTO {scratch_table} VALUES (6, :at)"), {"at": moment})
    async with database.engine.connect() as conn:
        stored = (await conn.execute(text(f"SELECT at FROM {scratch_table}"))).scalar_one()
        timezone = (await conn.execute(text("SHOW timezone"))).scalar_one()
    assert stored == moment
    assert stored.tzinfo is not None
    assert timezone in ("UTC", "Etc/UTC")


async def test_wrong_password_is_reported_as_authentication_failure(settings: Settings) -> None:
    db = Database(
        settings.model_copy(update={"DB_PASSWORD": SecretStr("definitely-wrong-password")})
    )
    try:
        health = await db.check_health()
    finally:
        await db.dispose()
    assert (health.status, health.reason) == ("down", "authentication_failed")


async def test_missing_database_is_reported(settings: Settings) -> None:
    db = Database(settings.model_copy(update={"DB_NAME": "agriguard_does_not_exist"}))
    try:
        health = await db.check_health()
    finally:
        await db.dispose()
    assert health.status == "down"
    assert health.reason in ("database_not_found", "authentication_failed")


async def test_unreachable_server_is_reported(settings: Settings) -> None:
    db = Database(settings.model_copy(update={"DB_HOST": "127.0.0.1", "DB_PORT": free_port()}))
    try:
        health = await db.check_health()
    finally:
        await db.dispose()
    assert (health.status, health.reason) == ("down", "unreachable")


async def test_silent_server_hits_health_timeout(settings: Settings) -> None:
    async with silent_tcp_server() as port:
        db = Database(
            settings.model_copy(
                update={"DB_HOST": "127.0.0.1", "DB_PORT": port, "DB_HEALTH_TIMEOUT_SECONDS": 0.5}
            )
        )
        started = datetime.now(UTC)
        try:
            health = await db.check_health()
        finally:
            await db.dispose()
    elapsed = (datetime.now(UTC) - started).total_seconds()
    assert (health.status, health.reason) == ("down", "timeout")
    assert elapsed < 3


def test_alembic_offline_sql(settings: Settings) -> None:
    output = io.StringIO()
    with redirect_stdout(output):
        command.upgrade(_alembic_config(settings), "head", sql=True)
    sql = output.getvalue()
    assert "CREATE TABLE alembic_version" in sql
    assert settings.DB_PASSWORD.get_secret_value() not in sql


def test_alembic_online_upgrade_downgrade_and_check(settings: Settings) -> None:
    """Sync test: Alembic's env.py runs its own event loop (asyncio.run)."""
    config = _alembic_config(settings)
    head = ScriptDirectory.from_config(config).get_current_head()
    command.downgrade(config, "base")
    assert asyncio.run(_alembic_version(settings)) is None
    command.upgrade(config, "head")
    assert asyncio.run(_alembic_version(settings)) == head
    command.check(config)  # raises if models and migrations differ


async def _alembic_version(settings: Settings) -> str | None:
    db = Database(settings)
    try:
        async with db.engine.connect() as conn:
            row = (await conn.execute(text("SELECT version_num FROM alembic_version"))).first()
    finally:
        await db.dispose()
    return None if row is None else str(row[0])
