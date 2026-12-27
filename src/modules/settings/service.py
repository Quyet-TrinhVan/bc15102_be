"""Settings use cases (SET-01..04) and the validated alert configuration used by
the alert engine (BE-08, D02/D03).

- Thresholds live in ``alert_thresholds``: three levels NORMAL / WATCH / CRITICAL
  (DEMO_DEFAULT 0/5/7 seeded by ``scripts.seed_demo``; PO decision 27/12/2026);
  nothing is hard-coded here. A missing or invalid set is
  a clear error (``503 THRESHOLDS_NOT_CONFIGURED``), never a silent fallback.
- Changing thresholds never rewrites history: alerts keep the level and threshold
  snapshot taken when they were raised; observation risk levels are computed with
  the current thresholds when read; nothing is auto-resolved.
- The settings rows are global (single tenant demo): only ADMIN changes them (D02).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import time

from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import (
    BusinessValidationException,
    ErrorCode,
    ServiceUnavailableException,
)
from src.core.security import CurrentUser
from src.db.models import AlertThreshold, AppSettings
from src.db.models.enums import ActivityKind, RiskLevel
from src.modules.common import (
    ALERT_LEVELS,
    DEMO_DEFAULT_MARKER,
    RISK_ORDER,
    THRESHOLD_LEVELS,
    new_activity,
)
from src.modules.settings.repository import SettingsRepository
from src.modules.settings.schemas import (
    AlertThresholdItem,
    AppSettingsResponse,
    MonitoringScheduleSchema,
    NotificationSettingsSchema,
    ThresholdsUpdateRequest,
    to_hhmm,
)
from src.modules.stations.schemas import from_hhmm
from src.utils.clock import Clock, utc_now


@dataclass(frozen=True, slots=True)
class Threshold:
    level: RiskLevel
    min_count: int
    label: str


@dataclass(frozen=True, slots=True)
class AlertConfig:
    """Validated configuration read inside the caller's transaction."""

    thresholds: tuple[Threshold, ...]  # THRESHOLD_LEVELS order: NORMAL, WATCH, CRITICAL
    min_alert_level: RiskLevel
    notify_in_app: bool

    @property
    def levels(self) -> list[tuple[RiskLevel, int]]:
        return [(t.level, t.min_count) for t in self.thresholds]

    def threshold(self, level: RiskLevel) -> Threshold:
        return next(t for t in self.thresholds if t.level is level)

    def range_label(self, level: RiskLevel) -> str:
        """``"3–4 con/bẫy"`` / ``"≥ 7 con/bẫy"`` (frontend ``thresholdRangeLabel``)."""
        index = next(i for i, t in enumerate(self.thresholds) if t.level is level)
        current = self.thresholds[index].min_count
        if index + 1 >= len(self.thresholds):
            return f"≥ {current} con/bẫy"
        upper = self.thresholds[index + 1].min_count - 1
        return f"{current} con/bẫy" if upper <= current else f"{current}–{upper} con/bẫy"


def threshold_errors(items: Sequence[tuple[RiskLevel, int]]) -> list[str]:
    """Problems of a full threshold set (empty list = valid).

    Rules: exactly the three levels of ``THRESHOLD_LEVELS``, each once; ``NORMAL``
    starts at 0; values are non-negative and strictly increasing
    NORMAL < WATCH < CRITICAL.
    """
    errors: list[str] = []
    levels = [level for level, _ in items]
    if sorted(levels, key=RISK_ORDER.index) != list(THRESHOLD_LEVELS):
        errors.append("Cần đúng 3 mức: NORMAL, WATCH, CRITICAL (mỗi mức một lần).")
        return errors
    by_level = dict(items)
    if any(value < 0 for value in by_level.values()):
        errors.append("Ngưỡng không được âm.")
    if by_level[RiskLevel.NORMAL] != 0:
        errors.append('Mức "Bình thường" phải bắt đầu từ 0.')
    ordered = [by_level[level] for level in THRESHOLD_LEVELS]
    if any(later <= earlier for earlier, later in zip(ordered, ordered[1:], strict=False)):
        errors.append("Ngưỡng của mức sau phải lớn hơn mức trước.")
    return errors


