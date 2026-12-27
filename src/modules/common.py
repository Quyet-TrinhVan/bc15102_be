"""Small helpers used by several business modules (no I/O)."""

from __future__ import annotations

from collections.abc import Iterable
from zoneinfo import ZoneInfo

from configs.exceptions import (
    ERROR_MESSAGES,
    BusinessValidationException,
    ConflictException,
    ErrorCode,
)
from src.core.security import CurrentUser
from src.db.models import Activity
from src.db.models.enums import ActivityKind, RiskLevel, VerificationStatus

# Display / calendar timezone of the demo (dates such as trap session codes).
LOCAL_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

# A monitoring observation is a detection confirmed by a person (BE-07, K02):
# PENDING drafts are not observations yet and REJECTED ones never are.
OBSERVATION_STATUSES: tuple[VerificationStatus, ...] = (
    VerificationStatus.VERIFIED,
    VerificationStatus.ADJUSTED,
)

# Marker in ``alert_thresholds.description`` of demo values (OD-05, BE-08 D03): the
# thresholds are demo defaults, not validated by an agronomist.
DEMO_DEFAULT_MARKER = "DEMO_DEFAULT"

# Severity order of every stored level. ``WARNING`` stays a valid stored value so alerts
# raised before the 3-level change keep displaying and sorting correctly.
RISK_ORDER: tuple[RiskLevel, ...] = (
    RiskLevel.NORMAL,
    RiskLevel.WATCH,
    RiskLevel.WARNING,
    RiskLevel.CRITICAL,
)

# Configurable alert levels (PO decision 27/12/2026: 3 levels). Thresholds, the alert
# engine and observation risk levels use only these; ``WARNING`` is never produced.
THRESHOLD_LEVELS: tuple[RiskLevel, ...] = (
    RiskLevel.NORMAL,
    RiskLevel.WATCH,
    RiskLevel.CRITICAL,
)

# Lowest levels a notification minimum may take (``NORMAL`` never raises an alert).
ALERT_LEVELS: tuple[RiskLevel, ...] = THRESHOLD_LEVELS[1:]


def level_for_count(count: int, thresholds: Iterable[tuple[RiskLevel, int]]) -> RiskLevel:
    """Highest level whose ``min_count`` is reached (frontend ``levelForCount``).

    Without configured thresholds every count is ``NORMAL``: no threshold is
    hard-coded in the backend (values come from ``alert_thresholds``).
    """
    reached = [(minimum, level) for level, minimum in thresholds if count >= minimum]
    if not reached:
        return RiskLevel.NORMAL
    return max(reached, key=lambda item: (item[0], RISK_ORDER.index(item[1])))[1]


def max_risk(levels: Iterable[RiskLevel]) -> RiskLevel:
    return max(levels, key=RISK_ORDER.index, default=RiskLevel.NORMAL)


def field_conflict(code: ErrorCode, field: str) -> ConflictException:
    """409 with a field error the frontend shows next to ``field``."""
    message = ERROR_MESSAGES[code]
    return ConflictException(
        code, details=[{"field": field, "location": "body", "code": code.value, "message": message}]
    )


def field_invalid(
    code: ErrorCode, field: str, message: str | None = None
) -> BusinessValidationException:
    """422 business rule violation attached to ``field``."""
    text = message or ERROR_MESSAGES[code]
    return BusinessValidationException(
        code,
        text,
        details=[{"field": field, "location": "body", "code": code.value, "message": text}],
    )


def new_activity(
    user: CurrentUser,
    kind: ActivityKind,
    title: str,
    description: str = "",
    *,
    farm_id: int | None = None,
    station_id: int | None = None,
    link: str | None = None,
) -> Activity:
    return Activity(
        kind=kind,
        title=title[:300],
        description=description,
        farm_id=farm_id,
        station_id=station_id,
        link=link,
        actor_id=user.id,
        actor_name=user.full_name,
    )


SYSTEM_ACTOR_NAME = "Hệ thống"


def system_activity(
    kind: ActivityKind,
    title: str,
    description: str = "",
    *,
    farm_id: int | None = None,
    station_id: int | None = None,
    link: str | None = None,
) -> Activity:
    """Activity written by the system itself (e.g. automatic alert generation)."""
    return Activity(
        kind=kind,
        title=title[:300],
        description=description,
        farm_id=farm_id,
        station_id=station_id,
        link=link,
        actor_id=None,
        actor_name=SYSTEM_ACTOR_NAME,
    )
