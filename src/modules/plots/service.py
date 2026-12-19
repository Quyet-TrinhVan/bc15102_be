"""Plots of a farm (PLOT-01..05).

Moving a plot to another farm, or deleting it, is refused while stations,
journals or reports reference it (409 ``PLOT_IN_USE``); foreign keys
(``RESTRICT``) enforce the same rule under concurrency.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import AppException, ConflictException, ErrorCode, NotFoundException
from src.db.errors import FOREIGN_KEY_VIOLATION, constraint_name, sqlstate
from src.db.models import Plot
from src.modules.common import LOCAL_TZ, field_conflict, field_invalid
from src.modules.plots.repository import PlotRepository
from src.modules.plots.schemas import PlotCreateRequest, PlotDetailResponse, PlotUpdateRequest


def _translate(exc: IntegrityError) -> AppException | None:
    if constraint_name(exc) == "uq_plots_farm_id_code":
        return field_conflict(ErrorCode.PLOT_CODE_EXISTS, "code")
    if constraint_name(exc) == "fk_plots_farm_id_farms":
        return field_invalid(ErrorCode.FARM_NOT_FOUND, "farmId")
    if sqlstate(exc) == FOREIGN_KEY_VIOLATION:
        return ConflictException(ErrorCode.PLOT_IN_USE)
    return None


def _schematic(index: int) -> dict[str, float]:
    """Default area on the orchard schematic (same layout as the frontend mock)."""
    first_row = index < 3
    return {
        "x": round(0.06 + (index % 3) * 0.31, 4),
        "y": 0.12 if first_row else 0.55,
        "w": 0.27,
        "h": 0.76 if first_row else 0.35,
    }


class PlotService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = PlotRepository(session)

    async def list_plots(self, farm_id: int | None) -> list[PlotDetailResponse]:
        return [PlotDetailResponse.from_model(plot) for plot in await self.repo.list_plots(farm_id)]

    async def get(self, plot_id: int) -> PlotDetailResponse:
        plot = await self.repo.get_plot(plot_id)
        if plot is None:
            raise NotFoundException(ErrorCode.PLOT_NOT_FOUND)
        return PlotDetailResponse.from_model(plot)

    async def create(self, payload: PlotCreateRequest) -> PlotDetailResponse:
        self._check_year(payload.planting_year)
        async with self._transaction():
            if not await self.repo.farm_exists(payload.farm_id):
                raise field_invalid(ErrorCode.FARM_NOT_FOUND, "farmId")
            if await self.repo.code_taken(payload.farm_id, payload.code, exclude_id=None):
                raise field_conflict(ErrorCode.PLOT_CODE_EXISTS, "code")
            siblings = await self.repo.count_in_farm(payload.farm_id)
            plot = Plot(
                farm_id=payload.farm_id,
                code=payload.code,
                name=payload.name,
                area_ha=payload.area_ha,
                variety=payload.variety,
                planting_year=payload.planting_year,
                tree_count=payload.tree_count,
                schematic=_schematic(siblings),
                note=payload.note,
            )
            await self.repo.add(plot)
            await self.session.refresh(plot)
            result = PlotDetailResponse.from_model(plot)
        return result

    async def update(self, plot_id: int, payload: PlotUpdateRequest) -> PlotDetailResponse:
        self._check_year(payload.planting_year)
        async with self._transaction():
            plot = await self.repo.get_plot(plot_id, for_update=True)
            if plot is None:
                raise NotFoundException(ErrorCode.PLOT_NOT_FOUND)
            if payload.farm_id != plot.farm_id:
                if not await self.repo.farm_exists(payload.farm_id):
                    raise field_invalid(ErrorCode.FARM_NOT_FOUND, "farmId")
                if await self.repo.in_use(plot_id):
                    raise ConflictException(
                        ErrorCode.PLOT_IN_USE,
                        "Lô đang có trạm giám sát hoặc dữ liệu liên quan, "
                        "không thể chuyển sang vườn khác.",
                    )
            if await self.repo.code_taken(payload.farm_id, payload.code, exclude_id=plot_id):
                raise field_conflict(ErrorCode.PLOT_CODE_EXISTS, "code")
            plot.farm_id = payload.farm_id
            plot.code = payload.code
            plot.name = payload.name
            plot.area_ha = payload.area_ha
            plot.variety = payload.variety
            plot.planting_year = payload.planting_year
            plot.tree_count = payload.tree_count
            plot.note = payload.note
            await self.session.flush()
            await self.session.refresh(plot)
            result = PlotDetailResponse.from_model(plot)
        return result

    async def delete(self, plot_id: int) -> None:
        async with self._transaction():
            plot = await self.repo.get_plot(plot_id, for_update=True)
            if plot is None:
                raise NotFoundException(ErrorCode.PLOT_NOT_FOUND)
            if await self.repo.in_use(plot_id):
                raise ConflictException(
                    ErrorCode.PLOT_IN_USE, "Lô đang có trạm giám sát, không thể xóa."
                )
            await self.repo.delete(plot)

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

    @staticmethod
    def _check_year(year: int) -> None:
        if year > datetime.now(LOCAL_TZ).year:
            raise field_invalid(
                ErrorCode.BUSINESS_RULE_VIOLATION,
                "plantingYear",
                "Năm trồng không được lớn hơn năm hiện tại.",
            )