def _configurable(rows: Sequence[AlertThreshold]) -> list[AlertThreshold]:
    """Rows of ``THRESHOLD_LEVELS`` only: a leftover ``WARNING`` row of a database
    seeded before the 3-level change is ignored (and removed by the next SET-02)."""
    return [row for row in rows if RiskLevel(row.level) in THRESHOLD_LEVELS]


def _invalid_thresholds(errors: Sequence[str]) -> BusinessValidationException:
    return BusinessValidationException(
        ErrorCode.INVALID_THRESHOLDS,
        details=[
            {"field": "thresholds", "location": "body", "code": "INVALID_THRESHOLDS", "message": e}
            for e in errors
        ],
    )


class SettingsService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        clock: Clock = utc_now,
        demo_historical_observations: bool = False,
    ) -> None:
        self.session = session
        self.repo = SettingsRepository(session)
        self._clock = clock
        self._demo_historical = demo_historical_observations

    # ------------------------------------------------------------------ in-transaction API
    async def alert_config(self) -> AlertConfig:
        """Validated thresholds + alert options, in the caller's transaction.

        Raises ``503 THRESHOLDS_NOT_CONFIGURED`` / ``SETTINGS_NOT_CONFIGURED``:
        the alert engine never guesses a threshold.
        """
        rows = _configurable(await self.repo.thresholds())
        items = [(RiskLevel(row.level), int(row.min_count)) for row in rows]
        if threshold_errors(items):
            raise ServiceUnavailableException(ErrorCode.THRESHOLDS_NOT_CONFIGURED)
        settings = await self.repo.app_settings()
        if settings is None:
            raise ServiceUnavailableException(ErrorCode.SETTINGS_NOT_CONFIGURED)
        by_level = {RiskLevel(row.level): row for row in rows}
        return AlertConfig(
            thresholds=tuple(
                Threshold(level, int(by_level[level].min_count), by_level[level].label)
                for level in THRESHOLD_LEVELS
            ),
            min_alert_level=RiskLevel(settings.min_alert_level),
            notify_in_app=settings.notify_in_app,
        )

    # ------------------------------------------------------------------ SET-01
    async def get(self) -> AppSettingsResponse:
        async with self.session.begin():
            return await self._response()

    # ------------------------------------------------------------------ SET-02
    async def update_thresholds(
        self, user: CurrentUser, payload: ThresholdsUpdateRequest
    ) -> AppSettingsResponse:
        """Replace the three thresholds atomically (all or nothing); a stored row of
        a level outside ``THRESHOLD_LEVELS`` (the former ``WARNING``) is removed."""
        items = payload.thresholds
        errors = threshold_errors([(item.level, item.min_count) for item in items])
        if errors:
            raise _invalid_thresholds(errors)
        now = self._clock()
        async with self.session.begin():
            settings = await self.repo.app_settings(for_update=True)
            if settings is None:
                raise ServiceUnavailableException(ErrorCode.SETTINGS_NOT_CONFIGURED)
            existing = {
                RiskLevel(row.level): row for row in await self.repo.thresholds(for_update=True)
            }
            for level, stale in existing.items():
                if level not in THRESHOLD_LEVELS:
                    await self.repo.delete(stale)
            for item in items:
                row = existing.get(item.level)
                if row is None:
                    row = AlertThreshold(level=item.level)
                    self.repo.add(row)
                row.label = item.label
                row.min_count = item.min_count
                row.description = item.description
                row.updated_by = user.id
                row.updated_at = now
            if settings.min_alert_level == RiskLevel.WARNING:
                # The former middle level no longer exists: the nearest stricter one.
                settings.min_alert_level = RiskLevel.CRITICAL
            settings.updated_by = user.id
            settings.updated_at = now
            ordered = sorted(items, key=lambda item: RISK_ORDER.index(item.level))
            self.repo.add(
                new_activity(
                    user,
                    ActivityKind.SYSTEM,
                    "Cập nhật ngưỡng cảnh báo",
                    " · ".join(f"{i.label} ≥ {i.min_count}" for i in ordered)
                    + ". Cảnh báo đã phát sinh giữ nguyên mức tại thời điểm phát sinh.",
                    link="/settings?tab=thresholds",
                )
            )
            await self.session.flush()
            return await self._response()

    # ------------------------------------------------------------------ SET-03
    async def update_notifications(
        self, user: CurrentUser, payload: NotificationSettingsSchema
    ) -> AppSettingsResponse:
        if payload.min_alert_level not in ALERT_LEVELS:
            raise BusinessValidationException(
                ErrorCode.VALIDATION_ERROR,
                details=[
                    {
                        "field": "minAlertLevel",
                        "location": "body",
                        "code": "INVALID_ALERT_LEVEL",
                        "message": "Mức tối thiểu phải là WATCH hoặc CRITICAL.",
                    }
                ],
            )
        async with self.session.begin():
            settings = await self._settings_for_update()
            settings.notify_in_app = payload.in_app
            settings.notify_email_simulated = payload.email_simulated
            settings.notify_sms_simulated = payload.sms_simulated
            settings.min_alert_level = payload.min_alert_level
            settings.daily_digest = payload.daily_digest
            settings.digest_time = time.fromisoformat(payload.digest_time)
            settings.updated_by = user.id
            settings.updated_at = self._clock()
            self.repo.add(
                new_activity(
                    user,
                    ActivityKind.SYSTEM,
                    "Cập nhật tùy chọn thông báo",
                    f"Mức tối thiểu phát sinh cảnh báo: {payload.min_alert_level.value}.",
                    link="/settings?tab=notifications",
                )
            )
            await self.session.flush()
            return await self._response()

    # ------------------------------------------------------------------ SET-04
    async def update_schedule(
        self, user: CurrentUser, payload: MonitoringScheduleSchema
    ) -> AppSettingsResponse:
        """Global default schedule. Station schedules are edited per station
        (STA-07, ``station:write``); nothing is sent to or acknowledged by a device."""
        async with self.session.begin():
            settings = await self._settings_for_update()
            settings.default_capture_times = from_hhmm(payload.default_capture_times)
            settings.default_capture_frequency = payload.default_frequency
            settings.trap_replacement_days = payload.trap_replacement_days
            settings.sync_reminder_hours = payload.sync_reminder_hours
            settings.updated_by = user.id
            settings.updated_at = self._clock()
            self.repo.add(
                new_activity(
                    user,
                    ActivityKind.SYSTEM,
                    "Cập nhật lịch giám sát mặc định",
                    "Giờ chụp: " + ", ".join(payload.default_capture_times) + ".",
                    link="/settings?tab=schedule",
                )
            )
            await self.session.flush()
            return await self._response()

    # ------------------------------------------------------------------ helpers
    async def _settings_for_update(self) -> AppSettings:
        settings = await self.repo.app_settings(for_update=True)
        if settings is None:
            raise ServiceUnavailableException(ErrorCode.SETTINGS_NOT_CONFIGURED)
        return settings

    async def _response(self) -> AppSettingsResponse:
        rows = _configurable(await self.repo.thresholds())
        if not rows:
            raise ServiceUnavailableException(ErrorCode.THRESHOLDS_NOT_CONFIGURED)
        settings = await self.repo.app_settings()
        if settings is None:
            raise ServiceUnavailableException(ErrorCode.SETTINGS_NOT_CONFIGURED)
        ordered = sorted(rows, key=lambda row: RISK_ORDER.index(RiskLevel(row.level)))
        return AppSettingsResponse(
            thresholds=[
                AlertThresholdItem(
                    level=row.level,
                    label=row.label,
                    min_count=row.min_count,
                    description=row.description,
                )
                for row in ordered
            ],
            thresholds_demo_default=any(DEMO_DEFAULT_MARKER in row.description for row in rows),
            notifications=NotificationSettingsSchema(
                in_app=settings.notify_in_app,
                email_simulated=settings.notify_email_simulated,
                sms_simulated=settings.notify_sms_simulated,
                min_alert_level=settings.min_alert_level,
                daily_digest=settings.daily_digest,
                digest_time=to_hhmm(settings.digest_time),
            ),
            schedule=MonitoringScheduleSchema(
                default_capture_times=[to_hhmm(t) for t in sorted(settings.default_capture_times)],
                default_frequency=settings.default_capture_frequency,
                trap_replacement_days=settings.trap_replacement_days,
                sync_reminder_hours=settings.sync_reminder_hours,
            ),
            updated_at=max([settings.updated_at, *(row.updated_at for row in rows)]),
            updated_by=settings.updated_by,
            demo_historical_observations=self._demo_historical,
        )
