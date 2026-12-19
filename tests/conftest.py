"""Global fixtures. Real-service fixtures live next to the tests that use them."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from configs.logging_settings import shutdown_logging
from configs.settings import get_settings


@pytest.fixture(autouse=True)
def _isolate_global_state() -> Iterator[None]:
    """Each test starts without cached settings and leaves no Loguru sinks behind."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
    shutdown_logging()
