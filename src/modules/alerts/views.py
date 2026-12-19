"""Alert → API response mapping (batch loading of history, attachments and linked
journals; one query per relation, not per alert). Runs in the caller's transaction."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.ids import to_api_id
from src.db.models import Alert, Station
from src.modules.alerts.repository import AlertRepository
from src.modules.alerts.schemas import AlertHistoryEntryResponse, AlertResponse
from src.modules.attachments.service import attachment_response
from src.modules.images.service import ImageUrlService


class AlertViews:
    def __init__(self, session: AsyncSession, images: ImageUrlService) -> None:
        self.repo = AlertRepository(session)
        self.images = images

    async def responses(
        self, alerts: Sequence[Alert], stations: dict[int, Station] | None = None
    ) -> list[AlertResponse]:
        ids = [alert.id for alert in alerts]
        if stations is None:
            stations = await self.repo.stations({alert.station_id for alert in alerts})
        events = await self.repo.events(ids)
        attachments = await self.repo.attachments(ids)
        journals = await self.repo.journal_ids(ids)
        result: list[AlertResponse] = []
        for alert in alerts:
            station = stations[alert.station_id]
            result.append(
                AlertResponse(
                    id=to_api_id(alert.id),
                    code=alert.code,
                    level=alert.level,
                    title=alert.title,
                    message=alert.message,
                    station_id=to_api_id(alert.station_id),
                    farm_id=to_api_id(station.farm_id),
                    plot_id=to_api_id(station.plot_id),
                    trap_session_id=to_api_id(alert.trap_session_id),
                    record_id=to_api_id(alert.detection_id),
                    detection_id=to_api_id(alert.detection_id),
                    pest_count=alert.pest_count,
                    threshold_label=alert.threshold_label,
                    threshold_min_count=alert.threshold_min_count,
                    status=alert.status,
                    assignee_id=alert.assignee_id,
                    acknowledged_at=alert.acknowledged_at,
                    created_at=alert.created_at,
                    updated_at=alert.updated_at,
                    resolved_at=alert.resolved_at,
                    resolution_note=alert.resolution_note,
                    attachments=[
                        attachment_response(a, self.images) for a in attachments.get(alert.id, [])
                    ],
                    history=[
                        AlertHistoryEntryResponse(
                            id=to_api_id(e.id),
                            at=e.created_at,
                            by_user_id=e.actor_id,
                            action=e.action,
                            from_status=e.from_status,
                            to_status=e.to_status,
                            message=e.message,
                        )
                        for e in events.get(alert.id, [])
                    ],
                    journal_ids=[to_api_id(j) for j in journals.get(alert.id, [])],
                )
            )
        return result

    async def response(self, alert: Alert) -> AlertResponse:
        (result,) = await self.responses([alert])
        return result
