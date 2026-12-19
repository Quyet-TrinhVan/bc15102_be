"""Owner decisions OD-09 and OD-12 (corrective schema migration).

Revision ID: 7c3e91d2a4b6
Revises: 409f024fc5ef
Create Date: 2026-12-19 09:46:44.370637

Corrective migration (BE-06); revision 409f024fc5ef is not rewritten.

- OD-12: ``trap_images`` uniqueness moves from ``(station_id, sha256)`` to
  ``(trap_session_id, sha256)``. ``trap_session_id`` is NOT NULL, so there is no
  NULL loophole (no ``NULLS NOT DISTINCT`` needed).
- OD-09: ``notifications.read_at`` (one global flag) is replaced by
  ``notification_reads (notification_id, actor_id, read_at)``; rows are removed
  with their notification (``ON DELETE CASCADE``).

Data: no notification endpoint existed before this revision, so
``notifications.read_at`` held no data. Downgrade restores the column empty
(per-account read state is lost) and fails if one photo is stored in two trap
sessions of the same station; it is meant for test databases only.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c3e91d2a4b6"
down_revision: str | None = "409f024fc5ef"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notification_reads",
        sa.Column("notification_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.String(length=64), nullable=False),
        sa.Column(
            "read_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["notification_id"],
            ["notifications.id"],
            name=op.f("fk_notification_reads_notification_id_notifications"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("notification_id", "actor_id", name=op.f("pk_notification_reads")),
    )
    op.drop_column("notifications", "read_at")
    op.drop_constraint(op.f("uq_trap_images_station_id_sha256"), "trap_images", type_="unique")
    op.create_unique_constraint(
        op.f("uq_trap_images_trap_session_id_sha256"), "trap_images", ["trap_session_id", "sha256"]
    )


def downgrade() -> None:
    op.drop_constraint(op.f("uq_trap_images_trap_session_id_sha256"), "trap_images", type_="unique")
    op.create_unique_constraint(
        op.f("uq_trap_images_station_id_sha256"), "trap_images", ["station_id", "sha256"]
    )
    op.add_column("notifications", sa.Column("read_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_table("notification_reads")
