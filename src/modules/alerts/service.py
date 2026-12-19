"""Alert management (ALT-01..08, BE-08): list, counts, detail, lifecycle.

Lifecycle (frontend ``ALERT_FLOW``): NEW → ACKNOWLEDGED → IN_PROGRESS → RESOLVED.
Forward moves may skip a step; going back is refused except reopening
RESOLVED → IN_PROGRESS (clears ``resolvedAt``/``resolutionNote``), and only
while the station has no other open alert (one open alert per station).
RESOLVED requires a resolution note. Every action writes one ``alert_events``
row and one activity, updates ``alerts.updated_at``; assignment and resolution
also publish a notification. Alerts are never deleted.

Lock order: station row, then alert row (same order as the alert engine), so a
lifecycle change and a concurrent escalation never deadlock.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import ConflictException, ErrorCode, NotFoundException
from src.core.security import CurrentUser
from src.db.models import Activity, Alert, AlertEvent, Station
from src.db.models.enums import ActivityKind, AlertAction, AlertStatus, NotificationKind, RiskLevel
from src.modules.alerts.detail_schemas import AlertDetailResponse
from src.modules.alerts.engine import alert_link
from src.modules.alerts.repository import AlertQuery, AlertRepository
from src.modules.alerts.schemas import (
    AlertCountsResponse,
    AlertResponse,
    AlertRowResponse,
    AlertStatusRequest,
)
from src.modules.alerts.views import AlertViews
from src.modules.attachments.service import MAX_ATTACHMENTS, AttachmentStore, attachment_row
from src.modules.common import LOCAL_TZ, RISK_ORDER, field_invalid, new_activity
from src.modules.detections.service import DetectionService
from src.modules.farms.schemas import FarmDetailResponse
from src.modules.images.service import ImageUrlService
from src.modules.journals.repository import JournalQuery
from src.modules.journals.service import JournalService
from src.modules.monitoring.schemas import MonitoringRecordResponse
from src.modules.monitoring.service import MonitoringFilter, MonitoringService
from src.modules.notifications.service import NotificationService
from src.modules.plots.schemas import PlotDetailResponse
from src.modules.stations.schemas import StationDetailResponse
from src.utils.clock import Clock, utc_now
from src.utils.text import matches_search

FLOW: tuple[AlertStatus, ...] = (
    AlertStatus.NEW,
    AlertStatus.ACKNOWLEDGED,
    AlertStatus.IN_PROGRESS,
    AlertStatus.RESOLVED,
)
STATUS_LABELS: dict[AlertStatus, str] = {
    AlertStatus.NEW: "Mới",
    AlertStatus.ACKNOWLEDGED: "Đã tiếp nhận",
    AlertStatus.IN_PROGRESS: "Đang xử lý",
    AlertStatus.RESOLVED: "Đã xử lý",
}
RECENT_BEFORE = timedelta(days=14)
RECENT_AFTER = timedelta(days=3)


def check_transition(current: AlertStatus, target: AlertStatus, note: str | None) -> None:
    """Raise 422 unless ``current → target`` is allowed (pure, unit-tested)."""
    reopening = current is AlertStatus.RESOLVED and target is AlertStatus.IN_PROGRESS
    if current is target or (FLOW.index(target) < FLOW.index(current) and not reopening):
        raise field_invalid(ErrorCode.INVALID_STATUS_TRANSITION, "status")
    if target is AlertStatus.RESOLVED and not (note and note.strip()):
        raise field_invalid(ErrorCode.RESOLUTION_NOTE_REQUIRED, "note")


def _not_found() -> NotFoundException:
    return NotFoundException(ErrorCode.ALERT_NOT_FOUND)


class AlertService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        images: ImageUrlService,
        detections: DetectionService,
        journals: JournalService,
        attachments: AttachmentStore | None = None,
        directory: Mapping[str, str] | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self.session = session
        self.repo = AlertRepository(session)
        self.views = AlertViews(session, images)
        self.notifications = NotificationService(session)
        self.monitoring = MonitoringService(session, images, clock=clock)
        self.detections = detections
        self.journals = journals
        self.store = attachments
        # Demo account id → display name (accounts live in configuration, ADR-012).
        self.directory: Mapping[str, str] = directory or {}
        self._clock = clock

    # ================================================================== reads
    async def list_alerts(self, query: AlertQuery, search: str | None) -> list[AlertRowResponse]:
        async with self.session.begin():
            contexts = await self.repo.contexts(query)
            stations = {c.station.id: c.station for c in contexts}
            responses = await self.views.responses([c.alert for c in contexts], stations)
        rows = [
            AlertRowResponse(
                **response.model_dump(),
                station_code=c.station.code,
                station_name=c.station.name,
                farm_name=c.farm_name,
                plot_name=c.plot_name,
                assignee_name=self.directory.get(c.alert.assignee_id or ""),
            )
            for c, response in zip(contexts, responses, strict=True)
        ]
        rows = [
            r
            for r in rows
            if matches_search(search, r.code, r.title, r.station_code, r.farm_name, r.assignee_name)
        ]
        # Open first; among open alerts higher level first; then newest first.
        rows.sort(key=lambda r: r.created_at, reverse=True)
        rows.sort(
            key=lambda r: (
                r.status is AlertStatus.RESOLVED,
                0 if r.status is AlertStatus.RESOLVED else -RISK_ORDER.index(r.level),
            )
        )
        return rows

    async def counts(self, farm_id: int | None) -> AlertCountsResponse:
        async with self.session.begin():
            grouped = await self.repo.counts(farm_id)
        by_status = dict.fromkeys(AlertStatus, 0)
        by_level = dict.fromkeys(RiskLevel, 0)
        for status, level, n in grouped:
            by_status[status] += n
            by_level[level] += n
        total = sum(by_status.values())
        return AlertCountsResponse(
            total=total,
            open=total - by_status[AlertStatus.RESOLVED],
            by_status=by_status,
            by_level=by_level,
        )

    async def get(self, alert_id: int) -> AlertDetailResponse:
        async with self.session.begin():
            alert = await self.repo.get(alert_id)
            if alert is None:
                raise _not_found()
            response = await self.views.response(alert)
            station = (await self.repo.stations({alert.station_id}))[alert.station_id]
            farm = await self.repo.farm(station.farm_id)
            plot = await self.repo.plot(station.plot_id)
            created_at = alert.created_at
            detection_id = alert.detection_id
        item = await self.detections.get(detection_id)
        journals = await self.journals.list_journals(JournalQuery(alert_id=alert_id), None)
        recent = await self.monitoring.records(
            MonitoringFilter(
                station_id=station.id,
                date_from=(created_at - RECENT_BEFORE).astimezone(LOCAL_TZ).date(),
                date_to=(created_at + RECENT_AFTER).astimezone(LOCAL_TZ).date(),
            )
        )
        return AlertDetailResponse(
            alert=response,
            station=StationDetailResponse.from_model(station),
            farm=FarmDetailResponse.from_model(farm) if farm else None,
            plot=PlotDetailResponse.from_model(plot) if plot else None,
            record=item.record,
            detection=item.detection,
            image=item.image,
            journals=journals,
            recent_records=[
                MonitoringRecordResponse.model_validate(r.model_dump()) for r in reversed(recent)
            ],
        )

    # ================================================================== lifecycle
    async def acknowledge(self, user: CurrentUser, alert_id: int) -> AlertResponse:
        async with self.session.begin():
            alert, station = await self._locked(alert_id)
            if alert.status is not AlertStatus.NEW:
                raise field_invalid(
                    ErrorCode.INVALID_STATUS_TRANSITION,
                    "status",
                    "Cảnh báo đã được tiếp nhận trước đó.",
                )
            await self._change_status(
                user,
                alert,
                station,
                AlertStatus.ACKNOWLEDGED,
                f"{user.full_name} đã tiếp nhận cảnh báo.",
            )
            return await self.views.response(alert)

    async def update_status(
        self, user: CurrentUser, alert_id: int, payload: AlertStatusRequest
    ) -> AlertResponse:
        async with self.session.begin():
            alert, station = await self._locked(alert_id)
            check_transition(alert.status, payload.status, payload.note)
            if alert.status is AlertStatus.RESOLVED:
                other = await self.repo.open_alert_for_station(station.id)
                if other is not None and other.id != alert.id:
                    raise field_invalid(
                        ErrorCode.INVALID_STATUS_TRANSITION,
                        "status",
                        f"Trạm đang có cảnh báo khác chưa xử lý ({other.code}); "
                        "không thể mở lại cảnh báo này.",
                    )
            await self._change_status(user, alert, station, payload.status, payload.note)
            return await self.views.response(alert)

    async def assign(self, user: CurrentUser, alert_id: int, assignee_id: str) -> AlertResponse:
        name = self.directory.get(assignee_id)
        if name is None:
            raise field_invalid(ErrorCode.INVALID_ASSIGNEE, "userId")
        async with self.session.begin():
            alert, station = await self._locked(alert_id)
            alert.assignee_id = assignee_id
            alert.updated_at = self._clock()
            self.repo.add(
                AlertEvent(
                    alert_id=alert.id,
                    action=AlertAction.ASSIGNED,
                    actor_id=user.id,
                    message=f"Giao cho {name} phụ trách.",
                ),
                self._activity(
                    user,
                    alert,
                    station,
                    f"{alert.code}: giao người phụ trách",
                    f"{name} phụ trách xử lý cảnh báo.",
                ),
            )
            self.notifications.publish(
                NotificationKind.ALERT,
                f"{alert.code} — giao xử lý",
                f"{name} được giao phụ trách: {alert.title}",
                level=alert.level,
                link=alert_link(alert.id),
            )
            await self.repo.flush()
            return await self.views.response(alert)

    async def add_note(self, user: CurrentUser, alert_id: int, note: str) -> AlertResponse:
        async with self.session.begin():
            alert, _station = await self._locked(alert_id)
            alert.updated_at = self._clock()
            self.repo.add(
                AlertEvent(
                    alert_id=alert.id, action=AlertAction.NOTE, actor_id=user.id, message=note
                )
            )
            await self.repo.flush()
            return await self.views.response(alert)

    async def add_attachment(
        self, user: CurrentUser, alert_id: int, data: bytes, file_name: str | None
    ) -> AlertResponse:
        if self.store is None:
            raise RuntimeError("attachment store not configured")
        store = self.store
        async with self.session.begin():
            if await self.repo.get(alert_id) is None:
                raise _not_found()
        stored = await store.store(data, file_name)
        committed = False
        try:
            async with self.session.begin():
                alert, station = await self._locked(alert_id)
                if await self.repo.attachment_count(alert_id) >= MAX_ATTACHMENTS:
                    raise ConflictException(
                        ErrorCode.ATTACHMENT_LIMIT_REACHED,
                        f"Tối đa {MAX_ATTACHMENTS} ảnh đính kèm cho mỗi cảnh báo.",
                    )
                alert.updated_at = self._clock()
                self.repo.add(
                    attachment_row(stored, user.id, alert_id=alert_id),
                    AlertEvent(
                        alert_id=alert.id,
                        action=AlertAction.ATTACHMENT,
                        actor_id=user.id,
                        message=f'Đính kèm ảnh "{stored.name}".',
                    ),
                )
                await self.repo.flush()
                result = await self.views.response(alert)
            committed = True
        finally:
            if not committed:
                await store.remove([(stored.bucket, stored.key)], reason="attachment not saved")
        return result

    # ================================================================== helpers
    async def _locked(self, alert_id: int) -> tuple[Alert, Station]:
        alert = await self.repo.get(alert_id)
        if alert is None:
            raise _not_found()
        station = await self.repo.lock_station(alert.station_id)
        locked = await self.repo.get(alert_id, for_update=True)
        assert station is not None and locked is not None  # FK RESTRICT, never deleted
        await self.session.refresh(locked)
        return locked, station

    async def _change_status(
        self,
        user: CurrentUser,
        alert: Alert,
        station: Station,
        target: AlertStatus,
        note: str | None,
    ) -> None:
        now = self._clock()
        previous = alert.status
        alert.status = target
        if target is AlertStatus.ACKNOWLEDGED:
            alert.acknowledged_at = now
        if target is AlertStatus.RESOLVED:
            alert.resolved_at = now
            alert.resolution_note = (note or "").strip()
        if previous is AlertStatus.RESOLVED:
            alert.resolved_at = None
            alert.resolution_note = None
        if alert.assignee_id is None and target is not AlertStatus.NEW:
            alert.assignee_id = user.id
        alert.updated_at = now
        message = (note or "").strip() or (
            f"Chuyển trạng thái: {STATUS_LABELS[previous]} → {STATUS_LABELS[target]}."
        )
        self.repo.add(
            AlertEvent(
                alert_id=alert.id,
                action=(
                    AlertAction.ACKNOWLEDGED
                    if target is AlertStatus.ACKNOWLEDGED
                    else AlertAction.STATUS_CHANGED
                ),
                from_status=previous,
                to_status=target,
                actor_id=user.id,
                message=message,
            ),
            self._activity(
                user, alert, station, f"{alert.code}: {STATUS_LABELS[target]}", alert.title
            ),
        )
        if target is AlertStatus.RESOLVED:
            self.notifications.publish(
                NotificationKind.ALERT,
                f"{alert.code} — đã xử lý",
                f"{user.full_name} đã đóng cảnh báo: {alert.title}",
                level=alert.level,
                link=alert_link(alert.id),
            )
        await self.repo.flush()
        # The account handling the alert has seen its notifications.
        await self.notifications.mark_link_read(user, alert_link(alert.id))

    @staticmethod
    def _activity(
        user: CurrentUser, alert: Alert, station: Station, title: str, description: str
    ) -> Activity:
        return new_activity(
            user,
            ActivityKind.ALERT,
            title,
            description,
            farm_id=station.farm_id,
            station_id=station.id,
            link=alert_link(alert.id),
        )
