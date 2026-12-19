"""Saved reports, alert thresholds, application settings, notifications and
the activity feed.

Report contents are not stored: a saved report keeps its parameters and is
recomputed from business records when opened (frontend ``ReportData``).
No business values (thresholds, schedule) are inserted by migrations; they are
configured through the settings API or an approved demo seed (BE-08).
"""

from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base
from src.db.models.common import (
    ACTOR_ID,
    CODE,
    CODE_PATTERN,
    UTC_DATETIME,
    CreatedAt,
    IdentityPk,
    enum_type,
)
from src.db.models.enums import (
    ActivityKind,
    CaptureFrequency,
    NotificationKind,
    ReportType,
    RiskLevel,
)


class Report(IdentityPk, CreatedAt, Base):
    """Saved report definition (frontend ``Report``)."""

    __tablename__ = "reports"
    __table_args__ = (
        UniqueConstraint("code"),
        Index("ix_reports_created_at", "created_at"),
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        CheckConstraint("period_from <= period_to", name="period_ordered"),
    )

    code: Mapped[str] = mapped_column(CODE)
    title: Mapped[str] = mapped_column(String(300))
    type: Mapped[ReportType] = mapped_column(enum_type(ReportType, "type"))
    farm_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("farms.id", ondelete="RESTRICT"), index=True
    )
    plot_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("plots.id", ondelete="RESTRICT"), index=True
    )
    station_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stations.id", ondelete="RESTRICT"), index=True
    )
    # Calendar dates in Asia/Ho_Chi_Minh (the report period chosen by the user).
    period_from: Mapped[date] = mapped_column(Date)
    period_to: Mapped[date] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(ACTOR_ID)


class AlertThreshold(Base):
    """Pest count at which a risk level starts (frontend ``AlertThreshold``).

    Values are configuration (``DEMO_DEFAULT`` until an agronomist approves
    them), never hard-coded. Strictly increasing order across levels is checked
    by the service when the full set is saved.
    """

    __tablename__ = "alert_thresholds"
    __table_args__ = (
        CheckConstraint("min_count >= 0", name="min_count_non_negative"),
        CheckConstraint("level <> 'NORMAL' OR min_count = 0", name="normal_starts_at_zero"),
    )

    level: Mapped[RiskLevel] = mapped_column(enum_type(RiskLevel, "level"), primary_key=True)
    label: Mapped[str] = mapped_column(String(100))
    min_count: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text, server_default="")
    updated_by: Mapped[str | None] = mapped_column(ACTOR_ID)
    updated_at: Mapped[datetime] = mapped_column(UTC_DATETIME)


class AppSettings(Base):
    """Single-row application settings (frontend ``NotificationSettings`` and
    ``MonitoringScheduleSettings``). ``id`` is always 1."""

    __tablename__ = "app_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint("cardinality(default_capture_times) >= 1", name="capture_times_present"),
        CheckConstraint("trap_replacement_days > 0", name="trap_replacement_days_positive"),
        CheckConstraint("sync_reminder_hours > 0", name="sync_reminder_hours_positive"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    notify_in_app: Mapped[bool] = mapped_column(Boolean)
    # Stored preferences only: the demo never sends e-mail or SMS.
    notify_email_simulated: Mapped[bool] = mapped_column(Boolean)
    notify_sms_simulated: Mapped[bool] = mapped_column(Boolean)
    min_alert_level: Mapped[RiskLevel] = mapped_column(enum_type(RiskLevel, "min_alert_level"))
    daily_digest: Mapped[bool] = mapped_column(Boolean)
    digest_time: Mapped[time] = mapped_column(Time())
    default_capture_times: Mapped[list[time]] = mapped_column(ARRAY(Time()))
    default_capture_frequency: Mapped[CaptureFrequency] = mapped_column(
        enum_type(CaptureFrequency, "default_capture_frequency")
    )
    trap_replacement_days: Mapped[int] = mapped_column(SmallInteger)
    sync_reminder_hours: Mapped[int] = mapped_column(SmallInteger)
    updated_by: Mapped[str | None] = mapped_column(ACTOR_ID)
    updated_at: Mapped[datetime] = mapped_column(UTC_DATETIME)


class Notification(IdentityPk, CreatedAt, Base):
    """In-app notification (frontend ``Notification``), visible to every demo
    account. Read state is kept per demo account in ``notification_reads``
    (OD-09); the API derives the frontend ``read`` flag for the caller."""

    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_created_at", "created_at"),)

    kind: Mapped[NotificationKind] = mapped_column(enum_type(NotificationKind, "kind"))
    level: Mapped[RiskLevel | None] = mapped_column(enum_type(RiskLevel, "level"))
    title: Mapped[str] = mapped_column(String(300))
    message: Mapped[str] = mapped_column(Text)
    # Relative frontend route such as /alerts/12 (never an absolute URL).
    link: Mapped[str | None] = mapped_column(String(300))


class NotificationRead(Base):
    """One demo account has read one notification (OD-09). Rows belong to the
    notification and are removed with it (``CASCADE``)."""

    __tablename__ = "notification_reads"

    notification_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("notifications.id", ondelete="CASCADE"), primary_key=True
    )
    actor_id: Mapped[str] = mapped_column(ACTOR_ID, primary_key=True)
    read_at: Mapped[datetime] = mapped_column(UTC_DATETIME, server_default=func.now())


class Activity(IdentityPk, CreatedAt, Base):
    """Append-only activity feed entry (frontend ``Activity``). Activity rows
    never block deleting a farm or station (``SET NULL``)."""

    __tablename__ = "activities"
    __table_args__ = (
        Index("ix_activities_created_at", "created_at"),
        Index("ix_activities_farm_id_created_at", "farm_id", "created_at"),
    )

    kind: Mapped[ActivityKind] = mapped_column(enum_type(ActivityKind, "kind"))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, server_default="")
    farm_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("farms.id", ondelete="SET NULL")
    )
    station_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("stations.id", ondelete="SET NULL"), index=True
    )
    link: Mapped[str | None] = mapped_column(String(300))
    actor_id: Mapped[str | None] = mapped_column(ACTOR_ID)
    # Display name snapshot, kept even if the demo account changes.
    actor_name: Mapped[str] = mapped_column(String(200))
