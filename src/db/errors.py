"""Helpers to classify database integrity errors by constraint name.

Services decide what a violated constraint means (409, 422...); unknown
constraint violations are re-raised and become a safe 500 (see
``configs.exceptions_handler``): an ``IntegrityError`` is never blanket-mapped.
"""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError


def constraint_name(exc: IntegrityError) -> str | None:
    """Name of the violated constraint reported by asyncpg, if any."""
    for candidate in (exc.orig, getattr(exc.orig, "__cause__", None)):
        name = getattr(candidate, "constraint_name", None)
        if isinstance(name, str):
            return name
    return None


FOREIGN_KEY_VIOLATION = "23503"
UNIQUE_VIOLATION = "23505"


def sqlstate(exc: IntegrityError) -> str | None:
    """PostgreSQL SQLSTATE of the violation (e.g. ``23503`` foreign key)."""
    for candidate in (exc.orig, getattr(exc.orig, "__cause__", None)):
        code = getattr(candidate, "sqlstate", None)
        if isinstance(code, str):
            return code
    return None
