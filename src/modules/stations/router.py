"""Station, station configuration and trap session endpoints (STA-01..07, STA-10,
TRAP-01/02). Station sync with a physical device (STA-08) is DEFERRED (OD-04)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Query, Response, status

from configs.exceptions import ErrorCode, NotFoundException
from configs.responses import error_responses
from src.core.dependencies import DbSessionDep
from src.core.ids import EntityId, parse_path_id
from src.core.security import CurrentUser, CurrentUserDep, Permission, require_permission
from src.db.models.enums import DeviceStatus, RiskLevel
from src.modules.images.dependencies import ImageUrlDep
from src.modules.stations.schemas import (
    StationConfigurationResponse,
    StationConfigurationUpdateRequest,
    StationCreateRequest,
    StationDetailResponse,
    StationUpdateRequest,
    TrapSessionCloseRequest,
    TrapSessionCreateRequest,
    TrapSessionResponse,
    TrapSessionSummaryResponse,
)
from src.modules.stations.service import StationService
from src.modules.stations.snapshot_schemas import StationSnapshotResponse

router = APIRouter(tags=["stations"])

StationWriter = Annotated[CurrentUser, Depends(require_permission(Permission.STATION_WRITE))]


def get_station_service(session: DbSessionDep, images: ImageUrlDep) -> StationService:
    return StationService(session, images=images)


StationServiceDep = Annotated[StationService, Depends(get_station_service)]


def _station_id(value: str) -> int:
    parsed = parse_path_id(value)
    if parsed is None:
        raise NotFoundException(ErrorCode.STATION_NOT_FOUND)
    return parsed


@router.get(
    "/stations",
    response_model=list[StationSnapshotResponse],
    summary="Danh sách trạm (snapshot)",
    responses=error_responses(401, 422, 503),
)
async def list_stations(
    _user: CurrentUserDep,
    service: StationServiceDep,
    search: Annotated[str | None, Query(max_length=200)] = None,
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
    plot_id: Annotated[EntityId | None, Query(alias="plotId")] = None,
    device_status: Annotated[
        DeviceStatus | Literal["ALL"] | None, Query(alias="deviceStatus")
    ] = None,
    risk_level: Annotated[RiskLevel | Literal["ALL"] | None, Query(alias="riskLevel")] = None,
) -> list[StationSnapshotResponse]:
    return await service.list_snapshots(
        farm_id=farm_id,
        plot_id=plot_id,
        device_status=None if device_status in (None, "ALL") else DeviceStatus(device_status),
        risk_level=None if risk_level in (None, "ALL") else RiskLevel(risk_level),
        search=search,
    )


@router.get(
    "/stations/{station_id}",
    response_model=StationSnapshotResponse,
    summary="Snapshot một trạm",
    responses=error_responses(401, 404, 503),
)
async def get_station(
    station_id: str, _user: CurrentUserDep, service: StationServiceDep
) -> StationSnapshotResponse:
    return await service.get_snapshot(_station_id(station_id))


@router.post(
    "/stations",
    response_model=StationDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo trạm (kèm cấu hình và phiên bẫy đầu tiên)",
    responses=error_responses(401, 403, 409, 422, 503),
)
async def create_station(
    payload: StationCreateRequest, user: StationWriter, service: StationServiceDep
) -> StationDetailResponse:
    return await service.create(payload, user)


@router.put(
    "/stations/{station_id}",
    response_model=StationDetailResponse,
    summary="Cập nhật trạm",
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def update_station(
    station_id: str, payload: StationUpdateRequest, _user: StationWriter, service: StationServiceDep
) -> StationDetailResponse:
    return await service.update(_station_id(station_id), payload)


@router.delete(
    "/stations/{station_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Xóa trạm chưa có dữ liệu giám sát",
    responses=error_responses(401, 403, 404, 409, 503),
)
async def delete_station(station_id: str, _user: StationWriter, service: StationServiceDep) -> None:
    await service.delete(_station_id(station_id))


@router.get(
    "/stations/{station_id}/configuration",
    response_model=StationConfigurationResponse,
    summary="Cấu hình thiết bị (trạng thái mong muốn)",
    responses=error_responses(401, 404, 503),
)
async def get_configuration(
    station_id: str, _user: CurrentUserDep, service: StationServiceDep
) -> StationConfigurationResponse:
    return await service.get_configuration(_station_id(station_id))


@router.put(
    "/stations/{station_id}/configuration",
    response_model=StationConfigurationResponse,
    summary="Cập nhật cấu hình thiết bị (không gửi xuống thiết bị)",
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def update_configuration(
    station_id: str,
    payload: StationConfigurationUpdateRequest,
    _user: StationWriter,
    service: StationServiceDep,
) -> StationConfigurationResponse:
    return await service.update_configuration(_station_id(station_id), payload)


@router.get(
    "/stations/{station_id}/trap-sessions",
    response_model=list[TrapSessionSummaryResponse],
    summary="Phiên bẫy của trạm (mới nhất trước)",
    responses=error_responses(401, 404, 503),
)
async def list_trap_sessions(
    station_id: str, _user: CurrentUserDep, service: StationServiceDep
) -> list[TrapSessionSummaryResponse]:
    return await service.list_trap_sessions(_station_id(station_id))


@router.post(
    "/stations/{station_id}/trap-sessions",
    response_model=TrapSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Bắt đầu phiên bẫy mới (đóng phiên đang hoạt động)",
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def start_trap_session(
    station_id: str,
    user: StationWriter,
    service: StationServiceDep,
    payload: Annotated[TrapSessionCreateRequest | None, Body()] = None,
) -> TrapSessionResponse:
    return await service.start_trap_session(
        _station_id(station_id), payload or TrapSessionCreateRequest(), user
    )


@router.post(
    "/trap-sessions/{session_id}/close",
    response_model=TrapSessionResponse,
    summary="Kết thúc phiên bẫy đang hoạt động",
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def close_trap_session(
    session_id: str,
    _user: StationWriter,
    service: StationServiceDep,
    payload: Annotated[TrapSessionCloseRequest | None, Body()] = None,
) -> TrapSessionResponse:
    parsed = parse_path_id(session_id)
    if parsed is None:
        raise NotFoundException(ErrorCode.TRAP_SESSION_NOT_FOUND)
    return await service.close_trap_session(parsed, payload or TrapSessionCloseRequest())
