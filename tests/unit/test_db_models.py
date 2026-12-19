"""UNIT: ORM metadata of the BE-05 business schema (no database needed)."""

from __future__ import annotations

import re
from enum import StrEnum

import pytest
from sqlalchemy import DateTime, Enum, LargeBinary, Table
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import CreateIndex, CreateTable

from src.db.models import enums as e
from src.db.models import metadata

pytestmark = pytest.mark.unit

EXPECTED_TABLES = {
    "regions",
    "farms",
    "plots",
    "stations",
    "station_configs",
    "trap_sessions",
    "maintenance_records",
    "trap_images",
    "detections",
    "detection_boxes",
    "alerts",
    "alert_events",
    "journals",
    "attachments",
    "reports",
    "alert_thresholds",
    "app_settings",
    "notifications",
    "notification_reads",
    "activities",
}

# Only parts of an aggregate are deleted with their parent; activity rows never
# block a delete. Everything else is RESTRICT (no silent loss of history).
CASCADE_FKS = {
    ("station_configs", "station_id"),
    ("detection_boxes", "detection_id"),
    ("alert_events", "alert_id"),
    ("attachments", "journal_id"),
    ("notification_reads", "notification_id"),
}
SET_NULL_FKS = {("activities", "farm_id"), ("activities", "station_id")}

# Frontend unions (bc15102_fe/src/types/entities.ts) the enums must match.
FRONTEND_UNIONS: dict[type[StrEnum], set[str]] = {
    e.FarmStatus: {"ACTIVE", "PAUSED", "ARCHIVED"},
    e.DeviceStatus: {"ONLINE", "OFFLINE", "MAINTENANCE", "ERROR"},
    e.SyncStatus: {"SYNCED", "PENDING", "FAILED", "NEVER"},
    e.CaptureFrequency: {"DAILY", "TWICE_DAILY", "EVERY_6H", "EVERY_12H"},
    e.TrapSessionStatus: {"ACTIVE", "CLOSED"},
    e.MaintenanceType: {
        "INSTALLATION",
        "CAMERA_CLEANING",
        "BATTERY",
        "FIRMWARE",
        "REPAIR",
        "INSPECTION",
    },
    e.MaintenanceResult: {"OK", "NEEDS_FOLLOW_UP"},
    e.ImageSource: {"STATION", "UPLOAD", "SAMPLE"},
    e.VerificationStatus: {"PENDING", "VERIFIED", "ADJUSTED", "REJECTED"},
    e.BoxSource: {"MODEL", "MANUAL"},
    e.RiskLevel: {"NORMAL", "WATCH", "WARNING", "CRITICAL"},
    e.AlertStatus: {"NEW", "ACKNOWLEDGED", "IN_PROGRESS", "RESOLVED"},
    e.AlertAction: {
        "CREATED",
        "ACKNOWLEDGED",
        "ASSIGNED",
        "STATUS_CHANGED",
        "NOTE",
        "ATTACHMENT",
        "JOURNAL_LINKED",
        "UPDATED",
    },
    e.JournalType: {
        "FIELD_INSPECTION",
        "PEST_INSPECTION",
        "TRAP_REPLACEMENT",
        "DEVICE_INSTALLATION",
        "DEVICE_MAINTENANCE",
        "PEST_CONTROL",
        "PESTICIDE_RECORD",
        "OTHER",
    },
    e.JournalOutcome: {"COMPLETED", "FOLLOW_UP", "NOT_COMPLETED"},
    e.ReportType: {"OVERVIEW", "PEST_MONITORING", "STATION_ACTIVITY", "ALERTS", "JOURNALS"},
    e.NotificationKind: {"ALERT", "SYNC", "DETECTION", "JOURNAL", "SYSTEM"},
    e.ActivityKind: {
        "SYNC",
        "DETECTION",
        "ALERT",
        "TRAP_REPLACEMENT",
        "JOURNAL",
        "MAINTENANCE",
        "SYSTEM",
    },
}


def _tables() -> list[Table]:
    return list(metadata.sorted_tables)


def test_all_business_tables_are_registered() -> None:
    configure_mappers()
    assert set(metadata.tables) == EXPECTED_TABLES


def test_every_table_has_a_primary_key() -> None:
    for table in _tables():
        assert table.primary_key.columns, table.name


def test_foreign_keys_have_explicit_delete_behavior() -> None:
    for table in _tables():
        for fk in table.foreign_key_constraints:
            key = (table.name, fk.column_keys[0])
            if key in CASCADE_FKS:
                expected = "CASCADE"
            elif key in SET_NULL_FKS:
                expected = "SET NULL"
            else:
                expected = "RESTRICT"
            assert fk.ondelete == expected, key


def test_no_binary_or_url_columns() -> None:
    """AC-21/AC-22: no image bytes, base64 or presigned URL is ever stored."""
    for table in _tables():
        for column in table.columns:
            assert not isinstance(column.type, LargeBinary), (table.name, column.name)
            assert not re.search(r"url|base64|data_uri|blob", column.name), column.name


def test_datetimes_are_timezone_aware() -> None:
    for table in _tables():
        for column in table.columns:
            if isinstance(column.type, DateTime):
                assert column.type.timezone, (table.name, column.name)


def test_identity_primary_keys_are_bigint() -> None:
    # Natural keys: settings rows, the 1:1 station config and the
    # (notification_id, actor_id) association (OD-09).
    natural_keys = {"alert_thresholds", "app_settings", "station_configs", "notification_reads"}
    for table in _tables():
        if table.name in natural_keys:
            continue
        (pk,) = table.primary_key.columns
        assert pk.name == "id"
        assert pk.identity is not None and pk.identity.always, table.name
        assert str(pk.type) == "BIGINT"


@pytest.mark.parametrize("enum_cls", list(FRONTEND_UNIONS), ids=lambda c: c.__name__)
def test_enums_match_frontend_unions(enum_cls: type[StrEnum]) -> None:
    assert {member.value for member in enum_cls} == FRONTEND_UNIONS[enum_cls]


def test_enum_columns_are_varchar_with_check() -> None:
    for table in _tables():
        for column in table.columns:
            if isinstance(column.type, Enum):
                assert column.type.native_enum is False, column.name
                assert column.type.create_constraint is True, column.name


def test_constraint_and_index_names_fit_postgresql_limit() -> None:
    # Never connects: only the PostgreSQL dialect is needed to render DDL.
    dialect = create_async_engine("postgresql+asyncpg://localhost/ddl").dialect
    names: list[str] = []
    for table in _tables():
        ddl = str(CreateTable(table).compile(dialect=dialect))
        names += re.findall(r"CONSTRAINT (\S+)", ddl)
        for index in table.indexes:
            names += re.findall(r"INDEX (\S+) ON", str(CreateIndex(index).compile(dialect=dialect)))
    assert names
    assert all(len(name) <= 63 for name in names), [n for n in names if len(n) > 63]
    assert len(names) == len(set(names))


def test_no_agronomic_values_are_defaulted() -> None:
    """AC-24: thresholds and schedule come from configuration, not from the schema."""
    free_text = {("alert_thresholds", "description")}
    for name in ("alert_thresholds", "app_settings"):
        for column in metadata.tables[name].columns:
            if (name, column.name) in free_text:
                continue
            assert column.server_default is None, (name, column.name)
            assert column.default is None, (name, column.name)
