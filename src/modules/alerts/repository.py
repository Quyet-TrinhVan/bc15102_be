"""Alert queries (no commits)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    Alert,
    AlertEvent,
    Attachment,
    Detection,
    Farm,
    Journal,
    Plot,
    Station,
    TrapImage,
    TrapSession,
)
from src.db.models.enums import AlertStatus, RiskLevel
from src.modules.common import OBSERVATION_STATUSES


@dataclass(frozen=True, slots=True)
class AlertQuery:
    farm_id: int | None = None
    plot_id: int | None = None
    station_id: int | None = None
    level: RiskLevel | None = None
    status: AlertStatus | None = None
    open_only: bool = False
    assignee_id: str | None = None
    start: datetime | None = None  # created_at, inclusive
    end: datetime | None = None  # created_at, exclusive


@dataclass(frozen=True, slots=True)
class AlertContext:
    alert: Alert
    station: Station
    farm_name: str
    plot_name: str


class AlertRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add(self, *rows: object) -> None:
        self.session.add_all(rows)

    async def flush(self) -> None:
        await self.session.flush()

    # ------------------------------------------------------------------ engine
    async def lock_station(self, station_id: int) -> Station | None:
        """Row lock serializing alert evaluation (and trap session changes) per station."""
        query = select(Station).where(Station.id == station_id).with_for_update()
        return await self.session.scalar(query)

    async def trap_session(self, session_id: int) -> TrapSession | None:
        return await self.session.get(TrapSession, session_id)

    async def latest_observation_id(self, station_id: int) -> int | None:
        """Detection id of the station's latest observation (``captured_at``, image id)."""
        query = (
            select(Detection.id)
            .join(TrapImage, TrapImage.id == Detection.trap_image_id)
            .where(
                TrapImage.station_id == station_id,
                Detection.verification_status.in_(OBSERVATION_STATUSES),
            )
            .order_by(TrapImage.captured_at.desc(), TrapImage.id.desc())
            .limit(1)
        )
        value = await self.session.scalar(query)
        return None if value is None else int(value)

    async def open_alert_for_station(self, station_id: int) -> Alert | None:
        query = (
            select(Alert)
            .where(Alert.station_id == station_id, Alert.status != AlertStatus.RESOLVED)
            .order_by(Alert.created_at.desc(), Alert.id.desc())
            .limit(1)
        )
        return await self.session.scalar(query)

    async def alert_for_detection(self, detection_id: int) -> Alert | None:
        return await self.session.scalar(select(Alert).where(Alert.detection_id == detection_id))

    async def plot_name(self, plot_id: int) -> str:
        return str(await self.session.scalar(select(Plot.name).where(Plot.id == plot_id)) or "")

    # ------------------------------------------------------------------ reads
    async def get(self, alert_id: int, *, for_update: bool = False) -> Alert | None:
        query = select(Alert).where(Alert.id == alert_id)
        if for_update:
            query = query.with_for_update()
        return await self.session.scalar(query)

    async def contexts(self, query: AlertQuery) -> list[AlertContext]:
        stmt = (
            select(Alert, Station, Farm.name, Plot.name)
            .join(Station, Station.id == Alert.station_id)
            .join(Farm, Farm.id == Station.farm_id)
            .join(Plot, Plot.id == Station.plot_id)
            .order_by(Alert.created_at.desc(), Alert.id.desc())
        )
        if query.farm_id is not None:
            stmt = stmt.where(Station.farm_id == query.farm_id)
        if query.plot_id is not None:
            stmt = stmt.where(Station.plot_id == query.plot_id)
        if query.station_id is not None:
            stmt = stmt.where(Alert.station_id == query.station_id)
        if query.level is not None:
            stmt = stmt.where(Alert.level == query.level)
        if query.status is not None:
            stmt = stmt.where(Alert.status == query.status)
        if query.open_only:
            stmt = stmt.where(Alert.status != AlertStatus.RESOLVED)
        if query.assignee_id is not None:
            stmt = stmt.where(Alert.assignee_id == query.assignee_id)
        if query.start is not None:
            stmt = stmt.where(Alert.created_at >= query.start)
        if query.end is not None:
            stmt = stmt.where(Alert.created_at < query.end)
        rows = await self.session.execute(stmt)
        return [AlertContext(a, s, farm, plot) for a, s, farm, plot in rows.all()]

    async def counts(self, farm_id: int | None) -> list[tuple[AlertStatus, RiskLevel, int]]:
        stmt = (
            select(Alert.status, Alert.level, func.count(Alert.id))
            .join(Station, Station.id == Alert.station_id)
            .group_by(Alert.status, Alert.level)
        )
        if farm_id is not None:
            stmt = stmt.where(Station.farm_id == farm_id)
        rows = await self.session.execute(stmt)
        return [(AlertStatus(s), RiskLevel(lv), int(n)) for s, lv, n in rows.all()]

    async def events(self, alert_ids: Sequence[int]) -> dict[int, list[AlertEvent]]:
        result: dict[int, list[AlertEvent]] = defaultdict(list)
        if alert_ids:
            rows = await self.session.scalars(
                select(AlertEvent)
                .where(AlertEvent.alert_id.in_(alert_ids))
                .order_by(AlertEvent.created_at, AlertEvent.id)
            )
            for row in rows:
                result[row.alert_id].append(row)
        return result

    async def attachments(self, alert_ids: Sequence[int]) -> dict[int, list[Attachment]]:
        result: dict[int, list[Attachment]] = defaultdict(list)
        if alert_ids:
            rows = await self.session.scalars(
                select(Attachment)
                .where(Attachment.alert_id.in_(alert_ids))
                .order_by(Attachment.created_at, Attachment.id)
            )
            for row in rows:
                if row.alert_id is not None:
                    result[row.alert_id].append(row)
        return result

    async def attachment_count(self, alert_id: int) -> int:
        query = select(func.count(Attachment.id)).where(Attachment.alert_id == alert_id)
        return int(await self.session.scalar(query) or 0)

    async def journal_ids(self, alert_ids: Sequence[int]) -> dict[int, list[int]]:
        result: dict[int, list[int]] = defaultdict(list)
        if alert_ids:
            rows = await self.session.execute(
                select(Journal.alert_id, Journal.id)
                .where(Journal.alert_id.in_(alert_ids))
                .order_by(Journal.performed_at, Journal.id)
            )
            for alert_id, journal_id in rows.all():
                if alert_id is not None:
                    result[int(alert_id)].append(int(journal_id))
        return result

    async def farm(self, farm_id: int) -> Farm | None:
        return await self.session.get(Farm, farm_id)

    async def plot(self, plot_id: int) -> Plot | None:
        return await self.session.get(Plot, plot_id)

    async def stations(self, station_ids: set[int]) -> dict[int, Station]:
        if not station_ids:
            return {}
        rows = await self.session.scalars(select(Station).where(Station.id.in_(station_ids)))
        return {row.id: row for row in rows}
