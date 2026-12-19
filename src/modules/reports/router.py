"""Report endpoints (RPT-01..06). Reading needs a login; generating and deleting
need ``report:export``. The CSV download is an authenticated request (Bearer):
no public or signed URL to the reports bucket exists."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response, status
from starlette.responses import StreamingResponse

from configs.exceptions import ErrorCode, NotFoundException
from configs.responses import error_responses
from src.core.dependencies import DbSessionDep, SettingsDep, StorageDep
from src.core.ids import parse_path_id
from src.core.security import CurrentUser, CurrentUserDep, Permission, require_permission
from src.core.streaming import ClosingStreamingResponse
from src.modules.auth.dependencies import AuthServiceDep
from src.modules.images.dependencies import ImageUrlDep
from src.modules.reports.schemas import ReportDataResponse, ReportParams, ReportResponse
from src.modules.reports.service import ReportService

router = APIRouter(tags=["reports"])

Exporter = Annotated[CurrentUser, Depends(require_permission(Permission.REPORT_EXPORT))]


def get_report_service(
    session: DbSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    images: ImageUrlDep,
    auth: AuthServiceDep,
) -> ReportService:
    return ReportService(
        session,
        settings=settings,
        storage=storage,
        images=images,
        directory={user.id: user.full_name for user in auth.list_users()},
    )


ServiceDep = Annotated[ReportService, Depends(get_report_service)]


def _report_id(value: str) -> int:
    parsed = parse_path_id(value)
    if parsed is None:
        raise NotFoundException(ErrorCode.REPORT_NOT_FOUND)
    return parsed


def content_disposition(file_name: str) -> str:
    """``attachment`` with an ASCII fallback and the RFC 5987 UTF-8 name."""
    fallback = "".join(ch if ch.isascii() and ch not in '"\\;' else "_" for ch in file_name)
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(file_name, safe='')}"


@router.get(
    "/reports",
    response_model=list[ReportResponse],
    summary="Báo cáo đã lưu (mới trước)",
    responses=error_responses(401, 503),
)
async def list_reports(_user: CurrentUserDep, service: ServiceDep) -> list[ReportResponse]:
    return await service.list_reports()


@router.post(
    "/reports/preview",
    response_model=ReportDataResponse,
    summary="Xem trước báo cáo (không lưu)",
    responses=error_responses(401, 422, 503),
)
async def preview_report(
    payload: ReportParams, user: CurrentUserDep, service: ServiceDep
) -> ReportDataResponse:
    return await service.preview(user, payload)


@router.post(
    "/reports",
    response_model=ReportDataResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo và lưu báo cáo (CSV lưu trong MinIO)",
    responses=error_responses(401, 403, 422, 503),
)
async def generate_report(
    payload: ReportParams, user: Exporter, service: ServiceDep
) -> ReportDataResponse:
    return await service.generate(user, payload)


@router.get(
    "/reports/{report_id}",
    response_model=ReportDataResponse,
    summary="Mở báo cáo đã lưu (tính lại từ dữ liệu hiện tại)",
    responses=error_responses(401, 404, 503),
)
async def get_report(
    report_id: str, _user: CurrentUserDep, service: ServiceDep
) -> ReportDataResponse:
    return await service.get_data(_report_id(report_id))


@router.get(
    "/reports/{report_id}/download",
    summary="Tải tệp CSV đã tạo (UTF-8, cần đăng nhập)",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/csv": {}}, "description": "Tệp CSV"},
        **error_responses(401, 404, 503),
    },
)
async def download_report(
    report_id: str, _user: CurrentUserDep, service: ServiceDep
) -> StreamingResponse:
    download = await service.download(_report_id(report_id))
    headers = {
        "Content-Disposition": content_disposition(download.file_name),
        "Content-Length": str(download.size),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    return ClosingStreamingResponse(
        download.chunks, media_type=download.content_type, headers=headers
    )


@router.delete(
    "/reports/{report_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Xóa báo cáo (và tệp CSV)",
    responses=error_responses(401, 403, 404, 503),
)
async def delete_report(report_id: str, user: Exporter, service: ServiceDep) -> Response:
    await service.delete(user, _report_id(report_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
