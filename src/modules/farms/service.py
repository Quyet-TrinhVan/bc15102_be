"""Regions and farms (REG-01, FARM-01..06).

- Regions are reference data in PostgreSQL (OD-08), created by the explicit
  demo seed command; the API never creates a region implicitly.
- A farm can be deleted only without stations, journals or reports; its plots
  (which then have no stations) are deleted with it, like the frontend mock.
  Foreign keys (``RESTRICT``) enforce the rule under concurrency.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import AppException, ConflictException, ErrorCode, NotFoundException
from src.core.security import CurrentUser
from src.db.errors import FOREIGN_KEY_VIOLATION, constraint_name, sqlstate
from src.db.models import Farm
from src.db.models.enums import ActivityKind, FarmStatus
from src.modules.common import field_conflict, field_invalid, new_activity
from src.modules.farms.repository import FarmRepository
from src.modules.farms.schemas import (
    FarmCreateRequest,
    FarmDetailResponse,
    FarmSummaryResponse,
    FarmUpdateRequest,
    RegionResponse,
)
from src.modules.stations.service import StationService
from src.utils.text import matches_search

ILLUSTRATIONS = ("illustration:orchard-1", "illustration:orchard-2", "illustration:orchard-3")


def _translate(exc: IntegrityError) -> AppException | None:
    name = constraint_name(exc)
    if name == "uq_farms_code":
        return field_conflict(ErrorCode.FARM_CODE_EXISTS, "code")
    if name == "fk_farms_region_id_regions":
        return field_invalid(ErrorCode.REGION_NOT_FOUND, "regionId")
    if sqlstate(exc) == FOREIGN_KEY_VIOLATION:
        return ConflictException(ErrorCode.FARM_IN_USE)
    return None


def _not_found() -> NotFoundException:
    return NotFoundException(ErrorCode.FARM_NOT_FOUND)


class FarmService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = FarmRepository(session)
        self.stations = StationService(session)

    # ------------------------------------------------------------------ reads
    async def list_regions(self) -> list[RegionResponse]:
        return [RegionResponse.from_model(region) for region in await self.repo.list_regions()]

    async def list_farms(
        self, *, search: str | None = None, status: FarmStatus | None = None
    ) -> list[FarmSummaryResponse]:
        farms = [
            farm
            for farm in await self.repo.list_farms(status)
            if matches_search(search, farm.name, farm.code, farm.address, farm.owner_name)
        ]
        return await self._summaries(farms)

    async def get(self, farm_id: int) -> FarmSummaryResponse:
        farm = await self.repo.get_farm(farm_id)
        if farm is None:
            raise _not_found()
        (summary,) = await self._summaries([farm])
        return summary

    # ------------------------------------------------------------------ writes
    async def create(self, payload: FarmCreateRequest, user: CurrentUser) -> FarmDetailResponse:
        async with self._transaction():
            region_id = await self._region_for(payload.region_id)
            if await self.repo.code_taken(payload.code, exclude_id=None):
                raise field_conflict(ErrorCode.FARM_CODE_EXISTS, "code")
            count = await self.repo.count_farms()
            farm = Farm(region_id=region_id, image_ref=ILLUSTRATIONS[count % len(ILLUSTRATIONS)])
            self._apply(farm, payload)
            await self.repo.add(farm)
            await self.repo.add(
                new_activity(
                    user,
                    ActivityKind.SYSTEM,
                    f"Thêm vườn {farm.name}",
                    f"Mã vườn {farm.code}, diện tích {farm.area_ha:g} ha.",
                    farm_id=farm.id,
                    link=f"/farms/{farm.id}",
                )
            )
            await self.session.refresh(farm)
            result = FarmDetailResponse.from_model(farm)
        return result

    async def update(self, farm_id: int, payload: FarmUpdateRequest) -> FarmDetailResponse:
        async with self._transaction():
            farm = await self.repo.get_farm(farm_id, for_update=True)
            if farm is None:
                raise _not_found()
            if payload.region_id is not None:
                farm.region_id = await self._region_for(payload.region_id)
            if await self.repo.code_taken(payload.code, exclude_id=farm_id):
                raise field_conflict(ErrorCode.FARM_CODE_EXISTS, "code")
            self._apply(farm, payload)
            await self.session.flush()
            await self.session.refresh(farm)
            result = FarmDetailResponse.from_model(farm)
        return result

    async def update_image(self, farm_id: int, image_ref: str) -> FarmDetailResponse:
        async with self._transaction():
            farm = await self.repo.get_farm(farm_id, for_update=True)
            if farm is None:
                raise _not_found()
            farm.image_ref = image_ref
            await self.session.flush()
            await self.session.refresh(farm)
            result = FarmDetailResponse.from_model(farm)
        return result

    async def delete(self, farm_id: int) -> None:
        async with self._transaction():
            farm = await self.repo.get_farm(farm_id, for_update=True)
            if farm is None:
                raise _not_found()
            if await self.repo.in_use(farm_id):
                raise ConflictException(
                    ErrorCode.FARM_IN_USE,
                    "Vườn đang có trạm giám sát hoặc dữ liệu giám sát. "
                    "Hãy gỡ các trạm trước khi xóa vườn.",
                )
            await self.repo.delete_farm_with_plots(farm)

    # ------------------------------------------------------------------ helpers
    @asynccontextmanager
    async def _transaction(self) -> AsyncGenerator[None]:
        try:
            async with self.session.begin():
                yield
        except IntegrityError as exc:
            translated = _translate(exc)
            if translated is None:
                raise
            raise translated from exc

    async def _summaries(self, farms: list[Farm]) -> list[FarmSummaryResponse]:
        ids = [farm.id for farm in farms]
        if not ids:
            return []
        plot_counts = await self.repo.plot_counts(ids)
        open_alerts = await self.repo.open_alert_counts(ids)
        stats = await self.stations.farm_stats(ids)
        return [
            FarmSummaryResponse(
                farm=FarmDetailResponse.from_model(farm),
                plot_count=plot_counts.get(farm.id, 0),
                station_count=stats[farm.id].station_count,
                risk_level=stats[farm.id].risk_level,
                open_alerts=open_alerts.get(farm.id, 0),
                latest_total_count=stats[farm.id].latest_total_count,
            )
            for farm in farms
        ]

    async def _region_for(self, region_id: int | None) -> int:
        """Requested region, or the only region when none is given (OD-08)."""
        if region_id is not None:
            if not await self.repo.region_exists(region_id):
                raise field_invalid(ErrorCode.REGION_NOT_FOUND, "regionId")
            return region_id
        ids = await self.repo.region_ids(limit=2)
        if len(ids) != 1:
            raise field_invalid(ErrorCode.REGION_REQUIRED, "regionId")
        return ids[0]

    @staticmethod
    def _apply(farm: Farm, payload: FarmCreateRequest) -> None:
        farm.code = payload.code
        farm.name = payload.name
        farm.address = payload.address
        farm.province = payload.province
        farm.area_ha = payload.area_ha
        farm.crop = payload.crop
        farm.varieties = [v for v in payload.varieties if v]
        farm.owner_name = payload.owner_name
        farm.owner_phone = payload.owner_phone
        farm.status = payload.status
        farm.description = payload.description
        farm.latitude = payload.lat
        farm.longitude = payload.lng
