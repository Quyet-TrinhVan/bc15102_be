"""BE-10A.1 historical DEMO observations — pure logic (UNIT, no services)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from src.db.models import metadata
from src.db.models.enums import CaptureTimeSource, TrapSessionOrigin
from src.modules.common import LOCAL_TZ
from src.modules.detections.historical import (
    SESSION_CODE_MAX,
    DemoWindow,
    demo_code_base,
    demo_window,
    next_code,
)
from tests.support import unit_settings

pytestmark = pytest.mark.unit

HTTPS = "https://api.example.test"
NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)  # 17:00 Asia/Ho_Chi_Minh
ACTIVE_START = datetime(2026, 12, 19, 3, 12, tzinfo=UTC)  # 10:12 local, today


def local(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=LOCAL_TZ)


# ------------------------------------------------------------------ configuration
def test_historical_mode_is_off_by_default_and_refused_in_production() -> None:
    assert unit_settings().DEMO_HISTORICAL_OBSERVATIONS_ENABLED is False
    for env in ("development", "test"):
        assert unit_settings(
            APP_ENV=env, DEMO_HISTORICAL_OBSERVATIONS_ENABLED=True
        ).DEMO_HISTORICAL_OBSERVATIONS_ENABLED
    demo = unit_settings(
        APP_ENV="demo",
        PUBLIC_BASE_URL=HTTPS,
        DB_PASSWORD="a-strong-demo-db-secret",
        MINIO_SECRET_KEY="a-strong-demo-minio-secret",
        DEMO_HISTORICAL_OBSERVATIONS_ENABLED=True,
    )
    assert demo.DEMO_HISTORICAL_OBSERVATIONS_ENABLED is True
    with pytest.raises(ValidationError, match="DEMO_HISTORICAL_OBSERVATIONS_ENABLED"):
        unit_settings(
            APP_ENV="production",
            PUBLIC_BASE_URL=HTTPS,
            DB_PASSWORD="a-strong-prod-db-secret",
            MINIO_SECRET_KEY="a-strong-prod-minio-secret",
            DEMO_HISTORICAL_OBSERVATIONS_ENABLED=True,
        )


# ------------------------------------------------------------------ grouping policy
def test_day_before_the_active_session_gets_a_full_local_day() -> None:
    # The reported bug: CP-01, ACTIVE since 19/12 10:12, observation 17/12 17:09.
    moment = local(2026, 12, 17, 17, 9)
    window = demo_window(moment, previous_end=None, next_start=ACTIVE_START, now=NOW)
    assert window == DemoWindow(local(2026, 12, 17), local(2026, 12, 18))
    assert window.local_day == "17/12/2026" and window.code_day == "20261217"


def test_today_before_the_active_session_is_clipped_to_its_start() -> None:
    window = demo_window(
        local(2026, 12, 19, 8, 30), previous_end=None, next_start=ACTIVE_START, now=NOW
    )
    assert window == DemoWindow(local(2026, 12, 19), ACTIVE_START)


def test_gap_between_sessions_is_clipped_on_both_sides() -> None:
    previous_end = local(2026, 12, 10, 9, 0)
    next_start = local(2026, 12, 10, 15, 0)
    window = demo_window(
        local(2026, 12, 10, 12, 0), previous_end=previous_end, next_start=next_start, now=NOW
    )
    assert window == DemoWindow(previous_end, next_start)


@pytest.mark.parametrize("hour", [0, 7, 23])
def test_window_always_holds_the_moment_and_never_overlaps(hour: int) -> None:
    moment = local(2026, 12, 1, hour, 59)
    previous_end = local(2026, 12, 1, 0, 0) - timedelta(days=2)
    window = demo_window(moment, previous_end=previous_end, next_start=ACTIVE_START, now=NOW)
    assert window is not None
    assert window.started_at <= moment < window.ended_at
    assert window.started_at >= previous_end and window.ended_at <= ACTIVE_START


def test_open_tail_of_today_keeps_the_normal_rule() -> None:
    # No ACTIVE session and no later session: today's window would end in the future.
    last_end = local(2026, 12, 19, 9, 0)
    assert (
        demo_window(local(2026, 12, 19, 16, 0), previous_end=last_end, next_start=None, now=NOW)
        is None
    )
    # A past day after the last session is fully in the past: allowed.
    assert demo_window(
        local(2026, 12, 18, 16, 0),
        previous_end=local(2026, 12, 18, 9, 0),
        next_start=None,
        now=NOW,
    ) == DemoWindow(local(2026, 12, 18, 9, 0), local(2026, 12, 19))


def test_utc_moment_is_grouped_by_the_local_day() -> None:
    # 17:30 UTC on 16/12 is 00:30 on 17/12 in Asia/Ho_Chi_Minh (UTC+7).
    moment = datetime(2026, 12, 16, 17, 30, tzinfo=UTC)
    window = demo_window(moment, previous_end=None, next_start=ACTIVE_START, now=NOW)
    assert window is not None and window.code_day == "20261217"
    assert window.started_at == datetime(2026, 12, 16, 17, 0, tzinfo=UTC)


def test_codes_are_marked_demo_and_unique() -> None:
    window = DemoWindow(local(2026, 12, 17), local(2026, 12, 18))
    base = demo_code_base("CP-01", 1, window)
    assert base == "TS-CP-01-20261217-DEMO"
    assert next_code(base, set()) == base
    assert next_code(base, {base, f"{base}-2"}) == f"{base}-3"
    long_code = demo_code_base("X" * 30, 42, window)
    assert long_code == "TS-42-20261217-DEMO" and len(long_code) + 4 <= SESSION_CODE_MAX


# ------------------------------------------------------------------ schema metadata
def test_orm_declares_demo_provenance_and_identity() -> None:
    assert CaptureTimeSource.DEMO_OBSERVATION.value == "DEMO_OBSERVATION"
    assert metadata.tables["trap_sessions"].c.origin.server_default is not None
    assert TrapSessionOrigin.FIELD.value == "FIELD"
    indexes = {str(index.name): index for index in metadata.tables["trap_images"].indexes}
    normal = indexes["uq_trap_images_trap_session_id_sha256"]
    demo = indexes["uq_trap_images_demo_observation"]
    assert normal.unique and [c.name for c in normal.columns] == ["trap_session_id", "sha256"]
    assert demo.unique and [c.name for c in demo.columns] == ["station_id", "captured_at", "sha256"]
    assert "DEMO_OBSERVATION" in str(normal.dialect_options["postgresql"]["where"])
