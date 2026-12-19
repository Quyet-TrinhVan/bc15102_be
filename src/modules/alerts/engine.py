"""Alert engine (BE-08, D03/D04): raises or escalates an alert when a confirmed
observation crosses a configured threshold. docs/api/DETECTION_WORKFLOW.md §9.

Runs inside the detection confirmation transaction (``DetectionService.confirm``):
the verification, the alert, its history, the notification and the activity
commit or roll back together. Rules:

1. Only VERIFIED/ADJUSTED observations are evaluated (never PENDING/REJECTED); the
   count is the observation's ``verified_count`` (one trap photo, never a sum).
2. The station row is locked ``FOR UPDATE``: evaluations of one station run one
   after another, so concurrent confirmations cannot raise two alerts.
3. Only the *current* state raises alerts: the observation must belong to the
   station's ACTIVE trap session and be the station's latest observation
   (``captured_at``, image id). A late photo older than the latest observation,
   or one of a closed trap session, never raises or escalates an alert.
4. Level = highest configured threshold reached (``alert_thresholds``, validated;
   invalid/missing configuration → 503, no fallback). ``NORMAL`` or a level below
   ``app_settings.min_alert_level`` → no alert.
5. Episode: at most one open (not RESOLVED) alert per station. Without one, a new
   alert is created (event ``CREATED``). With one, a higher level escalates it in
   place (level, count, threshold snapshot, evidence; event ``UPDATED``); an equal
   or lower level changes nothing. A lower count never resolves an alert: only a
   person resolves it. After RESOLVED, the next qualifying observation opens a new
   episode.
6. ``UNIQUE (alerts.detection_id)`` + rule 5 + the confirmation's own idempotency
   (an identical retry is ``unchanged`` and never reaches the engine) mean a retry
   creates no duplicate alert or notification.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.security import CurrentUser
from src.db.models import Alert, AlertEvent, Detection, Journal, Station, TrapImage
from src.db.models.enums import (
    ActivityKind,
    AlertAction,
    AlertStatus,
    NotificationKind,
    RiskLevel,
    TrapSessionStatus,
)
from src.modules.alerts.repository import AlertRepository
from src.modules.common import (
    LOCAL_TZ,
    OBSERVATION_STATUSES,
    RISK_ORDER,
    level_for_count,
    system_activity,
)
from src.modules.notifications.service import NotificationService
from src.modules.settings.service import AlertConfig, SettingsService
from src.utils.clock import Clock, utc_now


@dataclass(frozen=True, slots=True)
class AlertOutcome:
    alert: Alert
    created: bool  # False: an open alert was escalated


def alert_title(level: RiskLevel, station_code: str, count: int) -> str:
    """Same wording as the frontend ``alertTitle``."""
    if level is RiskLevel.CRITICAL:
        return f"Mật độ rầy vượt ngưỡng cao tại {station_code} ({count} con/bẫy)"
    if level is RiskLevel.WARNING:
        return f"Mật độ rầy tăng rõ tại {station_code} ({count} con/bẫy)"
    return f"Cần theo dõi mật độ rầy tại {station_code} ({count} con/bẫy)"


def alert_message(
    level: RiskLevel, label: str, station_name: str, plot_name: str, count: int, range_label: str
) -> str:
    """Same wording as the frontend ``alertMessage``: inspection guidance only, never
    a pesticide name, dose or spraying instruction."""
    base = (
        f"{station_name} ({plot_name}) ghi nhận {count} con rầy chổng cánh trên tấm bẫy hiện tại, "
        f'thuộc ngưỡng "{label}" ({range_label}).'
    )
    if level is RiskLevel.CRITICAL:
        tail = (
            " Đề nghị ưu tiên kiểm tra thực địa, xác minh mật độ trên lộc non và tham vấn cán bộ "
            "bảo vệ thực vật trước khi quyết định biện pháp xử lý."
        )
    elif level is RiskLevel.WARNING:
        tail = " Đề nghị kiểm tra thực địa và xác minh kết quả nhận diện."
    else:
        tail = " Đề nghị theo dõi sát diễn biến trong các lần chụp tiếp theo."
    return base + tail


def alert_link(alert_id: int) -> str:
    return f"/alerts/{alert_id}"


class AlertEngine:
    def __init__(self, session: AsyncSession, *, clock: Clock = utc_now) -> None:
        self.session = session
        self.repo = AlertRepository(session)
        self.settings = SettingsService(session, clock=clock)
        self.notifications = NotificationService(session)
        self._clock = clock

    async def evaluate(
        self, user: CurrentUser, detection: Detection, image: TrapImage
    ) -> AlertOutcome | None:
        """Raise/escalate the station's alert for a just-confirmed observation
        (caller's transaction; the detection row is already updated and locked)."""
        if detection.verification_status not in OBSERVATION_STATUSES:
            return None
        count = detection.verified_count
        if count is None:
            return None
        station = await self.repo.lock_station(image.station_id)
        if station is None:
            return None
        await self.repo.flush()  # the confirmation is visible to the queries below
        trap = await self.repo.trap_session(image.trap_session_id)
        if trap is None or trap.status is not TrapSessionStatus.ACTIVE:
            return None  # historical trap sheet: not the current state
        if await self.repo.latest_observation_id(station.id) != detection.id:
            return None  # late arrival: an observation captured later exists
        config = await self.settings.alert_config()
        level = level_for_count(count, config.levels)
        if level is RiskLevel.NORMAL or RISK_ORDER.index(level) < RISK_ORDER.index(
            config.min_alert_level
        ):
            return None
        current = await self.repo.open_alert_for_station(station.id)
        if current is None:
            alert = await self._create(user, station, detection, image, level, count, config)
            return AlertOutcome(alert, created=True)
        if RISK_ORDER.index(level) > RISK_ORDER.index(current.level):
            await self._escalate(user, station, current, detection, image, level, count, config)
            return AlertOutcome(current, created=False)
        return None

    async def _texts(
        self, station: Station, level: RiskLevel, count: int, config: AlertConfig
    ) -> tuple[str, str]:
        label = config.threshold(level).label
        plot_name = await self.repo.plot_name(station.plot_id)
        title = alert_title(level, station.code, count)
        message = alert_message(
            level, label, station.name, plot_name, count, config.range_label(level)
        )
        return title, message

    async def _create(
        self,
        user: CurrentUser,
        station: Station,
        detection: Detection,
        image: TrapImage,
        level: RiskLevel,
        count: int,
        config: AlertConfig,
    ) -> Alert:
        title, message = await self._texts(station, level, count, config)
        now = self._clock()
        alert = Alert(
            code=f"TMP-{detection.id}",
            level=level,
            title=title,
            message=message,
            station_id=station.id,
            trap_session_id=image.trap_session_id,
            detection_id=detection.id,
            pest_count=count,
            threshold_min_count=config.threshold(level).min_count,
            threshold_label=config.range_label(level),
            status=AlertStatus.NEW,
        )
        self.repo.add(alert)
        await self.repo.flush()
        alert.code = f"CB-{now.astimezone(LOCAL_TZ):%Y}-{alert.id:04d}"
        label = config.threshold(level).label
        self.repo.add(
            AlertEvent(
                alert_id=alert.id,
                action=AlertAction.CREATED,
                to_status=AlertStatus.NEW,
                actor_id=None,
                message=(
                    f"Hệ thống tạo cảnh báo tự động: {count} con/bẫy, mức {label} "
                    f"(ngưỡng {config.range_label(level)}), từ kết quả đã xác minh bởi "
                    f"{user.full_name}."
                ),
            ),
            system_activity(
                ActivityKind.ALERT,
                f"Phát sinh cảnh báo {alert.code}",
                title,
                farm_id=station.farm_id,
                station_id=station.id,
                link=alert_link(alert.id),
            ),
        )
        if config.notify_in_app:
            self.notifications.publish(
                NotificationKind.ALERT,
                f"{alert.code} — {label}",
                title,
                level=level,
                link=alert_link(alert.id),
            )
        await self.repo.flush()
        return alert

    async def _escalate(
        self,
        user: CurrentUser,
        station: Station,
        alert: Alert,
        detection: Detection,
        image: TrapImage,
        level: RiskLevel,
        count: int,
        config: AlertConfig,
    ) -> None:
        previous_level, previous_count = alert.level, alert.pest_count
        previous_label = config.threshold(previous_level).label
        label = config.threshold(level).label
        title, message = await self._texts(station, level, count, config)
        alert.level = level
        alert.pest_count = count
        alert.threshold_min_count = config.threshold(level).min_count
        alert.threshold_label = config.range_label(level)
        alert.title = title
        alert.message = message
        alert.detection_id = detection.id
        alert.trap_session_id = image.trap_session_id
        self.repo.add(
            AlertEvent(
                alert_id=alert.id,
                action=AlertAction.UPDATED,
                actor_id=None,
                message=(
                    f"Mức cảnh báo tăng: {previous_label} ({previous_count} con/bẫy) → {label} "
                    f"({count} con/bẫy), từ kết quả đã xác minh bởi {user.full_name}."
                ),
            ),
            system_activity(
                ActivityKind.ALERT,
                f"Cảnh báo {alert.code} tăng mức: {label}",
                title,
                farm_id=station.farm_id,
                station_id=station.id,
                link=alert_link(alert.id),
            ),
        )
        if config.notify_in_app:
            self.notifications.publish(
                NotificationKind.ALERT,
                f"{alert.code} — tăng mức {label}",
                title,
                level=level,
                link=alert_link(alert.id),
            )
        await self.repo.flush()

    async def link_journal(self, user: CurrentUser, alert_id: int, journal: Journal) -> None:
        """History entry ``JOURNAL_LINKED`` (caller's transaction)."""
        alert = await self.repo.get(alert_id, for_update=True)
        if alert is None:
            return
        alert.updated_at = self._clock()
        self.repo.add(
            AlertEvent(
                alert_id=alert_id,
                action=AlertAction.JOURNAL_LINKED,
                actor_id=user.id,
                message=f"Liên kết nhật ký {journal.code}: {journal.title}",
            )
        )
