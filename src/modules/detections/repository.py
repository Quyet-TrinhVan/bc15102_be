"""Database access for trap images, detections and boxes (no commits)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Detection, DetectionBox, Station, TrapImage, TrapSession
from src.db.models.enums import CaptureTimeSource, VerificationStatus


@dataclass(frozen=True, slots=True)
class DetectionQuery:
    farm_id: int | None = None
    plot_id: int | None = None
    station_id: int | None = None
    trap_session_id: int | None = None
    verifications: Sequence[VerificationStatus] | None = None
    start: datetime | None = None
    end: datetime | None = None
    limit: int = 100


class DetectionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_station(self, station_id: int, *, for_update: bool = False) -> Station | None:
        query = select(Station).where(Station.id == station_id)
        if for_update:
            query = query.with_for_update()
        return await self.session.scalar(query)

    async def stations(self, station_ids: set[int]) -> dict[int, Station]:
        if not station_ids:
            return {}
        rows = await self.session.scalars(select(Station).where(Station.id.in_(station_ids)))
        return {row.id: row for row in rows}

    async def session_containing(self, station_id: int, moment: datetime) -> TrapSession | None:
        """The trap session of the station whose ``[started_at, ended_at)`` holds ``moment``."""
        return await self.session.scalar(
            select(TrapSession).where(
                TrapSession.station_id == station_id,
                TrapSession.started_at <= moment,
                or_(TrapSession.ended_at.is_(None), TrapSession.ended_at > moment),
            )
        )

    async def session_bounds(
        self, station_id: int, moment: datetime
    ) -> tuple[datetime | None, datetime | None]:
        """End of the latest session ended at or before ``moment`` and start of the
        first session started after it (call only when no session holds ``moment``)."""
        previous_end = await self.session.scalar(
            select(func.max(TrapSession.ended_at)).where(
                TrapSession.station_id == station_id, TrapSession.ended_at <= moment
            )
        )
        next_start = await self.session.scalar(
            select(func.min(TrapSession.started_at)).where(
                TrapSession.station_id == station_id, TrapSession.started_at > moment
            )
        )
        return previous_end, next_start

    async def session_codes_like(self, prefix: str) -> set[str]:
        rows = await self.session.scalars(
            select(TrapSession.code).where(TrapSession.code.like(f"{prefix}%"))
        )
        return set(rows)

    async def get_session(self, session_id: int) -> TrapSession | None:
        return await self.session.get(TrapSession, session_id)

    async def find_by_sha(
        self, trap_session_id: int, sha256: str
    ) -> tuple[TrapImage, Detection] | None:
        """Normal identity: the same photo once per trap session (DEMO rows excluded)."""
        row = (
            await self.session.execute(
                select(TrapImage, Detection)
                .join(Detection, Detection.trap_image_id == TrapImage.id)
                .where(
                    TrapImage.trap_session_id == trap_session_id,
                    TrapImage.sha256 == sha256,
                    TrapImage.captured_at_source != CaptureTimeSource.DEMO_OBSERVATION,
                )
            )
        ).first()
        return None if row is None else (row[0], row[1])

    async def find_demo_observation(
        self, station_id: int, moment: datetime, sha256: str
    ) -> tuple[TrapImage, Detection] | None:
        """DEMO identity: the same photo once per (station, observation moment)."""
        row = (
            await self.session.execute(
                select(TrapImage, Detection)
                .join(Detection, Detection.trap_image_id == TrapImage.id)
                .where(
                    TrapImage.station_id == station_id,
                    TrapImage.captured_at == moment,
                    TrapImage.sha256 == sha256,
                    TrapImage.captured_at_source == CaptureTimeSource.DEMO_OBSERVATION,
                )
            )
        ).first()
        return None if row is None else (row[0], row[1])

    async def get(
        self, detection_id: int, *, for_update: bool = False
    ) -> tuple[Detection, TrapImage] | None:
        query = (
            select(Detection, TrapImage)
            .join(TrapImage, TrapImage.id == Detection.trap_image_id)
            .where(Detection.id == detection_id)
        )
        if for_update:
            query = query.with_for_update(of=Detection)
        row = (await self.session.execute(query)).first()
        return None if row is None else (row[0], row[1])

    async def boxes(self, detection_ids: Sequence[int]) -> dict[int, list[DetectionBox]]:
        result: dict[int, list[DetectionBox]] = defaultdict(list)
        if not detection_ids:
            return result
        rows = await self.session.scalars(
            select(DetectionBox)
            .where(DetectionBox.detection_id.in_(detection_ids))
            .order_by(DetectionBox.detection_id, DetectionBox.id)
        )
        for box in rows:
            result[box.detection_id].append(box)
        return result

    async def list_detections(self, query: DetectionQuery) -> list[tuple[Detection, TrapImage]]:
        stmt = (
            select(Detection, TrapImage)
            .join(TrapImage, TrapImage.id == Detection.trap_image_id)
            .join(Station, Station.id == TrapImage.station_id)
            .order_by(TrapImage.captured_at.desc(), TrapImage.id.desc())
            .limit(query.limit)
        )
        if query.farm_id is not None:
            stmt = stmt.where(Station.farm_id == query.farm_id)
        if query.plot_id is not None:
            stmt = stmt.where(Station.plot_id == query.plot_id)
        if query.station_id is not None:
            stmt = stmt.where(TrapImage.station_id == query.station_id)
        if query.trap_session_id is not None:
            stmt = stmt.where(TrapImage.trap_session_id == query.trap_session_id)
        if query.verifications is not None:
            stmt = stmt.where(Detection.verification_status.in_(query.verifications))
        if query.start is not None:
            stmt = stmt.where(TrapImage.captured_at >= query.start)
        if query.end is not None:
            stmt = stmt.where(TrapImage.captured_at < query.end)
        return [(row[0], row[1]) for row in (await self.session.execute(stmt)).all()]

    async def station_images(
        self,
        station_id: int,
        *,
        trap_session_id: int | None,
        start: datetime | None,
        end: datetime | None,
        limit: int,
    ) -> list[tuple[TrapImage, Detection | None]]:
        stmt = (
            select(TrapImage, Detection)
            .outerjoin(Detection, Detection.trap_image_id == TrapImage.id)
            .where(TrapImage.station_id == station_id)
            .order_by(TrapImage.captured_at.desc(), TrapImage.id.desc())
            .limit(limit)
        )
        if trap_session_id is not None:
            stmt = stmt.where(TrapImage.trap_session_id == trap_session_id)
        if start is not None:
            stmt = stmt.where(TrapImage.captured_at >= start)
        if end is not None:
            stmt = stmt.where(TrapImage.captured_at < end)
        return [(row[0], row[1]) for row in (await self.session.execute(stmt)).all()]

    async def add(self, *objects: Any) -> None:
        self.session.add_all(objects)
        await self.session.flush()

    async def delete_detection(self, detection: Detection, image: TrapImage) -> None:
        await self.session.execute(
            delete(DetectionBox).where(DetectionBox.detection_id == detection.id)
        )
        await self.session.delete(detection)
        await self.session.flush()
        await self.session.delete(image)
        await self.session.flush()
