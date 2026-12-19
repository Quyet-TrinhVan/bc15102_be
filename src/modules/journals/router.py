"""Journal endpoints (JRN-01..07). Writes need ``journal:write``; deleting a
journal needs ``journal:delete``; removing a photo of a journal is an edit
(``journal:write``)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status

from configs.exceptions import ErrorCode, NotFoundException
from configs.responses import error_responses
from src.core.dependencies import DbSessionDep, SettingsDep, StorageDep
from src.core.ids import EntityId, parse_path_id
from src.core.security import CurrentUser, CurrentUserDep, Permission, require_permission
from src.db.models.enums import JournalType
from src.modules.attachments.schemas import AttachmentResponse
from src.modules.attachments.service import AttachmentStore
from src.modules.attachments.upload import UPLOAD_BODY, read_image_upload
from src.modules.images.dependencies import ImageUrlDep
from src.modules.journals.repository import JournalQuery
from src.modules.journals.schemas import JournalRequest, JournalResponse
from src.modules.journals.service import JournalService
from src.modules.monitoring.service import date_bounds

router = APIRouter(tags=["journals"])

Writer = Annotated[CurrentUser, Depends(require_permission(Permission.JOURNAL_WRITE))]
Deleter = Annotated[CurrentUser, Depends(require_permission(Permission.JOURNAL_DELETE))]


def get_journal_service(
    session: DbSessionDep, settings: SettingsDep, storage: StorageDep, images: ImageUrlDep
) -> JournalService:
    return JournalService(
        session, images=images, attachments=AttachmentStore(settings, storage, images)
    )


ServiceDep = Annotated[JournalService, Depends(get_journal_service)]


def _id(value: str, code: ErrorCode = ErrorCode.JOURNAL_NOT_FOUND) -> int:
    parsed = parse_path_id(value)
    if parsed is None:
        raise NotFoundException(code)
    return parsed


@router.get(
    "/journals",
    response_model=list[JournalResponse],
    summary="Danh sách nhật ký (mới trước)",
    responses=error_responses(401, 422, 503),
)
async def list_journals(
    _user: CurrentUserDep,
    service: ServiceDep,
    search: Annotated[str | None, Query(max_length=200)] = None,
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
    plot_id: Annotated[EntityId | None, Query(alias="plotId")] = None,
    station_id: Annotated[EntityId | None, Query(alias="stationId")] = None,
    journal_type: Annotated[JournalType | Literal["ALL"] | None, Query(alias="type")] = None,
    alert_id: Annotated[EntityId | None, Query(alias="alertId")] = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
) -> list[JournalResponse]:
    start, end = date_bounds(date_from, date_to)
    query = JournalQuery(
        farm_id=farm_id,
        plot_id=plot_id,
        station_id=station_id,
        type=None if journal_type in (None, "ALL") else JournalType(journal_type),
        alert_id=alert_id,
        start=start,
        end=end,
    )
    return await service.list_journals(query, search)


@router.get(
    "/journals/{journal_id}",
    response_model=JournalResponse,
    summary="Chi tiết nhật ký",
    responses=error_responses(401, 404, 503),
)
async def get_journal(
    journal_id: str, _user: CurrentUserDep, service: ServiceDep
) -> JournalResponse:
    return await service.get(_id(journal_id))


@router.post(
    "/journals",
    response_model=JournalResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo nhật ký (TRAP_REPLACEMENT: đóng phiên bẫy hiện hành, mở phiên mới)",
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def create_journal(
    payload: JournalRequest, user: Writer, service: ServiceDep
) -> JournalResponse:
    return await service.create(user, payload)


@router.put(
    "/journals/{journal_id}",
    response_model=JournalResponse,
    summary="Cập nhật nhật ký",
    responses=error_responses(401, 403, 404, 422, 503),
)
async def update_journal(
    journal_id: str, payload: JournalRequest, user: Writer, service: ServiceDep
) -> JournalResponse:
    return await service.update(user, _id(journal_id), payload)


@router.delete(
    "/journals/{journal_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Xóa nhật ký (thay bẫy chưa có ảnh: hoàn tác phiên bẫy)",
    responses=error_responses(401, 403, 404, 409, 503),
)
async def delete_journal(journal_id: str, user: Deleter, service: ServiceDep) -> Response:
    await service.delete(user, _id(journal_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/journals/{journal_id}/attachments",
    response_model=AttachmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Đính kèm ảnh (multipart, JPEG/PNG)",
    openapi_extra=UPLOAD_BODY,
    responses=error_responses(401, 403, 404, 409, 411, 413, 415, 422, 503),
)
async def add_journal_attachment(
    journal_id: str, request: Request, user: Writer, settings: SettingsDep, service: ServiceDep
) -> AttachmentResponse:
    parsed = _id(journal_id)
    data, file_name = await read_image_upload(request, settings)
    return await service.add_attachment(user, parsed, data, file_name)


@router.delete(
    "/journals/{journal_id}/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Xóa ảnh đính kèm của nhật ký",
    responses=error_responses(401, 403, 404, 503),
)
async def delete_journal_attachment(
    journal_id: str, attachment_id: str, user: Writer, service: ServiceDep
) -> Response:
    await service.delete_attachment(
        user, _id(journal_id), _id(attachment_id, ErrorCode.ATTACHMENT_NOT_FOUND)
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
