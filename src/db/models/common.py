"""Column helpers shared by the business ORM models.

Conventions (see docs/architecture/DATABASE_DESIGN.md):

- Primary keys: ``BIGINT GENERATED ALWAYS AS IDENTITY``. The API exposes them as
  decimal strings because the frontend treats every ``id`` as an opaque string.
- Timestamps: ``TIMESTAMPTZ`` (UTC); ``created_at``/``updated_at`` default to
  ``now()`` on the server. ``updated_at`` is refreshed by the ORM on update.
- Enumerations: ``VARCHAR(32)`` + named ``CHECK`` constraint (non-native enum).
- Actor references (``*_by``, ``assignee_id``): demo account identifiers,
  ``VARCHAR(64)`` without a foreign key, because demo accounts live in
  configuration, not in the database (ADR-012). A future ``users`` table can
  adopt the same identifiers and add foreign keys in a migration.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, DateTime, Enum, Identity, String, func
from sqlalchemy.orm import Mapped, mapped_column

UTC_DATETIME = DateTime(timezone=True)
ACTOR_ID = String(64)
CODE = String(32)
NAME = String(200)

SHA256_PATTERN = "^[0-9a-f]{64}$"
CODE_PATTERN = "^[A-Z0-9][A-Z0-9._-]*$"
IMAGE_CONTENT_TYPES = ("image/jpeg", "image/png")


def enum_type(enum_cls: type[StrEnum], name: str) -> Enum:
    """``VARCHAR(32)`` + ``CHECK (col IN (...))`` named ``ck_<table>_<name>``."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        validate_strings=True,
        values_callable=lambda members: [member.value for member in members],
    )


def content_type_check(column: str) -> str:
    """SQL condition restricting an image MIME type to the supported formats."""
    allowed = ", ".join(f"'{value}'" for value in IMAGE_CONTENT_TYPES)
    return f"{column} IN ({allowed})"


class IdentityPk:
    """``id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY``."""

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True, sort_order=-100
    )


class CreatedAt:
    created_at: Mapped[datetime] = mapped_column(
        UTC_DATETIME, server_default=func.now(), sort_order=100
    )


class Timestamps(CreatedAt):
    updated_at: Mapped[datetime] = mapped_column(
        UTC_DATETIME, server_default=func.now(), onupdate=func.now(), sort_order=101
    )
