"""baseline: empty starting point of the AgriGuard schema history.

Creates no tables. Business tables are added by later revisions after the
Database & API Design task.

Revision ID: b78b5f088d47
Revises:
Create Date: 2026-12-18 22:51:19.548860
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "b78b5f088d47"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
