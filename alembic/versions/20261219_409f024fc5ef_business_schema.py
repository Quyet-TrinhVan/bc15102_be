"""business schema: master data, trap images, detections, alerts, journals,
reports, settings, notifications and activities (BE-05).

Design: docs/architecture/DATABASE_DESIGN.md; columns:
docs/architecture/DATA_DICTIONARY.md. Reviewed by hand after autogenerate:
creation order follows foreign keys; enumerations are VARCHAR + named CHECK
constraints (no PostgreSQL ENUM types to create or drop); no data is inserted.
Downgrade drops only the tables of this revision, in reverse dependency order,
and destroys their data: run it on test databases only.

Revision ID: 409f024fc5ef
Revises: b78b5f088d47
Create Date: 2026-12-19 09:02:06.563527
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "409f024fc5ef"
down_revision: str | None = "b78b5f088d47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "alert_thresholds",
        sa.Column(
            "level",
            sa.Enum(
                "NORMAL",
                "WATCH",
                "WARNING",
                "CRITICAL",
                name="level",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("min_count", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "level <> 'NORMAL' OR min_count = 0",
            name=op.f("ck_alert_thresholds_normal_starts_at_zero"),
        ),
        sa.CheckConstraint(
            "min_count >= 0", name=op.f("ck_alert_thresholds_min_count_non_negative")
        ),
        sa.PrimaryKeyConstraint("level", name=op.f("pk_alert_thresholds")),
    )
    op.create_table(
        "app_settings",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("notify_in_app", sa.Boolean(), nullable=False),
        sa.Column("notify_email_simulated", sa.Boolean(), nullable=False),
        sa.Column("notify_sms_simulated", sa.Boolean(), nullable=False),
        sa.Column(
            "min_alert_level",
            sa.Enum(
                "NORMAL",
                "WATCH",
                "WARNING",
                "CRITICAL",
                name="min_alert_level",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("daily_digest", sa.Boolean(), nullable=False),
        sa.Column("digest_time", sa.Time(), nullable=False),
        sa.Column("default_capture_times", postgresql.ARRAY(sa.Time()), nullable=False),
        sa.Column(
            "default_capture_frequency",
            sa.Enum(
                "DAILY",
                "TWICE_DAILY",
                "EVERY_6H",
                "EVERY_12H",
                name="default_capture_frequency",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("trap_replacement_days", sa.SmallInteger(), nullable=False),
        sa.Column("sync_reminder_hours", sa.SmallInteger(), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "cardinality(default_capture_times) >= 1",
            name=op.f("ck_app_settings_capture_times_present"),
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_app_settings_single_row")),
        sa.CheckConstraint(
            "sync_reminder_hours > 0", name=op.f("ck_app_settings_sync_reminder_hours_positive")
        ),
        sa.CheckConstraint(
            "trap_replacement_days > 0", name=op.f("ck_app_settings_trap_replacement_days_positive")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_settings")),
    )
    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "ALERT",
                "SYNC",
                "DETECTION",
                "JOURNAL",
                "SYSTEM",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "level",
            sa.Enum(
                "NORMAL",
                "WATCH",
                "WARNING",
                "CRITICAL",
                name="level",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("link", sa.String(length=300), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index("ix_notifications_created_at", "notifications", ["created_at"], unique=False)
    op.create_table(
        "regions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("province", sa.String(length=100), nullable=False),
        sa.Column("center_lat", sa.Double(), nullable=False),
        sa.Column("center_lng", sa.Double(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("code ~ '^[A-Z0-9][A-Z0-9._-]*$'", name=op.f("ck_regions_code_format")),
        sa.CheckConstraint(
            "center_lat BETWEEN -90 AND 90", name=op.f("ck_regions_center_lat_range")
        ),
        sa.CheckConstraint(
            "center_lng BETWEEN -180 AND 180", name=op.f("ck_regions_center_lng_range")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_regions")),
        sa.UniqueConstraint("code", name=op.f("uq_regions_code")),
    )
    op.create_table(
        "farms",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("region_id", sa.BigInteger(), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("address", sa.String(length=500), server_default="", nullable=False),
        sa.Column("province", sa.String(length=100), server_default="", nullable=False),
        sa.Column("area_ha", sa.Double(), nullable=False),
        sa.Column("crop", sa.String(length=100), server_default="", nullable=False),
        sa.Column(
            "varieties",
            postgresql.ARRAY(sa.String(length=100)),
            server_default=sa.text("'{}'::varchar[]"),
            nullable=False,
        ),
        sa.Column("owner_name", sa.String(length=200), server_default="", nullable=False),
        sa.Column("owner_phone", sa.String(length=32), server_default="", nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "ACTIVE",
                "PAUSED",
                "ARCHIVED",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("latitude", sa.Double(), nullable=False),
        sa.Column("longitude", sa.Double(), nullable=False),
        sa.Column(
            "image_ref",
            sa.String(length=64),
            server_default="illustration:orchard-1",
            nullable=False,
        ),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("code ~ '^[A-Z0-9][A-Z0-9._-]*$'", name=op.f("ck_farms_code_format")),
        sa.CheckConstraint(
            "image_ref ~ '^illustration:[a-z0-9-]+$'", name=op.f("ck_farms_image_ref_format")
        ),
        sa.CheckConstraint("area_ha >= 0", name=op.f("ck_farms_area_non_negative")),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90", name=op.f("ck_farms_latitude_range")),
        sa.CheckConstraint("longitude BETWEEN -180 AND 180", name=op.f("ck_farms_longitude_range")),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["regions.id"],
            name=op.f("fk_farms_region_id_regions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_farms")),
        sa.UniqueConstraint("code", name=op.f("uq_farms_code")),
    )
    op.create_index(op.f("ix_farms_region_id"), "farms", ["region_id"], unique=False)
    op.create_table(
        "plots",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("farm_id", sa.BigInteger(), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("area_ha", sa.Double(), nullable=False),
        sa.Column("variety", sa.String(length=100), server_default="", nullable=False),
        sa.Column("planting_year", sa.SmallInteger(), nullable=False),
        sa.Column("tree_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("schematic", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "boundary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("code ~ '^[A-Z0-9][A-Z0-9._-]*$'", name=op.f("ck_plots_code_format")),
        sa.CheckConstraint(
            "jsonb_typeof(boundary) = 'array'", name=op.f("ck_plots_boundary_is_array")
        ),
        sa.CheckConstraint("area_ha >= 0", name=op.f("ck_plots_area_non_negative")),
        sa.CheckConstraint(
            "planting_year BETWEEN 1900 AND 2100", name=op.f("ck_plots_planting_year_range")
        ),
        sa.CheckConstraint("tree_count >= 0", name=op.f("ck_plots_tree_count_non_negative")),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"], name=op.f("fk_plots_farm_id_farms"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_plots")),
        sa.UniqueConstraint("farm_id", "code", name=op.f("uq_plots_farm_id_code")),
        sa.UniqueConstraint("id", "farm_id", name=op.f("uq_plots_id_farm_id")),
    )
    op.create_table(
        "stations",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("farm_id", sa.BigInteger(), nullable=False),
        sa.Column("plot_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "device_status",
            sa.Enum(
                "ONLINE",
                "OFFLINE",
                "MAINTENANCE",
                "ERROR",
                name="device_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "sync_status",
            sa.Enum(
                "SYNCED",
                "PENDING",
                "FAILED",
                "NEVER",
                name="sync_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="NEVER",
            nullable=False,
        ),
        sa.Column("latitude", sa.Double(), nullable=False),
        sa.Column("longitude", sa.Double(), nullable=False),
        sa.Column("schematic", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("installed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pending_images", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("battery_percent", sa.SmallInteger(), nullable=True),
        sa.Column("signal_label", sa.String(length=64), nullable=True),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("code ~ '^[A-Z0-9][A-Z0-9._-]*$'", name=op.f("ck_stations_code_format")),
        sa.CheckConstraint(
            "battery_percent BETWEEN 0 AND 100", name=op.f("ck_stations_battery_percent_range")
        ),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90", name=op.f("ck_stations_latitude_range")),
        sa.CheckConstraint(
            "longitude BETWEEN -180 AND 180", name=op.f("ck_stations_longitude_range")
        ),
        sa.CheckConstraint(
            "pending_images >= 0", name=op.f("ck_stations_pending_images_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"], name=op.f("fk_stations_farm_id_farms"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["plot_id", "farm_id"],
            ["plots.id", "plots.farm_id"],
            name=op.f("fk_stations_plot_id_plots"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stations")),
        sa.UniqueConstraint("code", name=op.f("uq_stations_code")),
        sa.UniqueConstraint("id", "farm_id", name=op.f("uq_stations_id_farm_id")),
    )
    op.create_index(op.f("ix_stations_farm_id"), "stations", ["farm_id"], unique=False)
    op.create_index("ix_stations_plot_id_farm_id", "stations", ["plot_id", "farm_id"], unique=False)
    op.create_table(
        "activities",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "SYNC",
                "DETECTION",
                "ALERT",
                "TRAP_REPLACEMENT",
                "JOURNAL",
                "MAINTENANCE",
                "SYSTEM",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("farm_id", sa.BigInteger(), nullable=True),
        sa.Column("station_id", sa.BigInteger(), nullable=True),
        sa.Column("link", sa.String(length=300), nullable=True),
        sa.Column("actor_id", sa.String(length=64), nullable=True),
        sa.Column("actor_name", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"], name=op.f("fk_activities_farm_id_farms"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["station_id"],
            ["stations.id"],
            name=op.f("fk_activities_station_id_stations"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activities")),
    )
    op.create_index("ix_activities_created_at", "activities", ["created_at"], unique=False)
    op.create_index(
        "ix_activities_farm_id_created_at", "activities", ["farm_id", "created_at"], unique=False
    )
    op.create_index(op.f("ix_activities_station_id"), "activities", ["station_id"], unique=False)
    op.create_table(
        "maintenance_records",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("station_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "INSTALLATION",
                "CAMERA_CLEANING",
                "BATTERY",
                "FIRMWARE",
                "REPAIR",
                "INSPECTION",
                name="type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("performed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("performed_by", sa.String(length=200), nullable=False),
        sa.Column(
            "result",
            sa.Enum(
                "OK",
                "NEEDS_FOLLOW_UP",
                name="result",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["station_id"],
            ["stations.id"],
            name=op.f("fk_maintenance_records_station_id_stations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_maintenance_records")),
    )
    op.create_index(
        "ix_maintenance_records_station_id_performed_at",
        "maintenance_records",
        ["station_id", "performed_at"],
        unique=False,
    )
    op.create_table(
        "reports",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "OVERVIEW",
                "PEST_MONITORING",
                "STATION_ACTIVITY",
                "ALERTS",
                "JOURNALS",
                name="type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("farm_id", sa.BigInteger(), nullable=True),
        sa.Column("plot_id", sa.BigInteger(), nullable=True),
        sa.Column("station_id", sa.BigInteger(), nullable=True),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_to", sa.Date(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("code ~ '^[A-Z0-9][A-Z0-9._-]*$'", name=op.f("ck_reports_code_format")),
        sa.CheckConstraint("period_from <= period_to", name=op.f("ck_reports_period_ordered")),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"], name=op.f("fk_reports_farm_id_farms"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["plot_id"], ["plots.id"], name=op.f("fk_reports_plot_id_plots"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["station_id"],
            ["stations.id"],
            name=op.f("fk_reports_station_id_stations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reports")),
        sa.UniqueConstraint("code", name=op.f("uq_reports_code")),
    )
    op.create_index("ix_reports_created_at", "reports", ["created_at"], unique=False)
    op.create_index(op.f("ix_reports_farm_id"), "reports", ["farm_id"], unique=False)
    op.create_index(op.f("ix_reports_plot_id"), "reports", ["plot_id"], unique=False)
    op.create_index(op.f("ix_reports_station_id"), "reports", ["station_id"], unique=False)
    op.create_table(
        "station_configs",
        sa.Column("station_id", sa.BigInteger(), nullable=False),
        sa.Column("device_code", sa.String(length=64), server_default="", nullable=False),
        sa.Column("firmware_version", sa.String(length=32), nullable=True),
        sa.Column("install_position", sa.String(length=200), server_default="", nullable=False),
        sa.Column("pole_height_m", sa.Double(), nullable=True),
        sa.Column(
            "capture_times",
            postgresql.ARRAY(sa.Time()),
            server_default=sa.text("'{}'::time[]"),
            nullable=False,
        ),
        sa.Column(
            "capture_frequency",
            sa.Enum(
                "DAILY",
                "TWICE_DAILY",
                "EVERY_6H",
                "EVERY_12H",
                name="capture_frequency",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("flash_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("sync_method", sa.String(length=200), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "pole_height_m > 0", name=op.f("ck_station_configs_pole_height_positive")
        ),
        sa.ForeignKeyConstraint(
            ["station_id"],
            ["stations.id"],
            name=op.f("fk_station_configs_station_id_stations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("station_id", name=op.f("pk_station_configs")),
    )
    op.create_index(
        "uq_station_configs_device_code",
        "station_configs",
        ["device_code"],
        unique=True,
        postgresql_where=sa.text("device_code <> ''"),
    )
    op.create_table(
        "trap_sessions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("station_id", sa.BigInteger(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "ACTIVE",
                "CLOSED",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("trap_type", sa.String(length=200), server_default="", nullable=False),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'ACTIVE' AND ended_at IS NULL)"
            " OR (status = 'CLOSED' AND ended_at IS NOT NULL)",
            name=op.f("ck_trap_sessions_status_matches_ended_at"),
        ),
        sa.CheckConstraint(
            "code ~ '^[A-Z0-9][A-Z0-9._-]*$'", name=op.f("ck_trap_sessions_code_format")
        ),
        sa.CheckConstraint(
            "ended_at IS NULL OR ended_at > started_at",
            name=op.f("ck_trap_sessions_ended_after_started"),
        ),
        sa.ForeignKeyConstraint(
            ["station_id"],
            ["stations.id"],
            name=op.f("fk_trap_sessions_station_id_stations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trap_sessions")),
        sa.UniqueConstraint("code", name=op.f("uq_trap_sessions_code")),
        sa.UniqueConstraint("id", "station_id", name=op.f("uq_trap_sessions_id_station_id")),
    )
    op.create_index(
        "ix_trap_sessions_station_id_started_at",
        "trap_sessions",
        ["station_id", "started_at"],
        unique=False,
    )
    op.create_index(
        "uq_trap_sessions_one_active_per_station",
        "trap_sessions",
        ["station_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_table(
        "trap_images",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("station_id", sa.BigInteger(), nullable=False),
        sa.Column("trap_session_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "UPLOAD",
                "SAMPLE",
                "STATION",
                name="source",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("bucket", sa.String(length=63), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("content_type", sa.String(length=32), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "captured_at_source",
            sa.Enum(
                "CLIENT",
                "UPLOAD_TIME",
                name="captured_at_source",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("uploaded_by", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png')",
            name=op.f("ck_trap_images_content_type_supported"),
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_trap_images_sha256_format")),
        sa.CheckConstraint(
            "length(object_key) > 0", name=op.f("ck_trap_images_object_key_not_empty")
        ),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_trap_images_size_positive")),
        sa.CheckConstraint(
            "width > 0 AND height > 0", name=op.f("ck_trap_images_dimensions_positive")
        ),
        sa.ForeignKeyConstraint(
            ["station_id"],
            ["stations.id"],
            name=op.f("fk_trap_images_station_id_stations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["trap_session_id", "station_id"],
            ["trap_sessions.id", "trap_sessions.station_id"],
            name=op.f("fk_trap_images_trap_session_id_trap_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trap_images")),
        sa.UniqueConstraint("bucket", "object_key", name=op.f("uq_trap_images_bucket_object_key")),
        sa.UniqueConstraint("station_id", "sha256", name=op.f("uq_trap_images_station_id_sha256")),
    )
    op.create_index(
        "ix_trap_images_station_id_captured_at",
        "trap_images",
        ["station_id", "captured_at"],
        unique=False,
    )
    op.create_index(
        "ix_trap_images_trap_session_id_captured_at",
        "trap_images",
        ["trap_session_id", "captured_at"],
        unique=False,
    )
    op.create_table(
        "detections",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("trap_image_id", sa.BigInteger(), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("model_architecture", sa.String(length=64), nullable=False),
        sa.Column("model_sha256", sa.String(length=64), nullable=False),
        sa.Column("inference_device", sa.String(length=16), nullable=False),
        sa.Column("image_size", sa.Integer(), nullable=False),
        sa.Column("confidence_threshold", sa.Double(), nullable=False),
        sa.Column("iou_threshold", sa.Double(), nullable=False),
        sa.Column("max_detections", sa.Integer(), nullable=False),
        sa.Column("target_class_id", sa.SmallInteger(), nullable=False),
        sa.Column("target_class_name", sa.String(length=64), nullable=False),
        sa.Column("model_pest_count", sa.Integer(), nullable=False),
        sa.Column("model_detection_count", sa.Integer(), nullable=False),
        sa.Column("queue_ms", sa.Double(), nullable=False),
        sa.Column("inference_ms", sa.Double(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("annotated_bucket", sa.String(length=63), nullable=True),
        sa.Column("annotated_object_key", sa.String(length=512), nullable=True),
        sa.Column(
            "verification_status",
            sa.Enum(
                "PENDING",
                "VERIFIED",
                "ADJUSTED",
                "REJECTED",
                name="verification_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column("verified_count", sa.Integer(), nullable=True),
        sa.Column("verified_by", sa.String(length=64), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(verification_status = 'PENDING') = (verified_at IS NULL)",
            name=op.f("ck_detections_verified_at_matches_status"),
        ),
        sa.CheckConstraint(
            "(verification_status IN ('VERIFIED', 'ADJUSTED')) = (verified_count IS NOT NULL)",
            name=op.f("ck_detections_verified_count_matches_status"),
        ),
        sa.CheckConstraint(
            "model_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_detections_model_sha256_format")
        ),
        sa.CheckConstraint(
            "(annotated_bucket IS NULL) = (annotated_object_key IS NULL)",
            name=op.f("ck_detections_annotated_reference_complete"),
        ),
        sa.CheckConstraint(
            "confidence_threshold > 0 AND confidence_threshold < 1",
            name=op.f("ck_detections_confidence_threshold_range"),
        ),
        sa.CheckConstraint("image_size > 0", name=op.f("ck_detections_image_size_positive")),
        sa.CheckConstraint(
            "iou_threshold > 0 AND iou_threshold <= 1",
            name=op.f("ck_detections_iou_threshold_range"),
        ),
        sa.CheckConstraint(
            "max_detections > 0", name=op.f("ck_detections_max_detections_positive")
        ),
        sa.CheckConstraint(
            "model_detection_count >= model_pest_count",
            name=op.f("ck_detections_detection_count_covers_pests"),
        ),
        sa.CheckConstraint(
            "model_pest_count >= 0", name=op.f("ck_detections_model_pest_count_non_negative")
        ),
        sa.CheckConstraint(
            "queue_ms >= 0 AND inference_ms >= 0", name=op.f("ck_detections_timings_non_negative")
        ),
        sa.CheckConstraint(
            "target_class_id >= 0", name=op.f("ck_detections_target_class_id_non_negative")
        ),
        sa.CheckConstraint(
            "verified_count >= 0", name=op.f("ck_detections_verified_count_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["trap_image_id"],
            ["trap_images.id"],
            name=op.f("fk_detections_trap_image_id_trap_images"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_detections")),
        sa.UniqueConstraint(
            "annotated_bucket",
            "annotated_object_key",
            name=op.f("uq_detections_annotated_bucket_annotated_object_key"),
        ),
        sa.UniqueConstraint("trap_image_id", name=op.f("uq_detections_trap_image_id")),
    )
    op.create_index(
        "ix_detections_verification_status", "detections", ["verification_status"], unique=False
    )
    op.create_table(
        "alerts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column(
            "level",
            sa.Enum(
                "NORMAL",
                "WATCH",
                "WARNING",
                "CRITICAL",
                name="level",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("station_id", sa.BigInteger(), nullable=False),
        sa.Column("trap_session_id", sa.BigInteger(), nullable=False),
        sa.Column("detection_id", sa.BigInteger(), nullable=False),
        sa.Column("pest_count", sa.Integer(), nullable=False),
        sa.Column("threshold_min_count", sa.Integer(), nullable=False),
        sa.Column("threshold_label", sa.String(length=100), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "NEW",
                "ACKNOWLEDGED",
                "IN_PROGRESS",
                "RESOLVED",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="NEW",
            nullable=False,
        ),
        sa.Column("assignee_id", sa.String(length=64), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'RESOLVED') = (resolved_at IS NOT NULL)",
            name=op.f("ck_alerts_resolved_at_matches_status"),
        ),
        sa.CheckConstraint("code ~ '^[A-Z0-9][A-Z0-9._-]*$'", name=op.f("ck_alerts_code_format")),
        sa.CheckConstraint(
            "status <> 'RESOLVED' OR length(btrim(coalesce(resolution_note, ''))) > 0",
            name=op.f("ck_alerts_resolution_note_required"),
        ),
        sa.CheckConstraint("pest_count >= 0", name=op.f("ck_alerts_pest_count_non_negative")),
        sa.CheckConstraint(
            "pest_count >= threshold_min_count", name=op.f("ck_alerts_count_reaches_threshold")
        ),
        sa.CheckConstraint(
            "threshold_min_count >= 0", name=op.f("ck_alerts_threshold_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["detection_id"],
            ["detections.id"],
            name=op.f("fk_alerts_detection_id_detections"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["station_id"],
            ["stations.id"],
            name=op.f("fk_alerts_station_id_stations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["trap_session_id", "station_id"],
            ["trap_sessions.id", "trap_sessions.station_id"],
            name=op.f("fk_alerts_trap_session_id_trap_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alerts")),
        sa.UniqueConstraint("code", name=op.f("uq_alerts_code")),
        sa.UniqueConstraint("detection_id", name=op.f("uq_alerts_detection_id")),
    )
    op.create_index(
        "ix_alerts_station_id_created_at", "alerts", ["station_id", "created_at"], unique=False
    )
    op.create_index("ix_alerts_status", "alerts", ["status"], unique=False)
    op.create_index("ix_alerts_trap_session_id", "alerts", ["trap_session_id"], unique=False)
    op.create_table(
        "detection_boxes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("detection_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "MODEL",
                "MANUAL",
                name="source",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("class_id", sa.SmallInteger(), nullable=False),
        sa.Column("class_name", sa.String(length=64), nullable=False),
        sa.Column("confidence", sa.Double(), nullable=True),
        sa.Column("x1", sa.Double(), nullable=False),
        sa.Column("y1", sa.Double(), nullable=False),
        sa.Column("x2", sa.Double(), nullable=False),
        sa.Column("y2", sa.Double(), nullable=False),
        sa.Column("rejected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(source = 'MODEL' AND confidence IS NOT NULL AND confidence BETWEEN 0 AND 1)"
            " OR (source = 'MANUAL' AND confidence IS NULL)",
            name=op.f("ck_detection_boxes_confidence_matches_source"),
        ),
        sa.CheckConstraint("class_id >= 0", name=op.f("ck_detection_boxes_class_id_non_negative")),
        sa.CheckConstraint(
            "x1 >= 0 AND y1 >= 0", name=op.f("ck_detection_boxes_origin_non_negative")
        ),
        sa.CheckConstraint(
            "x2 > x1 AND y2 > y1", name=op.f("ck_detection_boxes_box_positive_size")
        ),
        sa.ForeignKeyConstraint(
            ["detection_id"],
            ["detections.id"],
            name=op.f("fk_detection_boxes_detection_id_detections"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_detection_boxes")),
    )
    op.create_index(
        "ix_detection_boxes_detection_id", "detection_boxes", ["detection_id"], unique=False
    )
    op.create_table(
        "alert_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("alert_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "action",
            sa.Enum(
                "CREATED",
                "ACKNOWLEDGED",
                "ASSIGNED",
                "STATUS_CHANGED",
                "NOTE",
                "ATTACHMENT",
                "JOURNAL_LINKED",
                "UPDATED",
                name="action",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "from_status",
            sa.Enum(
                "NEW",
                "ACKNOWLEDGED",
                "IN_PROGRESS",
                "RESOLVED",
                name="from_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column(
            "to_status",
            sa.Enum(
                "NEW",
                "ACKNOWLEDGED",
                "IN_PROGRESS",
                "RESOLVED",
                name="to_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("actor_id", sa.String(length=64), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["alert_id"],
            ["alerts.id"],
            name=op.f("fk_alert_events_alert_id_alerts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert_events")),
    )
    op.create_index(
        "ix_alert_events_alert_id_created_at",
        "alert_events",
        ["alert_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "journals",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "FIELD_INSPECTION",
                "PEST_INSPECTION",
                "TRAP_REPLACEMENT",
                "DEVICE_INSTALLATION",
                "DEVICE_MAINTENANCE",
                "PEST_CONTROL",
                "PESTICIDE_RECORD",
                "OTHER",
                name="type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("farm_id", sa.BigInteger(), nullable=False),
        sa.Column("plot_id", sa.BigInteger(), nullable=True),
        sa.Column("station_id", sa.BigInteger(), nullable=True),
        sa.Column("performed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("performed_by", sa.String(length=200), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("content", sa.Text(), server_default="", nullable=False),
        sa.Column("alert_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "outcome",
            sa.Enum(
                "COMPLETED",
                "FOLLOW_UP",
                "NOT_COMPLETED",
                name="outcome",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("result_note", sa.Text(), server_default="", nullable=False),
        sa.Column("trap_session_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(type = 'TRAP_REPLACEMENT') = (trap_session_id IS NOT NULL)",
            name=op.f("ck_journals_trap_session_matches_type"),
        ),
        sa.CheckConstraint("code ~ '^[A-Z0-9][A-Z0-9._-]*$'", name=op.f("ck_journals_code_format")),
        sa.CheckConstraint(
            "type <> 'TRAP_REPLACEMENT' OR station_id IS NOT NULL",
            name=op.f("ck_journals_trap_replacement_has_station"),
        ),
        sa.ForeignKeyConstraint(
            ["alert_id"],
            ["alerts.id"],
            name=op.f("fk_journals_alert_id_alerts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"], name=op.f("fk_journals_farm_id_farms"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["plot_id", "farm_id"],
            ["plots.id", "plots.farm_id"],
            name=op.f("fk_journals_plot_id_plots"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["station_id", "farm_id"],
            ["stations.id", "stations.farm_id"],
            name=op.f("fk_journals_station_id_stations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["trap_session_id", "station_id"],
            ["trap_sessions.id", "trap_sessions.station_id"],
            name=op.f("fk_journals_trap_session_id_trap_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_journals")),
        sa.UniqueConstraint("code", name=op.f("uq_journals_code")),
        sa.UniqueConstraint("trap_session_id", name=op.f("uq_journals_trap_session_id")),
    )
    op.create_index("ix_journals_alert_id", "journals", ["alert_id"], unique=False)
    op.create_index(
        "ix_journals_farm_id_performed_at", "journals", ["farm_id", "performed_at"], unique=False
    )
    op.create_index("ix_journals_station_id", "journals", ["station_id"], unique=False)
    op.create_table(
        "attachments",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("alert_id", sa.BigInteger(), nullable=True),
        sa.Column("journal_id", sa.BigInteger(), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("bucket", sa.String(length=63), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("content_type", sa.String(length=32), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("uploaded_by", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png')",
            name=op.f("ck_attachments_content_type_supported"),
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_attachments_sha256_format")),
        sa.CheckConstraint(
            "num_nonnulls(alert_id, journal_id) = 1", name=op.f("ck_attachments_exactly_one_owner")
        ),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_attachments_size_positive")),
        sa.ForeignKeyConstraint(
            ["alert_id"],
            ["alerts.id"],
            name=op.f("fk_attachments_alert_id_alerts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["journal_id"],
            ["journals.id"],
            name=op.f("fk_attachments_journal_id_journals"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attachments")),
        sa.UniqueConstraint("bucket", "object_key", name=op.f("uq_attachments_bucket_object_key")),
    )
    op.create_index("ix_attachments_alert_id", "attachments", ["alert_id"], unique=False)
    op.create_index("ix_attachments_journal_id", "attachments", ["journal_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_attachments_journal_id", table_name="attachments")
    op.drop_index("ix_attachments_alert_id", table_name="attachments")
    op.drop_table("attachments")
    op.drop_index("ix_journals_station_id", table_name="journals")
    op.drop_index("ix_journals_farm_id_performed_at", table_name="journals")
    op.drop_index("ix_journals_alert_id", table_name="journals")
    op.drop_table("journals")
    op.drop_index("ix_alert_events_alert_id_created_at", table_name="alert_events")
    op.drop_table("alert_events")
    op.drop_index("ix_detection_boxes_detection_id", table_name="detection_boxes")
    op.drop_table("detection_boxes")
    op.drop_index("ix_alerts_trap_session_id", table_name="alerts")
    op.drop_index("ix_alerts_status", table_name="alerts")
    op.drop_index("ix_alerts_station_id_created_at", table_name="alerts")
    op.drop_table("alerts")
    op.drop_index("ix_detections_verification_status", table_name="detections")
    op.drop_table("detections")
    op.drop_index("ix_trap_images_trap_session_id_captured_at", table_name="trap_images")
    op.drop_index("ix_trap_images_station_id_captured_at", table_name="trap_images")
    op.drop_table("trap_images")
    op.drop_index(
        "uq_trap_sessions_one_active_per_station",
        table_name="trap_sessions",
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.drop_index("ix_trap_sessions_station_id_started_at", table_name="trap_sessions")
    op.drop_table("trap_sessions")
    op.drop_index(
        "uq_station_configs_device_code",
        table_name="station_configs",
        postgresql_where=sa.text("device_code <> ''"),
    )
    op.drop_table("station_configs")
    op.drop_index(op.f("ix_reports_station_id"), table_name="reports")
    op.drop_index(op.f("ix_reports_plot_id"), table_name="reports")
    op.drop_index(op.f("ix_reports_farm_id"), table_name="reports")
    op.drop_index("ix_reports_created_at", table_name="reports")
    op.drop_table("reports")
    op.drop_index(
        "ix_maintenance_records_station_id_performed_at", table_name="maintenance_records"
    )
    op.drop_table("maintenance_records")
    op.drop_index(op.f("ix_activities_station_id"), table_name="activities")
    op.drop_index("ix_activities_farm_id_created_at", table_name="activities")
    op.drop_index("ix_activities_created_at", table_name="activities")
    op.drop_table("activities")
    op.drop_index("ix_stations_plot_id_farm_id", table_name="stations")
    op.drop_index(op.f("ix_stations_farm_id"), table_name="stations")
    op.drop_table("stations")
    op.drop_table("plots")
    op.drop_index(op.f("ix_farms_region_id"), table_name="farms")
    op.drop_table("farms")
    op.drop_table("regions")
    op.drop_index("ix_notifications_created_at", table_name="notifications")
    op.drop_table("notifications")
    op.drop_table("app_settings")
    op.drop_table("alert_thresholds")
