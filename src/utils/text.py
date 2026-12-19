"""Text helpers: list filters (same rules as the frontend ``matchesSearch``) and
display file names."""

from __future__ import annotations

import unicodedata
from pathlib import PurePosixPath, PureWindowsPath


def normalize_text(value: str) -> str:
    """Lowercase, trimmed, without Vietnamese diacritics (``đ`` → ``d``)."""
    decomposed = unicodedata.normalize("NFD", value)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.replace("đ", "d").replace("Đ", "D").lower().strip()


def matches_search(search: str | None, *fields: str | None) -> bool:
    """True when ``search`` is empty or is contained in one of ``fields``."""
    if search is None or not search.strip():
        return True
    query = normalize_text(search)
    return any(field and query in normalize_text(field) for field in fields)


def safe_file_name(name: str | None, default: str = "image") -> str:
    """Display name only (never a path): last path component, 255 characters."""
    base = PureWindowsPath(PurePosixPath(name or "").name).name.strip()
    cleaned = "".join(ch for ch in base if ch.isprintable())
    return (cleaned or default)[:255]
