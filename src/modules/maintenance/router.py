"""Maintenance endpoints (STA-11..13). Writes need ``maintenance:write``
(ADMIN, TECHNICIAN — BE-08 D02)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from configs.exceptions import ErrorCode, NotFoundException
from configs.responses import error_responses
from src.core.dependencies import DbSessionDep
from src.core.ids import parse_path_id
from src.core.security import CurrentUser, CurrentUserDep, Permission, require_permission
from src.modules.maintenance.schemas import MaintenanceRequest, MaintenanceResponse
from src.modules.maintenance.service import MaintenanceService

router = APIRouter(tags=["maintenance"])

Writer = Annotated[CurrentUser, Depends(require_permission(Permission.MAINTENANCE_WRITE))]


def get_maintenance_service(session: DbSessionDep) -> MaintenanceService:
    return MaintenanceService(session)


ServiceDep = Annotated[MaintenanceService, Depends(get_maintenance_service)]


def _id(value: str, code: ErrorCode) -> int:
    parsed = parse_path_id(value)
    if parsed is None:
        raise NotFoundException(code)
    return parsed


@router.get(
    "/stations/{station_id}/maintenance",
    response_model=list[MaintenanceResponse],
    summary="Lịch sử bảo trì của trạm (mới trước)",
    responses=error_responses(401, 404, 503),
)
async def list_maintenance(
    station_id: str, _user: CurrentUserDep, service: ServiceDep
) -> list[MaintenanceResponse]:
    return await service.list_for_station(_id(station_id, ErrorCode.STATION_NOT_FOUND))


@router.post(
    "/stations/{station_id}/maintenance",
    response_model=MaintenanceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ghi bản ghi bảo trì (không đổi trạng thái thiết bị)",
    responses=error_responses(401, 403, 404, 422, 503),
)
async def add_maintenance(
    station_id: str, payload: MaintenanceRequest, user: Writer, service: ServiceDep
) -> MaintenanceResponse:
    return await service.create(user, _id(station_id, ErrorCode.STATION_NOT_FOUND), payload)


@router.delete(
    "/maintenance/{record_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Xóa bản ghi bảo trì",
    responses=error_responses(401, 403, 404, 503),
)
async def delete_maintenance(record_id: str, user: Writer, service: ServiceDep) -> Response:
    await service.delete(user, _id(record_id, ErrorCode.MAINTENANCE_NOT_FOUND))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
