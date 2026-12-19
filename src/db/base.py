"""Declarative base and shared metadata for every ORM model.

Constraint names are deterministic so Alembic migrations can alter or drop them
later. Names stay below PostgreSQL's 63-character identifier limit for typical
table names; declare CHECK constraints with a short explicit ``name``.
"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION: dict[str, str] = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
}


class Base(DeclarativeBase):
    """Declarative base of every AgriGuard ORM model."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
