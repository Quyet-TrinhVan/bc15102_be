"""Maintenance use cases (STA-11..13, BE-08 D02/E).

A maintenance record is a history entry written by a person. It never changes
the station's device status, battery, signal or ``lastSyncAt`` (those come only
from a device, OD-04): recording "battery replaced" does not claim a battery
level, and nothing is pushed to or acknowledged by an ESP32.
"""

from __future__ import annotations

from datetime import UTC, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import ErrorCode, NotFoundException
from src.core.security import CurrentUser
from src.db.models import MaintenanceRecord, Station
from src.db.models.enums import ActivityKind
from src.modules.common import field_invalid, new_activity
from src.modules.maintenance.schemas import MaintenanceRequest, MaintenanceResponse
from src.utils.clock import Clock, utc_now

CLOCK_SKEW = timedelta(minutes=5)
RESULT_LABELS = {"OK": "Hoàn tất", "NEEDS_FOLLOW_UP": "Cần theo dõi thêm"}


class MaintenanceService:
    def __init__(self, session: AsyncSession, *, clock: Clock = utc_now) -> None:
        self.session = session
        self._clock = clock

    async def _station(self, station_id: int) -> Station:
        station = await self.session.get(Station, station_id)
        if station is None:
            raise NotFoundException(ErrorCode.STATION_NOT_FOUND)
        return station

    async def list_for_station(self, station_id: int) -> list[MaintenanceResponse]:
        async with self.session.begin():
            await self._station(station_id)
            rows = await self.session.scalars(
                select(MaintenanceRecord)
                .where(MaintenanceRecord.station_id == station_id)
                .order_by(MaintenanceRecord.performed_at.desc(), MaintenanceRecord.id.desc())
            )
            return [MaintenanceResponse.from_model(row) for row in rows]

    async def create(
        self, user: CurrentUser, station_id: int, payload: MaintenanceRequest
    ) -> MaintenanceResponse:
        if payload.station_id is not None and payload.station_id != station_id:
            raise field_invalid(
                ErrorCode.VALIDATION_ERROR, "stationId", "Mã trạm không khớp với đường dẫn."
            )
        performed_at = payload.performed_at.astimezone(UTC)
        if performed_at > self._clock() + CLOCK_SKEW:
            raise field_invalid(
                ErrorCode.VALIDATION_ERROR, "performedAt", "Thời điểm không được ở tương lai."
            )
        async with self.session.begin():
            station = await self._station(station_id)
            row = MaintenanceRecord(
                station_id=station_id,
                type=payload.type,
                title=payload.title,
                description=payload.description,
                performed_at=performed_at,
                performed_by=payload.performed_by,
                result=payload.result,
            )
            self.session.add_all(
                [
                    row,
                    new_activity(
                        user,
                        ActivityKind.MAINTENANCE,
                        f"Bảo trì {station.code}: {payload.title}",
                        f"{payload.performed_by} — {RESULT_LABELS[payload.result.value]}.",
                        farm_id=station.farm_id,
                        station_id=station.id,
                        link=f"/stations/{station.id}?tab=maintenance",
                    ),
                ]
            )
            await self.session.flush()
            await self.session.refresh(row)
            return MaintenanceResponse.from_model(row)

    async def delete(self, user: CurrentUser, record_id: int) -> None:
        async with self.session.begin():
            row = await self.session.get(MaintenanceRecord, record_id, with_for_update=True)
            if row is None:
                raise NotFoundException(ErrorCode.MAINTENANCE_NOT_FOUND)
            station = await self._station(row.station_id)
            self.session.add(
                new_activity(
                    user,
                    ActivityKind.MAINTENANCE,
                    f"Xóa bản ghi bảo trì {station.code}: {row.title}",
                    farm_id=station.farm_id,
                    station_id=station.id,
                    link=f"/stations/{station.id}?tab=maintenance",
                )
            )
            await self.session.delete(row)
