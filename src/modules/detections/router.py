"""Detection endpoints (DET-01..06) and station image history (STA-09).

``POST /detections/analyze`` takes ``multipart/form-data`` (``python-multipart``,
OD-13); a sample selection without file may also be form-urlencoded. The request
size is checked from ``Content-Length`` *before* the body is parsed (Starlette
would otherwise spool any file size to disk), and the parser is limited to one
file and a few small fields.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import AwareDatetime, TypeAdapter, ValidationError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException

from configs.exceptions import AppException, ErrorCode, NotFoundException
from configs.responses import error_responses
from configs.settings import Settings
from src.core.dependencies import DbSessionDep, InferenceDep, SettingsDep, StorageDep
from src.core.ids import EntityId, parse_path_id
from src.core.security import CurrentUser, CurrentUserDep, Permission, require_permission
from src.db.models.enums import VerificationStatus
from src.infrastructure.inference.exceptions import ImageTooLargeError
from src.modules.common import field_invalid
from src.modules.detections.repository import DetectionQuery
from src.modules.detections.schemas import (
    AnalyzeImageResponse,
    CaptureImageResponse,
    DetectionItemResponse,
    SampleImageResponse,
    SaveDetectionRequest,
    SaveDetectionResponse,
)
from src.modules.detections.service import DetectionService, UploadedImage
from src.modules.images.dependencies import ImageUrlDep
from src.modules.monitoring.service import date_bounds

router = APIRouter(tags=["detections"])

Runner = Annotated[CurrentUser, Depends(require_permission(Permission.DETECTION_RUN))]
Verifier = Annotated[CurrentUser, Depends(require_permission(Permission.DETECTION_VERIFY))]
FORM_OVERHEAD_BYTES = 64 * 1024
_FIELDS = frozenset({"file", "stationId", "capturedAt", "sampleId", "source"})
_CAPTURED_AT = TypeAdapter(AwareDatetime)


class LengthRequired(AppException):
    status_code = status.HTTP_411_LENGTH_REQUIRED
    default_error_code = ErrorCode.UPLOAD_SIZE_REQUIRED


def get_detection_service(
    session: DbSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    images: ImageUrlDep,
    engine: InferenceDep,
) -> DetectionService:
    return DetectionService(
        session, settings=settings, storage=storage, images=images, engine=engine
    )


ServiceDep = Annotated[DetectionService, Depends(get_detection_service)]


def _detection_id(value: str) -> int:
    parsed = parse_path_id(value)
    if parsed is None:
        raise NotFoundException(ErrorCode.DETECTION_NOT_FOUND)
    return parsed


_ANALYZE_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["stationId"],
                    "properties": {
                        "stationId": {"type": "string", "pattern": "^[1-9][0-9]{0,18}$"},
                        "file": {
                            "type": "string",
                            "format": "binary",
                            "description": "JPEG/PNG (theo nội dung). Không gửi cùng sampleId.",
                        },
                        "sampleId": {
                            "type": "string",
                            "description": "Mã ảnh mẫu từ GET /detections/samples. "
                            "Không gửi cùng file.",
                        },
                        "capturedAt": {
                            "type": "string",
                            "format": "date-time",
                            "description": "ISO 8601 có múi giờ. Bỏ trống: dùng giờ nhận "
                            "(capturedAtSource = UPLOAD_TIME). Khi máy chủ bật "
                            "DEMO_HISTORICAL_OBSERVATIONS_ENABLED: thời điểm quan sát do "
                            "người dùng chọn (DEMO_OBSERVATION), được phép trong quá khứ; "
                            "thiếu phiên bẫy thì tạo phiên lịch sử DEMO đã đóng.",
                        },
                        "source": {"type": "string", "enum": ["UPLOAD", "SAMPLE"]},
                    },
                }
            }
        },
    }
}


async def _read_form(
    request: Request, settings: Settings
) -> tuple[dict[str, str], UploadFile | None]:
    max_bytes = settings.max_upload_size_bytes
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        raise LengthRequired()
    if int(length) > max_bytes + FORM_OVERHEAD_BYTES:
        raise ImageTooLargeError(message="Ảnh vượt quá dung lượng cho phép.")
    content_type = request.headers.get("content-type", "")
    # multipart/form-data (file upload) or, for a sample selection without a file,
    # application/x-www-form-urlencoded. JSON/base64 bodies are not accepted.
    if not content_type.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
        raise field_invalid(
            ErrorCode.INVALID_IMAGE_SOURCE, "file", "Gửi ảnh bằng multipart/form-data."
        )
    try:
        form = await request.form(max_files=1, max_fields=8, max_part_size=4096)
    except MultiPartException as exc:
        raise field_invalid(
            ErrorCode.VALIDATION_ERROR, "file", "Dữ liệu multipart không hợp lệ."
        ) from exc
    fields: dict[str, str] = {}
    upload: UploadFile | None = None
    for name, value in form.multi_items():
        if name not in _FIELDS or name in fields or (name == "file" and upload is not None):
            raise field_invalid(
                ErrorCode.VALIDATION_ERROR, name, "Trường không hợp lệ hoặc bị lặp."
            )
        if isinstance(value, UploadFile):
            if name != "file":
                raise field_invalid(ErrorCode.VALIDATION_ERROR, name, "Trường không phải tệp.")
            upload = value
        elif name == "file":
            raise field_invalid(ErrorCode.VALIDATION_ERROR, "file", "Trường file phải là tệp ảnh.")
        else:
            fields[name] = value.strip()
    return fields, upload


@router.get(
    "/detections/samples",
    response_model=list[SampleImageResponse],
    summary="Ảnh mẫu thật (catalog trong MinIO)",
    responses=error_responses(401, 503),
)
async def list_samples(_user: CurrentUserDep, service: ServiceDep) -> list[SampleImageResponse]:
    return await service.list_samples()


@router.post(
    "/detections/analyze",
    response_model=AnalyzeImageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tải ảnh (multipart) hoặc chọn ảnh mẫu → nhận diện YOLO thật → kết quả nháp",
    openapi_extra=_ANALYZE_BODY,
    responses={
        200: {"model": AnalyzeImageResponse, "description": "Ảnh trùng, trả kết quả nháp đã có"},
        **error_responses(401, 403, 404, 409, 411, 413, 415, 422, 500, 503),
    },
)
async def analyze(
    request: Request,
    response: Response,
    user: Runner,
    settings: SettingsDep,
    service: ServiceDep,
) -> AnalyzeImageResponse:
    fields, upload = await _read_form(request, settings)
    try:
        station_id = parse_path_id(fields.get("stationId", ""))
        if station_id is None:
            raise field_invalid(
                ErrorCode.VALIDATION_ERROR, "stationId", "Vui lòng chọn trạm giám sát."
            )
        captured_at = None
        if fields.get("capturedAt"):
            try:
                captured_at = _CAPTURED_AT.validate_python(fields["capturedAt"])
            except ValidationError as exc:
                raise field_invalid(
                    ErrorCode.INVALID_CAPTURE_TIME,
                    "capturedAt",
                    "Thời điểm chụp phải theo ISO 8601 và có múi giờ.",
                ) from exc
        sample_id = fields.get("sampleId") or None
        source = fields.get("source")
        if source and (
            source not in ("UPLOAD", "SAMPLE") or (source == "SAMPLE") != bool(sample_id)
        ):
            raise field_invalid(ErrorCode.INVALID_IMAGE_SOURCE, "source")
        image = None
        if upload is not None:
            data = await upload.read(settings.max_upload_size_bytes + 1)
            if len(data) > settings.max_upload_size_bytes:
                raise ImageTooLargeError(message="Ảnh vượt quá dung lượng cho phép.")
            image = UploadedImage(data=data, file_name=upload.filename or "")
        outcome = await service.analyze(
            user,
            station_id=station_id,
            captured_at=captured_at,
            upload=image,
            sample_id=sample_id,
        )
    finally:
        if upload is not None:
            await upload.close()
    if not outcome.created:
        response.status_code = status.HTTP_200_OK
    return outcome.response


@router.post(
    "/detections/{detection_id}/confirm",
    response_model=SaveDetectionResponse,
    summary="Xác minh / hiệu chỉnh / loại bỏ kết quả nháp",
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def confirm(
    detection_id: str, payload: SaveDetectionRequest, user: Verifier, service: ServiceDep
) -> SaveDetectionResponse:
    return await service.confirm(user, _detection_id(detection_id), payload)


@router.delete(
    "/detections/{detection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Bỏ kết quả nháp (PENDING) và ảnh của nó",
    responses=error_responses(401, 403, 404, 409, 503),
)
async def discard(detection_id: str, user: Runner, service: ServiceDep) -> None:
    await service.discard(user, _detection_id(detection_id))


@router.get(
    "/detections",
    response_model=list[DetectionItemResponse],
    summary="Kết quả nhận diện (mới nhất trước; mặc định không gồm bản nháp PENDING)",
    responses=error_responses(401, 422, 503),
)
async def list_detections(
    _user: CurrentUserDep,
    service: ServiceDep,
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
    plot_id: Annotated[EntityId | None, Query(alias="plotId")] = None,
    station_id: Annotated[EntityId | None, Query(alias="stationId")] = None,
    trap_session_id: Annotated[EntityId | None, Query(alias="trapSessionId")] = None,
    verification: Annotated[VerificationStatus | Literal["ALL"] | None, Query()] = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[DetectionItemResponse]:
    start, end = date_bounds(date_from, date_to)
    statuses = (
        [VerificationStatus.VERIFIED, VerificationStatus.ADJUSTED, VerificationStatus.REJECTED]
        if verification in (None, "ALL")
        else [VerificationStatus(verification)]
    )
    return await service.list_detections(
        DetectionQuery(
            farm_id=farm_id,
            plot_id=plot_id,
            station_id=station_id,
            trap_session_id=trap_session_id,
            verifications=statuses,
            start=start,
            end=end,
            limit=limit,
        )
    )


@router.get(
    "/detections/{detection_id}",
    response_model=DetectionItemResponse,
    summary="Chi tiết kết quả nhận diện",
    responses=error_responses(401, 404, 503),
)
async def get_detection(
    detection_id: str, _user: CurrentUserDep, service: ServiceDep
) -> DetectionItemResponse:
    return await service.get(_detection_id(detection_id))


@router.get(
    "/stations/{station_id}/images",
    response_model=list[CaptureImageResponse],
    tags=["stations"],
    summary="Ảnh đã lưu của trạm (mới nhất trước)",
    responses=error_responses(401, 404, 422, 503),
)
async def station_images(
    station_id: str,
    _user: CurrentUserDep,
    service: ServiceDep,
    trap_session_id: Annotated[EntityId | None, Query(alias="trapSessionId")] = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[CaptureImageResponse]:
    parsed = parse_path_id(station_id)
    if parsed is None:
        raise NotFoundException(ErrorCode.STATION_NOT_FOUND)
    start, end = date_bounds(date_from, date_to)
    return await service.station_images(
        parsed, trap_session_id=trap_session_id, start=start, end=end, limit=limit
    )
