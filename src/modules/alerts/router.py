"""Alert endpoints (ALT-01..08). Reads need a login; lifecycle actions need
``alert:manage``; assignment needs ``alert:assign``. The acting account always
comes from the session (never from the request body)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from configs.exceptions import ErrorCode, NotFoundException
from configs.responses import error_responses
from src.core.dependencies import DbSessionDep, InferenceDep, SettingsDep, StorageDep
from src.core.ids import EntityId, parse_path_id
from src.core.security import CurrentUser, CurrentUserDep, Permission, require_permission
from src.db.models.enums import AlertStatus, RiskLevel
from src.modules.alerts.detail_schemas import AlertDetailResponse
from src.modules.alerts.repository import AlertQuery
from src.modules.alerts.schemas import (
    AlertAssignRequest,
    AlertCountsResponse,
    AlertNoteRequest,
    AlertResponse,
    AlertRowResponse,
    AlertStatusRequest,
)
from src.modules.alerts.service import AlertService
from src.modules.attachments.service import AttachmentStore
from src.modules.attachments.upload import UPLOAD_BODY, read_image_upload
from src.modules.auth.dependencies import AuthServiceDep
from src.modules.detections.service import DetectionService
from src.modules.images.dependencies import ImageUrlDep
from src.modules.journals.service import JournalService
from src.modules.monitoring.service import date_bounds

router = APIRouter(tags=["alerts"])

Manager = Annotated[CurrentUser, Depends(require_permission(Permission.ALERT_MANAGE))]
Assigner = Annotated[CurrentUser, Depends(require_permission(Permission.ALERT_ASSIGN))]


def get_alert_service(
    session: DbSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    images: ImageUrlDep,
    engine: InferenceDep,
    auth: AuthServiceDep,
) -> AlertService:
    store = AttachmentStore(settings, storage, images)
    return AlertService(
        session,
        images=images,
        detections=DetectionService(
            session, settings=settings, storage=storage, images=images, engine=engine
        ),
        journals=JournalService(session, images=images, attachments=store),
        attachments=store,
        directory={user.id: user.full_name for user in auth.list_users()},
    )


ServiceDep = Annotated[AlertService, Depends(get_alert_service)]


def _alert_id(value: str) -> int:
    parsed = parse_path_id(value)
    if parsed is None:
        raise NotFoundException(ErrorCode.ALERT_NOT_FOUND)
    return parsed


@router.get(
    "/alerts",
    response_model=list[AlertRowResponse],
    summary="Danh sách cảnh báo (mở trước, mức cao trước, mới trước)",
    responses=error_responses(401, 422, 503),
)
async def list_alerts(
    _user: CurrentUserDep,
    service: ServiceDep,
    search: Annotated[str | None, Query(max_length=200)] = None,
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
    plot_id: Annotated[EntityId | None, Query(alias="plotId")] = None,
    station_id: Annotated[EntityId | None, Query(alias="stationId")] = None,
    level: Annotated[RiskLevel | Literal["ALL"] | None, Query()] = None,
    alert_status: Annotated[
        AlertStatus | Literal["ALL", "OPEN"] | None, Query(alias="status")
    ] = None,
    assignee_id: Annotated[str | None, Query(alias="assigneeId", max_length=64)] = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
) -> list[AlertRowResponse]:
    start, end = date_bounds(date_from, date_to)
    query = AlertQuery(
        farm_id=farm_id,
        plot_id=plot_id,
        station_id=station_id,
        level=None if level in (None, "ALL") else RiskLevel(level),
        status=None if alert_status in (None, "ALL", "OPEN") else AlertStatus(alert_status),
        open_only=alert_status == "OPEN",
        assignee_id=assignee_id or None,
        start=start,
        end=end,
    )
    return await service.list_alerts(query, search)


@router.get(
    "/alerts/counts",
    response_model=AlertCountsResponse,
    summary="Đếm cảnh báo theo trạng thái và mức",
    responses=error_responses(401, 422, 503),
)
async def alert_counts(
    _user: CurrentUserDep,
    service: ServiceDep,
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
) -> AlertCountsResponse:
    return await service.counts(farm_id)


@router.get(
    "/alerts/{alert_id}",
    response_model=AlertDetailResponse,
    summary="Chi tiết cảnh báo, bằng chứng, nhật ký liên quan và diễn biến",
    responses=error_responses(401, 404, 503),
)
async def get_alert(
    alert_id: str, _user: CurrentUserDep, service: ServiceDep
) -> AlertDetailResponse:
    return await service.get(_alert_id(alert_id))


@router.post(
    "/alerts/{alert_id}/acknowledge",
    response_model=AlertResponse,
    summary="Tiếp nhận cảnh báo (chỉ từ NEW)",
    responses=error_responses(401, 403, 404, 422, 503),
)
async def acknowledge_alert(alert_id: str, user: Manager, service: ServiceDep) -> AlertResponse:
    return await service.acknowledge(user, _alert_id(alert_id))


@router.post(
    "/alerts/{alert_id}/assign",
    response_model=AlertResponse,
    summary="Giao người phụ trách (tài khoản demo)",
    responses=error_responses(401, 403, 404, 422, 503),
)
async def assign_alert(
    alert_id: str, payload: AlertAssignRequest, user: Assigner, service: ServiceDep
) -> AlertResponse:
    return await service.assign(user, _alert_id(alert_id), payload.user_id)


@router.post(
    "/alerts/{alert_id}/status",
    response_model=AlertResponse,
    summary="Đổi trạng thái xử lý (RESOLVED cần ghi chú)",
    responses=error_responses(401, 403, 404, 422, 503),
)
async def update_alert_status(
    alert_id: str, payload: AlertStatusRequest, user: Manager, service: ServiceDep
) -> AlertResponse:
    return await service.update_status(user, _alert_id(alert_id), payload)


@router.post(
    "/alerts/{alert_id}/notes",
    response_model=AlertResponse,
    summary="Thêm ghi chú vào diễn biến xử lý",
    responses=error_responses(401, 403, 404, 422, 503),
)
async def add_alert_note(
    alert_id: str, payload: AlertNoteRequest, user: Manager, service: ServiceDep
) -> AlertResponse:
    return await service.add_note(user, _alert_id(alert_id), payload.note)


@router.post(
    "/alerts/{alert_id}/attachments",
    response_model=AlertResponse,
    summary="Đính kèm ảnh (multipart, JPEG/PNG, tối đa 6)",
    openapi_extra=UPLOAD_BODY,
    responses=error_responses(401, 403, 404, 409, 411, 413, 415, 422, 503),
)
async def add_alert_attachment(
    alert_id: str, request: Request, user: Manager, settings: SettingsDep, service: ServiceDep
) -> AlertResponse:
    parsed = _alert_id(alert_id)
    data, file_name = await read_image_upload(request, settings)
    return await service.add_attachment(user, parsed, data, file_name)
