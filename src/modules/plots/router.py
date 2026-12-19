"""Plot endpoints (PLOT-01..05)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from configs.exceptions import ErrorCode, NotFoundException
from configs.responses import error_responses
from src.core.dependencies import DbSessionDep
from src.core.ids import EntityId, parse_path_id
from src.core.security import CurrentUser, CurrentUserDep, Permission, require_permission
from src.modules.plots.schemas import PlotCreateRequest, PlotDetailResponse, PlotUpdateRequest
from src.modules.plots.service import PlotService

router = APIRouter(prefix="/plots", tags=["plots"])

FarmWriter = Annotated[CurrentUser, Depends(require_permission(Permission.FARM_WRITE))]
FarmDeleter = Annotated[CurrentUser, Depends(require_permission(Permission.FARM_DELETE))]


def get_plot_service(session: DbSessionDep) -> PlotService:
    return PlotService(session)


PlotServiceDep = Annotated[PlotService, Depends(get_plot_service)]


def _plot_id(value: str) -> int:
    parsed = parse_path_id(value)
    if parsed is None:
        raise NotFoundException(ErrorCode.PLOT_NOT_FOUND)
    return parsed


@router.get(
    "",
    response_model=list[PlotDetailResponse],
    summary="Danh sách lô (lọc theo vườn)",
    responses=error_responses(401, 422, 503),
)
async def list_plots(
    _user: CurrentUserDep,
    service: PlotServiceDep,
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
) -> list[PlotDetailResponse]:
    return await service.list_plots(farm_id)


@router.get(
    "/{plot_id}",
    response_model=PlotDetailResponse,
    summary="Chi tiết lô",
    responses=error_responses(401, 404, 503),
)
async def get_plot(
    plot_id: str, _user: CurrentUserDep, service: PlotServiceDep
) -> PlotDetailResponse:
    return await service.get(_plot_id(plot_id))


@router.post(
    "",
    response_model=PlotDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo lô",
    responses=error_responses(401, 403, 409, 422, 503),
)
async def create_plot(
    payload: PlotCreateRequest, _user: FarmWriter, service: PlotServiceDep
) -> PlotDetailResponse:
    return await service.create(payload)


@router.put(
    "/{plot_id}",
    response_model=PlotDetailResponse,
    summary="Cập nhật lô",
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def update_plot(
    plot_id: str, payload: PlotUpdateRequest, _user: FarmWriter, service: PlotServiceDep
) -> PlotDetailResponse:
    return await service.update(_plot_id(plot_id), payload)


@router.delete(
    "/{plot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Xóa lô chưa có trạm/dữ liệu",
    responses=error_responses(401, 403, 404, 409, 503),
)
async def delete_plot(plot_id: str, _user: FarmDeleter, service: PlotServiceDep) -> None:
    await service.delete(_plot_id(plot_id))
