"""Farm journals and file attachments of journals and alerts."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base
from src.db.models.common import (
    ACTOR_ID,
    CODE,
    CODE_PATTERN,
    SHA256_PATTERN,
    UTC_DATETIME,
    CreatedAt,
    IdentityPk,
    Timestamps,
    content_type_check,
    enum_type,
)
from src.db.models.enums import JournalOutcome, JournalType
from src.db.models.farms import Farm


class Journal(IdentityPk, Timestamps, Base):
    """Farm journal entry (frontend ``FarmJournal``).

    Composite foreign keys guarantee that the optional plot and station belong
    to the journal's farm, and that a created trap session belongs to the
    journal's station. A ``TRAP_REPLACEMENT`` journal always records the trap
    session it opened (``trap_session_id``, unique).
    """

    __tablename__ = "journals"
    __table_args__ = (
        UniqueConstraint("code"),
        UniqueConstraint("trap_session_id"),
        ForeignKeyConstraint(
            ["plot_id", "farm_id"], ["plots.id", "plots.farm_id"], ondelete="RESTRICT"
        ),
        ForeignKeyConstraint(
            ["station_id", "farm_id"], ["stations.id", "stations.farm_id"], ondelete="RESTRICT"
        ),
        ForeignKeyConstraint(
            ["trap_session_id", "station_id"],
            ["trap_sessions.id", "trap_sessions.station_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_journals_farm_id_performed_at", "farm_id", "performed_at"),
        Index("ix_journals_station_id", "station_id"),
        Index("ix_journals_alert_id", "alert_id"),
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        CheckConstraint(
            "(type = 'TRAP_REPLACEMENT') = (trap_session_id IS NOT NULL)",
            name="trap_session_matches_type",
        ),
        CheckConstraint(
            "type <> 'TRAP_REPLACEMENT' OR station_id IS NOT NULL",
            name="trap_replacement_has_station",
        ),
    )

    code: Mapped[str] = mapped_column(CODE)
    title: Mapped[str] = mapped_column(String(300))
    type: Mapped[JournalType] = mapped_column(enum_type(JournalType, "type"))
    farm_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("farms.id", ondelete="RESTRICT"))
    plot_id: Mapped[int | None] = mapped_column(BigInteger)
    station_id: Mapped[int | None] = mapped_column(BigInteger)
    performed_at: Mapped[datetime] = mapped_column(UTC_DATETIME)
    # Free text name of the person who did the work (may differ from the author).
    performed_by: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(ACTOR_ID)
    content: Mapped[str] = mapped_column(Text, server_default="")
    alert_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("alerts.id", ondelete="RESTRICT")
    )
    outcome: Mapped[JournalOutcome] = mapped_column(enum_type(JournalOutcome, "outcome"))
    result_note: Mapped[str] = mapped_column(Text, server_default="")
    trap_session_id: Mapped[int | None] = mapped_column(BigInteger)

    farm: Mapped[Farm] = relationship(lazy="raise")
    attachments: Mapped[list[Attachment]] = relationship(
        back_populates="journal", lazy="raise", passive_deletes=True
    )


class Attachment(IdentityPk, CreatedAt, Base):
    """Image attached to exactly one alert or one journal; bytes live in MinIO.

    Deleting a journal deletes its attachment rows (``CASCADE``); the service
    removes the MinIO objects best-effort. Alerts are never deleted.
    """

    __tablename__ = "attachments"
    __table_args__ = (
        UniqueConstraint("bucket", "object_key"),
        Index("ix_attachments_alert_id", "alert_id"),
        Index("ix_attachments_journal_id", "journal_id"),
        CheckConstraint("num_nonnulls(alert_id, journal_id) = 1", name="exactly_one_owner"),
        CheckConstraint(content_type_check("content_type"), name="content_type_supported"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint(f"sha256 ~ '{SHA256_PATTERN}'", name="sha256_format"),
    )

    alert_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("alerts.id", ondelete="RESTRICT")
    )
    journal_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("journals.id", ondelete="CASCADE")
    )
    original_filename: Mapped[str] = mapped_column(String(255))
    bucket: Mapped[str] = mapped_column(String(63))
    object_key: Mapped[str] = mapped_column(String(512))
    content_type: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[str] = mapped_column(ACTOR_ID)

    journal: Mapped[Journal | None] = relationship(back_populates="attachments", lazy="raise")
