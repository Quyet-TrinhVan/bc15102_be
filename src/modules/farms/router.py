"""Regions and farms endpoints (REG-01, FARM-01..06)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status

from configs.exceptions import ErrorCode, NotFoundException
from configs.responses import error_responses
from src.core.dependencies import DbSessionDep
from src.core.ids import parse_path_id
from src.core.security import CurrentUser, CurrentUserDep, Permission, require_permission
from src.db.models.enums import FarmStatus
from src.modules.farms.schemas import (
    FarmCreateRequest,
    FarmDetailResponse,
    FarmImageUpdateRequest,
    FarmSummaryResponse,
    FarmUpdateRequest,
    RegionResponse,
)
from src.modules.farms.service import FarmService

router = APIRouter(tags=["farms"])

FarmWriter = Annotated[CurrentUser, Depends(require_permission(Permission.FARM_WRITE))]
FarmDeleter = Annotated[CurrentUser, Depends(require_permission(Permission.FARM_DELETE))]


def get_farm_service(session: DbSessionDep) -> FarmService:
    return FarmService(session)


FarmServiceDep = Annotated[FarmService, Depends(get_farm_service)]


def _farm_id(value: str) -> int:
    parsed = parse_path_id(value)
    if parsed is None:
        raise NotFoundException(ErrorCode.FARM_NOT_FOUND)
    return parsed


@router.get(
    "/regions",
    response_model=list[RegionResponse],
    summary="Vùng trồng",
    responses=error_responses(401, 503),
)
async def list_regions(_user: CurrentUserDep, service: FarmServiceDep) -> list[RegionResponse]:
    return await service.list_regions()


@router.get(
    "/farms",
    response_model=list[FarmSummaryResponse],
    summary="Danh sách vườn (kèm tóm tắt)",
    responses=error_responses(401, 422, 503),
)
async def list_farms(
    _user: CurrentUserDep,
    service: FarmServiceDep,
    search: Annotated[str | None, Query(max_length=200)] = None,
    farm_status: Annotated[FarmStatus | Literal["ALL"] | None, Query(alias="status")] = None,
) -> list[FarmSummaryResponse]:
    wanted = None if farm_status in (None, "ALL") else FarmStatus(farm_status)
    return await service.list_farms(search=search, status=wanted)


@router.get(
    "/farms/{farm_id}",
    response_model=FarmSummaryResponse,
    summary="Chi tiết vườn",
    responses=error_responses(401, 404, 503),
)
async def get_farm(
    farm_id: str, _user: CurrentUserDep, service: FarmServiceDep
) -> FarmSummaryResponse:
    return await service.get(_farm_id(farm_id))


@router.post(
    "/farms",
    response_model=FarmDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo vườn",
    responses=error_responses(401, 403, 409, 422, 503),
)
async def create_farm(
    payload: FarmCreateRequest, user: FarmWriter, service: FarmServiceDep
) -> FarmDetailResponse:
    return await service.create(payload, user)


@router.put(
    "/farms/{farm_id}",
    response_model=FarmDetailResponse,
    summary="Cập nhật vườn",
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def update_farm(
    farm_id: str, payload: FarmUpdateRequest, _user: FarmWriter, service: FarmServiceDep
) -> FarmDetailResponse:
    return await service.update(_farm_id(farm_id), payload)


@router.patch(
    "/farms/{farm_id}/image",
    response_model=FarmDetailResponse,
    summary="Đổi ảnh minh họa của vườn (chỉ illustration:<variant>)",
    responses=error_responses(401, 403, 404, 422, 503),
)
async def update_farm_image(
    farm_id: str, payload: FarmImageUpdateRequest, _user: FarmWriter, service: FarmServiceDep
) -> FarmDetailResponse:
    return await service.update_image(_farm_id(farm_id), payload.image_ref)


@router.delete(
    "/farms/{farm_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Xóa vườn chưa có trạm/dữ liệu giám sát",
    responses=error_responses(401, 403, 404, 409, 503),
)
async def delete_farm(farm_id: str, _user: FarmDeleter, service: FarmServiceDep) -> None:
    await service.delete(_farm_id(farm_id))
