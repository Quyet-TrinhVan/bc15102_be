"""Settings schemas (frontend ``AppSettings``, ``AlertThreshold``,
``NotificationSettings``, ``MonitoringScheduleSettings``).

Differences (documented in docs/api/FRONTEND_BACKEND_MAPPING.md):

- ``thresholdsDemoDefault`` (extra): ``true`` while a threshold is still marked
  ``DEMO_DEFAULT`` (demo values, not validated by an agronomist).
- ``updatedBy`` (extra): demo account id of the last change, ``null`` if seeded.
"""

from __future__ import annotations

import re
from datetime import datetime, time
from typing import Annotated

from pydantic import AfterValidator, Field, StringConstraints

from src.core.schemas import ApiSchema
from src.db.models.enums import CaptureFrequency, RiskLevel
from src.modules.stations.schemas import CaptureTimes

_HHMM = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def _hhmm(value: str) -> str:
    if not _HHMM.fullmatch(value):
        raise ValueError("time must be HH:mm (00:00-23:59)")
    return value


HHMM = Annotated[str, AfterValidator(_hhmm)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


def to_hhmm(value: time) -> str:
    return value.strftime("%H:%M")


class AlertThresholdItem(ApiSchema):
    """Frontend ``AlertThreshold`` (request and response)."""

    level: RiskLevel
    label: Label
    min_count: Annotated[int, Field(ge=0, le=100_000)]
    description: Annotated[str, StringConstraints(max_length=2000)] = ""


class NotificationSettingsSchema(ApiSchema):
    """Frontend ``NotificationSettings``. E-mail/SMS are stored preferences only:
    the demo never sends e-mail or SMS."""

    in_app: bool
    email_simulated: bool
    sms_simulated: bool
    min_alert_level: RiskLevel
    daily_digest: bool
    digest_time: HHMM


class MonitoringScheduleSchema(ApiSchema):
    """Frontend ``MonitoringScheduleSettings``: the global default schedule.
    Stored only: it is not pushed to any physical device."""

    default_capture_times: Annotated[CaptureTimes, Field(min_length=1)]
    default_frequency: CaptureFrequency
    trap_replacement_days: Annotated[int, Field(ge=1, le=365)]
    sync_reminder_hours: Annotated[int, Field(ge=1, le=720)]


class ThresholdsUpdateRequest(ApiSchema):
    thresholds: Annotated[list[AlertThresholdItem], Field(min_length=1, max_length=8)]


class AppSettingsResponse(ApiSchema):
    thresholds: list[AlertThresholdItem]
    thresholds_demo_default: bool
    notifications: NotificationSettingsSchema
    schedule: MonitoringScheduleSchema
    updated_at: datetime
    updated_by: str | None = None
    # Read-only server configuration (DEMO_HISTORICAL_OBSERVATIONS_ENABLED, BE-10A.1):
    # the detection form may record observations at a past moment. Not editable here;
    # the backend enforces it, the frontend only adapts its form.
    demo_historical_observations: bool = False
