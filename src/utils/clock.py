"""Injectable UTC clock (tests pass a fixed clock instead of patching ``datetime``)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """Current time, timezone-aware UTC (AGENTS §6)."""
    return datetime.now(UTC)
