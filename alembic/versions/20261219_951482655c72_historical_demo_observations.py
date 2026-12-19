"""Historical demo observations (BE-10A.1).

Revision ID: 951482655c72
Revises: 7c3e91d2a4b6
Create Date: 2026-12-19 17:30:00.000000

Backward compatible: existing rows keep their meaning and no row is changed.

- ``trap_sessions.origin`` (``FIELD`` | ``DEMO_HISTORICAL``, default ``FIELD``):
  persisted provenance of sessions created automatically for historical DEMO
  observations. CHECK ``origin = 'FIELD' OR status = 'CLOSED'``: a historical
  DEMO session is never the station's ACTIVE trap sheet.
- ``trap_images.captured_at_source`` accepts ``DEMO_OBSERVATION``: an observation
  moment chosen by the user in historical demo mode (not the real capture time).
- Duplicate identity: the unique constraint ``(trap_session_id, sha256)`` becomes a
  partial unique index with the same name for every non-DEMO image (normal mode
  unchanged), plus ``uq_trap_images_demo_observation`` on
  ``(station_id, captured_at, sha256)`` for DEMO observations, so one photo can be
  reused at other moments but never twice at the same moment of one station.

Downgrade (test databases only) fails when DEMO observations or DEMO sessions
exist; it never deletes data.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "951482655c72"
down_revision: str | None = "7c3e91d2a4b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEMO = "captured_at_source = 'DEMO_OBSERVATION'"
_NOT_DEMO = "captured_at_source <> 'DEMO_OBSERVATION'"


def upgrade() -> None:
    op.add_column(
        "trap_sessions",
        sa.Column("origin", sa.String(length=32), server_default="FIELD", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_trap_sessions_origin"),
        "trap_sessions",
        "origin IN ('FIELD', 'DEMO_HISTORICAL')",
    )
    op.create_check_constraint(
        op.f("ck_trap_sessions_demo_historical_closed"),
        "trap_sessions",
        "origin = 'FIELD' OR status = 'CLOSED'",
    )
    op.drop_constraint(op.f("ck_trap_images_captured_at_source"), "trap_images", type_="check")
    op.create_check_constraint(
        op.f("ck_trap_images_captured_at_source"),
        "trap_images",
        "captured_at_source IN ('CLIENT', 'UPLOAD_TIME', 'DEMO_OBSERVATION')",
    )
    op.drop_constraint(op.f("uq_trap_images_trap_session_id_sha256"), "trap_images", type_="unique")
    op.create_index(
        "uq_trap_images_trap_session_id_sha256",
        "trap_images",
        ["trap_session_id", "sha256"],
        unique=True,
        postgresql_where=sa.text(_NOT_DEMO),
    )
    op.create_index(
        "uq_trap_images_demo_observation",
        "trap_images",
        ["station_id", "captured_at", "sha256"],
        unique=True,
        postgresql_where=sa.text(_DEMO),
    )


def downgrade() -> None:
    # Refuses rather than silently dropping provenance: DEMO observations and DEMO
    # sessions must be removed explicitly before a downgrade (test databases only).
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM trap_sessions WHERE origin <> 'FIELD') "
        "OR EXISTS (SELECT 1 FROM trap_images WHERE captured_at_source = 'DEMO_OBSERVATION') "
        "THEN RAISE EXCEPTION 'historical DEMO data exists; downgrade refused'; "
        "END IF; END $$"
    )
    op.drop_index("uq_trap_images_demo_observation", table_name="trap_images")
    op.drop_index("uq_trap_images_trap_session_id_sha256", table_name="trap_images")
    op.create_unique_constraint(
        op.f("uq_trap_images_trap_session_id_sha256"), "trap_images", ["trap_session_id", "sha256"]
    )
    op.drop_constraint(op.f("ck_trap_images_captured_at_source"), "trap_images", type_="check")
    op.create_check_constraint(
        op.f("ck_trap_images_captured_at_source"),
        "trap_images",
        "captured_at_source IN ('CLIENT', 'UPLOAD_TIME')",
    )
    op.drop_constraint(
        op.f("ck_trap_sessions_demo_historical_closed"), "trap_sessions", type_="check"
    )
    op.drop_constraint(op.f("ck_trap_sessions_origin"), "trap_sessions", type_="check")
    op.drop_column("trap_sessions", "origin")
