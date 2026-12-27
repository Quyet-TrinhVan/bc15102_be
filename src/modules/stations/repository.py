"""Database access for stations, station configurations and trap sessions.

No commits here: services own the transactions. Observation queries follow the
counting rules of docs/api/DETECTION_WORKFLOW.md §8 (BE-07: an observation is a
VERIFIED or ADJUSTED detection; its trap count is the verified count).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import delete, exists, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    Alert,
    AlertThreshold,
    AppSettings,
    Detection,
    Farm,
    Journal,
    MaintenanceRecord,
    Plot,
    Report,
    Station,
    StationConfig,
    TrapImage,
    TrapSession,
)
from src.db.models.enums import RiskLevel, TrapSessionOrigin, TrapSessionStatus
from src.modules.common import OBSERVATION_STATUSES, THRESHOLD_LEVELS

TRAP_COUNT = Detection.verified_count


class StationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------ stations
    async def list_stations(
        self, *, farm_id: int | None = None, plot_id: int | None = None
    ) -> Sequence[Station]:
        query = select(Station).order_by(Station.code, Station.id)
        if farm_id is not None:
            query = query.where(Station.farm_id == farm_id)
        if plot_id is not None:
            query = query.where(Station.plot_id == plot_id)
        return (await self.session.scalars(query)).all()

    async def get_station(self, station_id: int, *, for_update: bool = False) -> Station | None:
        query = select(Station).where(Station.id == station_id)
        if for_update:
            query = query.with_for_update()
        return await self.session.scalar(query)

    async def station_code_exists(self, code: str, *, exclude_id: int | None = None) -> bool:
        query = select(exists().where(Station.code == code))
        if exclude_id is not None:
            query = select(exists().where(Station.code == code, Station.id != exclude_id))
        return bool(await self.session.scalar(query))

    async def count_stations_in_plot(self, plot_id: int) -> int:
        query = select(func.count()).select_from(Station).where(Station.plot_id == plot_id)
        return int(await self.session.scalar(query) or 0)

    async def station_has_history(self, station_id: int) -> bool:
        """Images, alerts, journals, reports or maintenance reference the station."""
        checks = (
            exists().where(TrapImage.station_id == station_id),
            exists().where(Alert.station_id == station_id),
            exists().where(Journal.station_id == station_id),
            exists().where(Report.station_id == station_id),
            exists().where(MaintenanceRecord.station_id == station_id),
        )
        for check in checks:
            if await self.session.scalar(select(check)):
                return True
        return False

    async def delete_station(self, station: Station) -> None:
        await self.session.execute(delete(TrapSession).where(TrapSession.station_id == station.id))
        await self.session.delete(station)
        await self.session.flush()

    # ------------------------------------------------------------------ farms / plots
    async def get_farms(self, farm_ids: set[int]) -> dict[int, Farm]:
        if not farm_ids:
            return {}
        rows = await self.session.scalars(select(Farm).where(Farm.id.in_(farm_ids)))
        return {farm.id: farm for farm in rows}

    async def get_plots(self, plot_ids: set[int]) -> dict[int, Plot]:
        if not plot_ids:
            return {}
        rows = await self.session.scalars(select(Plot).where(Plot.id.in_(plot_ids)))
        return {plot.id: plot for plot in rows}

    async def get_plot_in_farm(self, plot_id: int, farm_id: int) -> Plot | None:
        return await self.session.scalar(
            select(Plot).where(Plot.id == plot_id, Plot.farm_id == farm_id)
        )

    async def farm_exists(self, farm_id: int) -> bool:
        return bool(await self.session.scalar(select(exists().where(Farm.id == farm_id))))

    # ------------------------------------------------------------------ configuration
    async def get_config(self, station_id: int) -> StationConfig | None:
        return await self.session.scalar(
            select(StationConfig).where(StationConfig.station_id == station_id)
        )

    async def device_code_taken(self, device_code: str, *, station_id: int | None) -> bool:
        if not device_code:
            return False
        condition = StationConfig.device_code == device_code
        if station_id is not None:
            condition = condition & (StationConfig.station_id != station_id)
        return bool(await self.session.scalar(select(exists().where(condition))))

    async def app_settings(self) -> AppSettings | None:
        return await self.session.scalar(select(AppSettings).where(AppSettings.id == 1))

    # ------------------------------------------------------------------ trap sessions
    async def active_sessions(self, station_ids: Sequence[int]) -> dict[int, TrapSession]:
        if not station_ids:
            return {}
        rows = await self.session.scalars(
            select(TrapSession).where(
                TrapSession.station_id.in_(station_ids),
                TrapSession.status == TrapSessionStatus.ACTIVE,
            )
        )
        return {row.station_id: row for row in rows}

    async def list_sessions(self, station_id: int) -> Sequence[TrapSession]:
        query = (
            select(TrapSession)
            .where(TrapSession.station_id == station_id)
            .order_by(TrapSession.started_at.desc(), TrapSession.id.desc())
        )
        return (await self.session.scalars(query)).all()

    async def get_session(self, session_id: int) -> TrapSession | None:
        return await self.session.scalar(select(TrapSession).where(TrapSession.id == session_id))

    async def latest_session_end(self, station_id: int) -> datetime | None:
        query = select(func.max(TrapSession.ended_at)).where(TrapSession.station_id == station_id)
        return await self.session.scalar(query)

    async def latest_session_start(self, station_id: int) -> datetime | None:
        query = select(func.max(TrapSession.started_at)).where(TrapSession.station_id == station_id)
        return await self.session.scalar(query)

    async def last_capture_in_session(self, session_id: int) -> datetime | None:
        query = select(func.max(TrapImage.captured_at)).where(
            TrapImage.trap_session_id == session_id
        )
        return await self.session.scalar(query)

    async def session_codes_like(self, prefix: str) -> set[str]:
        rows = await self.session.scalars(
            select(TrapSession.code).where(TrapSession.code.like(f"{prefix}%"))
        )
        return set(rows)

    async def session_ended_at(self, station_id: int, ended_at: datetime) -> TrapSession | None:
        """The FIELD session closed by a trap replacement at ``ended_at`` (a historical
        DEMO session ending there is never reopened: BE-10A.1)."""
        query = select(TrapSession).where(
            TrapSession.station_id == station_id,
            TrapSession.ended_at == ended_at,
            TrapSession.origin == TrapSessionOrigin.FIELD,
        )
        return await self.session.scalar(query)

    async def delete_session(self, session: TrapSession) -> None:
        await self.session.delete(session)
        await self.session.flush()

    async def close_session(self, session: TrapSession, ended_at: datetime) -> None:
        session.status = TrapSessionStatus.CLOSED
        session.ended_at = ended_at
        await self.session.flush()

    async def journal_ids_for_sessions(self, session_ids: Sequence[int]) -> dict[int, int]:
        if not session_ids:
            return {}
        rows = await self.session.execute(
            select(Journal.trap_session_id, Journal.id).where(
                Journal.trap_session_id.in_(session_ids)
            )
        )
        return {
            int(session_id): int(journal_id)
            for session_id, journal_id in rows.all()
            if session_id is not None
        }

    # ------------------------------------------------------------------ observations
    async def latest_counts_in_active_sessions(self, station_ids: Sequence[int]) -> dict[int, int]:
        """Trap count of the latest observation of each station's ACTIVE session."""
        if not station_ids:
            return {}
        query = (
            select(TrapImage.station_id, TRAP_COUNT)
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

    async def images_with_detections(
        self, image_ids: Sequence[int]
    ) -> dict[int, tuple[TrapImage, Detection | None]]:
        if not image_ids:
            return {}
        rows = await self.session.execute(
            select(TrapImage, Detection)
            .outerjoin(Detection, Detection.trap_image_id == TrapImage.id)
            .where(TrapImage.id.in_(image_ids))
        )
        return {image.id: (image, detection) for image, detection in rows.all()}

    async def last_captures(self, station_ids: Sequence[int]) -> dict[int, datetime]:
        if not station_ids:
            return {}
        rows = await self.session.execute(
            select(TrapImage.station_id, func.max(TrapImage.captured_at))
            .where(TrapImage.station_id.in_(station_ids))
            .group_by(TrapImage.station_id)
        )
        return {int(station_id): captured for station_id, captured in rows.all()}

    async def session_observation_stats(
        self, session_ids: Sequence[int]
    ) -> dict[int, tuple[int, int]]:
        """``session_id -> (observation count, highest trap count)``."""
        if not session_ids:
            return {}
        rows = await self.session.execute(
            select(TrapImage.trap_session_id, func.count(Detection.id), func.max(TRAP_COUNT))
            .join(Detection, Detection.trap_image_id == TrapImage.id)
            .where(
                TrapImage.trap_session_id.in_(session_ids),
                Detection.verification_status.in_(OBSERVATION_STATUSES),
            )
            .group_by(TrapImage.trap_session_id)
        )
        return {int(sid): (int(count), int(peak or 0)) for sid, count, peak in rows.all()}

    async def thresholds(self) -> list[tuple[RiskLevel, int]]:
        rows = await self.session.execute(
            select(AlertThreshold.level, AlertThreshold.min_count).where(
                AlertThreshold.level.in_(THRESHOLD_LEVELS)
            )
        )
        return [(RiskLevel(level), int(min_count)) for level, min_count in rows.all()]

    async def add(self, *objects: Any) -> None:
        self.session.add_all(objects)
        await self.session.flush()
