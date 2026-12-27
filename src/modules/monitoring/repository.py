"""Monitoring queries (no commits). Observations are VERIFIED/ADJUSTED detections;
the previous trap count is computed with ``LAG`` over *all* observations of the
same trap session ordered by ``(captured_at, image id)`` before any filter, so a
date filter never changes ``newCount``."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    Activity,
    Alert,
    AlertThreshold,
    Detection,
    DetectionBox,
    Farm,
    Plot,
    Station,
    TrapImage,
    TrapSession,
)
from src.db.models.enums import (
    AlertStatus,
    BoxSource,
    CaptureTimeSource,
    RiskLevel,
    TrapSessionStatus,
    VerificationStatus,
)
from src.modules.common import OBSERVATION_STATUSES, THRESHOLD_LEVELS


@dataclass(frozen=True, slots=True)
class ObservationScope:
    farm_id: int | None = None
    plot_id: int | None = None
    station_ids: Sequence[int] | None = None
    trap_session_id: int | None = None
    detection_ids: Sequence[int] | None = None
    start: datetime | None = None  # inclusive, UTC
    end: datetime | None = None  # exclusive, UTC


@dataclass(frozen=True, slots=True)
class Observation:
    detection_id: int
    image_id: int
    station_id: int
    farm_id: int
    plot_id: int
    trap_session_id: int
    captured_at: datetime
    captured_at_source: CaptureTimeSource
    uploaded_at: datetime
    trap_count: int
    previous_count: int | None
    verification: VerificationStatus
    verified_at: datetime | None
    created_at: datetime
    station_code: str
    station_name: str
    plot_name: str
    session_code: str
    bucket: str
    object_key: str

    @property
    def new_count(self) -> int | None:
        """First observation of the session: its count (baseline); a decrease: unknown."""
        if self.previous_count is None:
            return self.trap_count
        if self.trap_count >= self.previous_count:
            return self.trap_count - self.previous_count
        return None


@dataclass(frozen=True, slots=True)
class ThresholdRow:
    level: RiskLevel
    min_count: int
    label: str
    description: str


def _station_filter[Q: Select[Any]](query: Q, scope: ObservationScope) -> Q:
    if scope.farm_id is not None:
        query = query.where(Station.farm_id == scope.farm_id)
    if scope.plot_id is not None:
        query = query.where(Station.plot_id == scope.plot_id)
    if scope.station_ids is not None:
        query = query.where(Station.id.in_(scope.station_ids))
    return query


class MonitoringRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------ observations
    async def observations(self, scope: ObservationScope) -> list[Observation]:
        """Observations in scope, newest first (``captured_at`` desc, image id desc)."""
        windowed = (
            select(
                Detection.id.label("detection_id"),
                TrapImage.id.label("image_id"),
                TrapImage.station_id.label("station_id"),
                TrapImage.trap_session_id.label("trap_session_id"),
                TrapImage.captured_at.label("captured_at"),
                TrapImage.captured_at_source.label("captured_at_source"),
                TrapImage.uploaded_at.label("uploaded_at"),
                TrapImage.bucket.label("bucket"),
                TrapImage.object_key.label("object_key"),
                Detection.verified_count.label("trap_count"),
                func.lag(Detection.verified_count)
                .over(
                    partition_by=TrapImage.trap_session_id,
                    order_by=(TrapImage.captured_at, TrapImage.id),
                )
                .label("previous_count"),
                Detection.verification_status.label("verification"),
                Detection.verified_at.label("verified_at"),
                Detection.created_at.label("created_at"),
            )
            .join(TrapImage, TrapImage.id == Detection.trap_image_id)
            .where(Detection.verification_status.in_(OBSERVATION_STATUSES))
            .subquery()
        )
        query = (
            select(
                windowed,
                Station.farm_id.label("farm_id"),
                Station.plot_id.label("plot_id"),
                Station.code.label("station_code"),
                Station.name.label("station_name"),
                Plot.name.label("plot_name"),
                TrapSession.code.label("session_code"),
            )
            .join(Station, Station.id == windowed.c.station_id)
            .join(Plot, Plot.id == Station.plot_id)
            .join(TrapSession, TrapSession.id == windowed.c.trap_session_id)
            .order_by(windowed.c.captured_at.desc(), windowed.c.image_id.desc())
        )
        if scope.farm_id is not None:
            query = query.where(Station.farm_id == scope.farm_id)
        if scope.plot_id is not None:
            query = query.where(Station.plot_id == scope.plot_id)
        if scope.station_ids is not None:
            query = query.where(windowed.c.station_id.in_(scope.station_ids))
        if scope.trap_session_id is not None:
            query = query.where(windowed.c.trap_session_id == scope.trap_session_id)
        if scope.detection_ids is not None:
            query = query.where(windowed.c.detection_id.in_(scope.detection_ids))
        if scope.start is not None:
            query = query.where(windowed.c.captured_at >= scope.start)
        if scope.end is not None:
            query = query.where(windowed.c.captured_at < scope.end)
        rows = (await self.session.execute(query)).all()
        return [
            Observation(
                detection_id=int(row.detection_id),
                image_id=int(row.image_id),
                station_id=int(row.station_id),
                farm_id=int(row.farm_id),
                plot_id=int(row.plot_id),
                trap_session_id=int(row.trap_session_id),
                captured_at=row.captured_at,
                captured_at_source=CaptureTimeSource(row.captured_at_source),
                uploaded_at=row.uploaded_at,
                trap_count=int(row.trap_count),
                previous_count=None if row.previous_count is None else int(row.previous_count),
                verification=VerificationStatus(row.verification),
                verified_at=row.verified_at,
                created_at=row.created_at,
                station_code=row.station_code,
                station_name=row.station_name,
                plot_name=row.plot_name,
                session_code=row.session_code,
                bucket=row.bucket,
                object_key=row.object_key,
            )
            for row in rows
        ]

    async def pending_count(self, scope: ObservationScope) -> int:
        """Unverified AI drafts in scope (reported apart from observations)."""
        query = (
            select(func.count(Detection.id))
            .join(TrapImage, TrapImage.id == Detection.trap_image_id)
            .join(Station, Station.id == TrapImage.station_id)
            .where(Detection.verification_status == VerificationStatus.PENDING)
        )
        query = _station_filter(query, scope)
        if scope.trap_session_id is not None:
            query = query.where(TrapImage.trap_session_id == scope.trap_session_id)
        if scope.start is not None:
            query = query.where(TrapImage.captured_at >= scope.start)
        if scope.end is not None:
            query = query.where(TrapImage.captured_at < scope.end)
        return int(await self.session.scalar(query) or 0)

    async def latest_counts_in_active_sessions(self, station_ids: Sequence[int]) -> dict[int, int]:
        """Trap count of the latest observation of each station's ACTIVE session.
        Stations without such an observation are absent (no data, not zero)."""
        if not station_ids:
            return {}
        query = (
            select(TrapImage.station_id, Detection.verified_count)
            .join(Detection, Detection.trap_image_id == TrapImage.id)
            .join(TrapSession, TrapSession.id == TrapImage.trap_session_id)
            .where(
                TrapImage.station_id.in_(station_ids),
                TrapSession.status == TrapSessionStatus.ACTIVE,
                Detection.verification_status.in_(OBSERVATION_STATUSES),
            )
            .order_by(TrapImage.station_id, TrapImage.captured_at.desc(), TrapImage.id.desc())
            .ext(distinct_on(TrapImage.station_id))
        )
        rows = await self.session.execute(query)
        return {
            int(station_id): int(count) for station_id, count in rows.all() if count is not None
        }

    async def latest_observation_ids(self, station_ids: Sequence[int]) -> dict[int, int]:
        """``station_id -> detection id`` of each station's latest observation (any
        trap session), one query (``DISTINCT ON``)."""
        if not station_ids:
            return {}
        query = (
            select(TrapImage.station_id, Detection.id)
            .join(Detection, Detection.trap_image_id == TrapImage.id)
            .where(
                TrapImage.station_id.in_(station_ids),
                Detection.verification_status.in_(OBSERVATION_STATUSES),
            )
            .order_by(TrapImage.station_id, TrapImage.captured_at.desc(), TrapImage.id.desc())
            .ext(distinct_on(TrapImage.station_id))
        )
        rows = await self.session.execute(query)
        return {int(station_id): int(detection_id) for station_id, detection_id in rows.all()}

    async def avg_confidences(self, detection_ids: Sequence[int]) -> dict[int, float]:
        """Mean confidence of the accepted MODEL boxes of each detection."""
        if not detection_ids:
            return {}
        rows = await self.session.execute(
            select(DetectionBox.detection_id, func.avg(DetectionBox.confidence))
            .where(
                DetectionBox.detection_id.in_(detection_ids),
                DetectionBox.source == BoxSource.MODEL,
                DetectionBox.rejected.is_(False),
            )
            .group_by(DetectionBox.detection_id)
        )
        return {int(det): float(avg or 0.0) for det, avg in rows.all()}

    async def session_stats(self, session_ids: Sequence[int]) -> dict[int, tuple[int, int]]:
        """``session_id -> (observation count, highest trap count)`` over the whole session."""
        if not session_ids:
            return {}
        rows = await self.session.execute(
            select(
                TrapImage.trap_session_id,
                func.count(Detection.id),
                func.max(Detection.verified_count),
            )
            .join(Detection, Detection.trap_image_id == TrapImage.id)
            .where(
                TrapImage.trap_session_id.in_(session_ids),
                Detection.verification_status.in_(OBSERVATION_STATUSES),
            )
            .group_by(TrapImage.trap_session_id)
        )
        return {int(sid): (int(count), int(peak or 0)) for sid, count, peak in rows.all()}

    # ------------------------------------------------------------------ master data
    async def stations(self, scope: ObservationScope) -> list[Station]:
        query = _station_filter(select(Station), scope).order_by(Station.code, Station.id)
        return list((await self.session.scalars(query)).all())

    async def farms(self, farm_id: int | None) -> list[Farm]:
        query = select(Farm).order_by(Farm.code)
        if farm_id is not None:
            query = query.where(Farm.id == farm_id)
        return list((await self.session.scalars(query)).all())

    async def plots(self, farm_id: int | None) -> list[Plot]:
        query = select(Plot).order_by(Plot.code, Plot.id)
        if farm_id is not None:
            query = query.where(Plot.farm_id == farm_id)
        return list((await self.session.scalars(query)).all())

    async def sessions(self, session_ids: Sequence[int]) -> list[TrapSession]:
        if not session_ids:
            return []
        query = select(TrapSession).where(TrapSession.id.in_(session_ids))
        return list((await self.session.scalars(query)).all())

    async def thresholds(self) -> list[ThresholdRow]:
        rows = await self.session.scalars(
            select(AlertThreshold)
            .where(AlertThreshold.level.in_(THRESHOLD_LEVELS))
            .order_by(AlertThreshold.min_count)
        )
        return [
            ThresholdRow(RiskLevel(row.level), int(row.min_count), row.label, row.description)
            for row in rows
        ]

    async def alert_counts(self, farm_id: int | None) -> tuple[int, int, int]:
        """``(open alerts, NEW alerts, stations with an open alert)``."""
        query = select(
            func.count(Alert.id).filter(Alert.status != AlertStatus.RESOLVED),
            func.count(Alert.id).filter(Alert.status == AlertStatus.NEW),
            func.count(func.distinct(Alert.station_id)).filter(
                Alert.status != AlertStatus.RESOLVED
            ),
        ).join(Station, Station.id == Alert.station_id)
        if farm_id is not None:
            query = query.where(Station.farm_id == farm_id)
        row = (await self.session.execute(query)).one()
        return int(row[0]), int(row[1]), int(row[2])

    async def activities(self, farm_id: int | None, limit: int) -> list[Activity]:
        query = select(Activity).order_by(Activity.created_at.desc(), Activity.id.desc())
        if farm_id is not None:
            # Like the frontend mock: entries without a farm are shown in every farm.
            query = query.where(or_(Activity.farm_id == farm_id, Activity.farm_id.is_(None)))
        return list((await self.session.scalars(query.limit(limit))).all())
