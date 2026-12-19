"""Monitoring stations, their configuration, trap sessions and maintenance log.

Delete behavior:

- ``station_configs`` is part of the station (1:1) → ``ON DELETE CASCADE``.
- Trap sessions, maintenance records and trap images reference the station with
  ``RESTRICT``: a station that has monitoring history cannot be deleted.
- A trap session referenced by images, alerts or a journal cannot be deleted.
"""

from __future__ import annotations

from datetime import datetime, time
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base
from src.db.models.common import (
    CODE,
    CODE_PATTERN,
    NAME,
    UTC_DATETIME,
    CreatedAt,
    IdentityPk,
    Timestamps,
    enum_type,
)
from src.db.models.enums import (
    CaptureFrequency,
    DeviceStatus,
    MaintenanceResult,
    MaintenanceType,
    SyncStatus,
    TrapSessionOrigin,
    TrapSessionStatus,
)

if TYPE_CHECKING:
    from src.db.models.farms import Plot


class Station(IdentityPk, Timestamps, Base):
    """Smart sticky-trap station (frontend ``Station``).

    ``farm_id`` is stored together with ``plot_id`` and checked by a composite
    foreign key to ``plots (id, farm_id)``, so a station can never point to a plot
    of another farm. ``lastCaptureAt`` and the current trap session are derived
    (latest image, the single ``ACTIVE`` session), not stored.
    """

    __tablename__ = "stations"
    __table_args__ = (
        UniqueConstraint("code"),
        UniqueConstraint("id", "farm_id"),
        ForeignKeyConstraint(
            ["plot_id", "farm_id"], ["plots.id", "plots.farm_id"], ondelete="RESTRICT"
        ),
        Index("ix_stations_plot_id_farm_id", "plot_id", "farm_id"),
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
        CheckConstraint("battery_percent BETWEEN 0 AND 100", name="battery_percent_range"),
        CheckConstraint("pending_images >= 0", name="pending_images_non_negative"),
    )

    code: Mapped[str] = mapped_column(CODE)
    name: Mapped[str] = mapped_column(NAME)
    farm_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("farms.id", ondelete="RESTRICT"), index=True
    )
    plot_id: Mapped[int] = mapped_column(BigInteger)
    device_status: Mapped[DeviceStatus] = mapped_column(enum_type(DeviceStatus, "device_status"))
    sync_status: Mapped[SyncStatus] = mapped_column(
        enum_type(SyncStatus, "sync_status"), server_default=SyncStatus.NEVER.value
    )
    latitude: Mapped[float] = mapped_column(Double)
    longitude: Mapped[float] = mapped_column(Double)
    # Display-only position on the orchard schematic: {x, y} in 0..1.
    schematic: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    installed_at: Mapped[datetime] = mapped_column(UTC_DATETIME)
    last_sync_at: Mapped[datetime | None] = mapped_column(UTC_DATETIME)
    pending_images: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    battery_percent: Mapped[int | None] = mapped_column(SmallInteger)
    signal_label: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text, server_default="")

    plot: Mapped[Plot] = relationship(back_populates="stations", lazy="raise")
    config: Mapped[StationConfig | None] = relationship(
        back_populates="station", lazy="raise", passive_deletes=True
    )
    trap_sessions: Mapped[list[TrapSession]] = relationship(back_populates="station", lazy="raise")


class StationConfig(Timestamps, Base):
    """Device configuration of one station (frontend ``StationConfiguration``)."""

    __tablename__ = "station_configs"
    __table_args__ = (
        CheckConstraint("pole_height_m > 0", name="pole_height_positive"),
        # One physical device belongs to one station; empty means "not recorded".
        Index(
            "uq_station_configs_device_code",
            "device_code",
            unique=True,
            postgresql_where=text("device_code <> ''"),
        ),
    )

    station_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stations.id", ondelete="CASCADE"), primary_key=True
    )
    device_code: Mapped[str] = mapped_column(String(64), server_default="")
    firmware_version: Mapped[str | None] = mapped_column(String(32))
    install_position: Mapped[str] = mapped_column(String(200), server_default="")
    pole_height_m: Mapped[float | None] = mapped_column(Double)
    capture_times: Mapped[list[time]] = mapped_column(
        ARRAY(Time()), server_default=text("'{}'::time[]")
    )
    capture_frequency: Mapped[CaptureFrequency] = mapped_column(
        enum_type(CaptureFrequency, "capture_frequency")
    )
    flash_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    sync_method: Mapped[str] = mapped_column(String(200), server_default="")

    station: Mapped[Station] = relationship(back_populates="config", lazy="raise")


class TrapSession(IdentityPk, Timestamps, Base):
    """Lifetime of one sticky trap sheet at a station (frontend ``TrapSession``).

    Pest counts restart at 0 in a new session. At most one ``ACTIVE`` session per
    station (partial unique index). The session that contains an image's capture
    time is chosen by the service; non-overlap of sessions is a service rule.
    """

    __tablename__ = "trap_sessions"
    __table_args__ = (
        UniqueConstraint("code"),
        # Target of composite foreign keys "image/alert session belongs to station".
        UniqueConstraint("id", "station_id"),
        Index("ix_trap_sessions_station_id_started_at", "station_id", "started_at"),
        Index(
            "uq_trap_sessions_one_active_per_station",
            "station_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        CheckConstraint(
            "(status = 'ACTIVE' AND ended_at IS NULL)"
            " OR (status = 'CLOSED' AND ended_at IS NOT NULL)",
            name="status_matches_ended_at",
        ),
        CheckConstraint("ended_at IS NULL OR ended_at > started_at", name="ended_after_started"),
        # A historical DEMO session is never the current trap sheet (BE-10A.1).
        CheckConstraint("origin = 'FIELD' OR status = 'CLOSED'", name="demo_historical_closed"),
    )

    code: Mapped[str] = mapped_column(CODE)
    station_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stations.id", ondelete="RESTRICT")
    )
    started_at: Mapped[datetime] = mapped_column(UTC_DATETIME)
    ended_at: Mapped[datetime | None] = mapped_column(UTC_DATETIME)
    status: Mapped[TrapSessionStatus] = mapped_column(enum_type(TrapSessionStatus, "status"))
    trap_type: Mapped[str] = mapped_column(String(200), server_default="")
    note: Mapped[str] = mapped_column(Text, server_default="")
    origin: Mapped[TrapSessionOrigin] = mapped_column(
        enum_type(TrapSessionOrigin, "origin"), server_default=TrapSessionOrigin.FIELD.value
    )

    station: Mapped[Station] = relationship(back_populates="trap_sessions", lazy="raise")


class MaintenanceRecord(IdentityPk, CreatedAt, Base):
    """Device maintenance log entry (frontend ``MaintenanceRecord``)."""

    __tablename__ = "maintenance_records"
    __table_args__ = (
        Index("ix_maintenance_records_station_id_performed_at", "station_id", "performed_at"),
    )

    station_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stations.id", ondelete="RESTRICT")
    )
    type: Mapped[MaintenanceType] = mapped_column(enum_type(MaintenanceType, "type"))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, server_default="")
    performed_at: Mapped[datetime] = mapped_column(UTC_DATETIME)
    performed_by: Mapped[str] = mapped_column(String(200))
    result: Mapped[MaintenanceResult] = mapped_column(enum_type(MaintenanceResult, "result"))
