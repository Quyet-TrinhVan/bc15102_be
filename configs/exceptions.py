"""Application exception hierarchy and stable error codes of the AgriGuard API.

Rules:
- Services raise these; ``configs.exceptions_handler`` renders them with the
  standard error body (see docs/api/RESPONSE_STANDARD.md). Never build error
  dicts by hand.
- ``message`` and ``details`` are sent to clients: keep them safe (no SQL,
  stack traces, tokens, secrets, object storage internals).
- Status conventions: 400 malformed request, 401 unauthenticated, 403 forbidden,
  404 missing resource, 409 state conflict, 422 validation / business rule,
  500 internal error, 503 dependency temporarily unavailable.
- Database and storage errors are NOT mapped wholesale: a duplicate key is a
  409 only when a service decides so, and only real unavailability is a 503.

This module has no business logic and no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import StrEnum
from http import HTTPStatus
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field


class ErrorCode(StrEnum):
    """Stable machine-readable error codes. Never rename a published value."""

    # Generic / transport
    BAD_REQUEST = "BAD_REQUEST"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    CONFLICT = "CONFLICT"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    UNSUPPORTED_MEDIA_TYPE = "UNSUPPORTED_MEDIA_TYPE"
    BUSINESS_RULE_VIOLATION = "BUSINESS_RULE_VIOLATION"
    HTTP_ERROR = "HTTP_ERROR"
    INTERNAL_SERVER_ERROR = "INTERNAL_SERVER_ERROR"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"

    # Infrastructure
    DATABASE_UNAVAILABLE = "DATABASE_UNAVAILABLE"
    STORAGE_UNAVAILABLE = "STORAGE_UNAVAILABLE"
    STORAGE_TIMEOUT = "STORAGE_TIMEOUT"
    STORAGE_OBJECT_NOT_FOUND = "STORAGE_OBJECT_NOT_FOUND"
    STORAGE_ERROR = "STORAGE_ERROR"

    # Images and AI inference
    INVALID_IMAGE = "INVALID_IMAGE"
    UNSUPPORTED_IMAGE_FORMAT = "UNSUPPORTED_IMAGE_FORMAT"
    IMAGE_TOO_LARGE = "IMAGE_TOO_LARGE"
    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"
    MODEL_INTEGRITY_ERROR = "MODEL_INTEGRITY_ERROR"
    MODEL_LOAD_FAILED = "MODEL_LOAD_FAILED"
    MODEL_NOT_READY = "MODEL_NOT_READY"
    UNSUPPORTED_DEVICE = "UNSUPPORTED_DEVICE"
    INFERENCE_BUSY = "INFERENCE_BUSY"
    INFERENCE_TIMEOUT = "INFERENCE_TIMEOUT"
    INFERENCE_FAILED = "INFERENCE_FAILED"
    INFERENCE_INVALID_OUTPUT = "INFERENCE_INVALID_OUTPUT"
    INFERENCE_ENGINE_CLOSED = "INFERENCE_ENGINE_CLOSED"

    # Demo authentication (BE-06)
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    SESSION_INVALID = "SESSION_INVALID"
    AUTH_DISABLED = "AUTH_DISABLED"
    TOO_MANY_LOGIN_ATTEMPTS = "TOO_MANY_LOGIN_ATTEMPTS"
    USER_NOT_FOUND = "USER_NOT_FOUND"

    # Master data (BE-06)
    REGION_NOT_FOUND = "REGION_NOT_FOUND"
    REGION_REQUIRED = "REGION_REQUIRED"
    FARM_NOT_FOUND = "FARM_NOT_FOUND"
    FARM_CODE_EXISTS = "FARM_CODE_EXISTS"
    FARM_IN_USE = "FARM_IN_USE"
    PLOT_NOT_FOUND = "PLOT_NOT_FOUND"
    PLOT_CODE_EXISTS = "PLOT_CODE_EXISTS"
    PLOT_IN_USE = "PLOT_IN_USE"
    PLOT_NOT_IN_FARM = "PLOT_NOT_IN_FARM"
    STATION_NOT_FOUND = "STATION_NOT_FOUND"
    STATION_CODE_EXISTS = "STATION_CODE_EXISTS"
    STATION_HAS_HISTORY = "STATION_HAS_HISTORY"
    DEVICE_CODE_EXISTS = "DEVICE_CODE_EXISTS"
    DEVICE_STATUS_NOT_MANUAL = "DEVICE_STATUS_NOT_MANUAL"
    TRAP_SESSION_NOT_FOUND = "TRAP_SESSION_NOT_FOUND"
    TRAP_SESSION_CLOSED = "TRAP_SESSION_CLOSED"
    TRAP_SESSION_CONFLICT = "TRAP_SESSION_CONFLICT"
    INVALID_TRAP_SESSION_TIME = "INVALID_TRAP_SESSION_TIME"

    # Detection, images and monitoring (BE-07)
    AI_DISABLED = "AI_DISABLED"
    UPLOAD_SIZE_REQUIRED = "UPLOAD_SIZE_REQUIRED"
    INVALID_IMAGE_SOURCE = "INVALID_IMAGE_SOURCE"
    INVALID_CAPTURE_TIME = "INVALID_CAPTURE_TIME"
    SAMPLE_NOT_FOUND = "SAMPLE_NOT_FOUND"
    SAMPLE_UNAVAILABLE = "SAMPLE_UNAVAILABLE"
    IMAGE_ALREADY_PROCESSED = "IMAGE_ALREADY_PROCESSED"
    DETECTION_NOT_FOUND = "DETECTION_NOT_FOUND"
    DETECTION_ALREADY_CONFIRMED = "DETECTION_ALREADY_CONFIRMED"
    DETECTION_NOT_PENDING = "DETECTION_NOT_PENDING"
    DETECTION_MISMATCH = "DETECTION_MISMATCH"
    VERIFICATION_MISMATCH = "VERIFICATION_MISMATCH"
    INVALID_BOUNDING_BOX = "INVALID_BOUNDING_BOX"
    IMAGE_TOKEN_INVALID = "IMAGE_TOKEN_INVALID"
    IMAGE_TOKEN_EXPIRED = "IMAGE_TOKEN_EXPIRED"
    IMAGE_NOT_FOUND = "IMAGE_NOT_FOUND"

    # Business modules (BE-08)
    THRESHOLDS_NOT_CONFIGURED = "THRESHOLDS_NOT_CONFIGURED"
    INVALID_THRESHOLDS = "INVALID_THRESHOLDS"
    SETTINGS_NOT_CONFIGURED = "SETTINGS_NOT_CONFIGURED"
    ALERT_NOT_FOUND = "ALERT_NOT_FOUND"
    INVALID_STATUS_TRANSITION = "INVALID_STATUS_TRANSITION"
    RESOLUTION_NOTE_REQUIRED = "RESOLUTION_NOTE_REQUIRED"
    INVALID_ASSIGNEE = "INVALID_ASSIGNEE"
    ATTACHMENT_LIMIT_REACHED = "ATTACHMENT_LIMIT_REACHED"
    ATTACHMENT_NOT_FOUND = "ATTACHMENT_NOT_FOUND"
    JOURNAL_NOT_FOUND = "JOURNAL_NOT_FOUND"
    JOURNAL_TYPE_LOCKED = "JOURNAL_TYPE_LOCKED"
    TRAP_SESSION_HAS_IMAGES = "TRAP_SESSION_HAS_IMAGES"
    MAINTENANCE_NOT_FOUND = "MAINTENANCE_NOT_FOUND"
    REPORT_NOT_FOUND = "REPORT_NOT_FOUND"
    REPORT_FILE_NOT_FOUND = "REPORT_FILE_NOT_FOUND"
    NOTIFICATION_NOT_FOUND = "NOTIFICATION_NOT_FOUND"


ERROR_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.BAD_REQUEST: "Yêu cầu không hợp lệ.",
    ErrorCode.VALIDATION_ERROR: "Dữ liệu gửi lên không hợp lệ.",
    ErrorCode.AUTHENTICATION_REQUIRED: "Vui lòng đăng nhập để tiếp tục.",
    ErrorCode.PERMISSION_DENIED: "Bạn không có quyền thực hiện thao tác này.",
    ErrorCode.RESOURCE_NOT_FOUND: "Không tìm thấy tài nguyên được yêu cầu.",
    ErrorCode.METHOD_NOT_ALLOWED: "Phương thức không được hỗ trợ cho tài nguyên này.",
    ErrorCode.CONFLICT: "Yêu cầu xung đột với trạng thái hiện tại của dữ liệu.",
    ErrorCode.PAYLOAD_TOO_LARGE: "Dữ liệu gửi lên vượt quá kích thước cho phép.",
    ErrorCode.UNSUPPORTED_MEDIA_TYPE: "Định dạng dữ liệu không được hỗ trợ.",
    ErrorCode.BUSINESS_RULE_VIOLATION: "Yêu cầu vi phạm quy tắc nghiệp vụ.",
    ErrorCode.HTTP_ERROR: "Yêu cầu thất bại.",
    ErrorCode.INTERNAL_SERVER_ERROR: "Đã xảy ra lỗi hệ thống. Vui lòng thử lại sau.",
    ErrorCode.NOT_IMPLEMENTED: "Chức năng chưa được hỗ trợ.",
    ErrorCode.SERVICE_UNAVAILABLE: "Dịch vụ tạm thời không khả dụng. Vui lòng thử lại sau.",
    ErrorCode.DATABASE_UNAVAILABLE: "Cơ sở dữ liệu tạm thời không khả dụng.",
    ErrorCode.STORAGE_UNAVAILABLE: "Kho lưu trữ ảnh tạm thời không khả dụng.",
    ErrorCode.STORAGE_TIMEOUT: "Kho lưu trữ ảnh phản hồi quá thời gian cho phép.",
    ErrorCode.STORAGE_OBJECT_NOT_FOUND: "Không tìm thấy tệp được yêu cầu.",
    ErrorCode.STORAGE_ERROR: "Không thể xử lý tệp lưu trữ.",
    ErrorCode.INVALID_IMAGE: "Ảnh không hợp lệ hoặc bị hỏng.",
    ErrorCode.UNSUPPORTED_IMAGE_FORMAT: "Định dạng ảnh không được hỗ trợ (chỉ JPEG hoặc PNG).",
    ErrorCode.IMAGE_TOO_LARGE: "Ảnh vượt quá dung lượng hoặc kích thước cho phép.",
    ErrorCode.MODEL_NOT_FOUND: "Không tìm thấy mô hình AI đã cấu hình.",
    ErrorCode.MODEL_INTEGRITY_ERROR: "Mô hình AI không khớp checksum đã phê duyệt.",
    ErrorCode.MODEL_LOAD_FAILED: "Không thể nạp mô hình AI.",
    ErrorCode.MODEL_NOT_READY: "Mô hình AI chưa sẵn sàng.",
    ErrorCode.UNSUPPORTED_DEVICE: "Thiết bị xử lý AI đã cấu hình không khả dụng.",
    ErrorCode.INFERENCE_BUSY: "Hệ thống AI đang bận. Vui lòng thử lại sau.",
    ErrorCode.INFERENCE_TIMEOUT: "Nhận diện ảnh vượt quá thời gian cho phép.",
    ErrorCode.INFERENCE_FAILED: "Nhận diện ảnh thất bại.",
    ErrorCode.INFERENCE_INVALID_OUTPUT: "Kết quả nhận diện không hợp lệ.",
    ErrorCode.INFERENCE_ENGINE_CLOSED: "Dịch vụ AI đã dừng.",
    ErrorCode.INVALID_CREDENTIALS: "Tên đăng nhập hoặc mật khẩu không đúng.",
    ErrorCode.SESSION_INVALID: "Phiên đăng nhập không hợp lệ hoặc đã hết hạn.",
    ErrorCode.AUTH_DISABLED: "Đăng nhập demo chưa được bật trên máy chủ.",
    ErrorCode.TOO_MANY_LOGIN_ATTEMPTS: "Đăng nhập sai quá nhiều lần. Vui lòng thử lại sau.",
    ErrorCode.USER_NOT_FOUND: "Không tìm thấy người dùng.",
    ErrorCode.REGION_NOT_FOUND: "Vùng trồng không tồn tại.",
    ErrorCode.REGION_REQUIRED: "Vui lòng chọn vùng trồng.",
    ErrorCode.FARM_NOT_FOUND: "Không tìm thấy vườn.",
    ErrorCode.FARM_CODE_EXISTS: "Mã vườn đã tồn tại.",
    ErrorCode.FARM_IN_USE: "Vườn đang có trạm giám sát hoặc dữ liệu liên quan, không thể xóa.",
    ErrorCode.PLOT_NOT_FOUND: "Không tìm thấy lô sản xuất.",
    ErrorCode.PLOT_CODE_EXISTS: "Mã lô đã tồn tại trong vườn.",
    ErrorCode.PLOT_IN_USE: "Lô đang có trạm giám sát hoặc dữ liệu liên quan.",
    ErrorCode.PLOT_NOT_IN_FARM: "Lô sản xuất không thuộc vườn đã chọn.",
    ErrorCode.STATION_NOT_FOUND: "Không tìm thấy trạm giám sát.",
    ErrorCode.STATION_CODE_EXISTS: "Mã trạm đã tồn tại.",
    ErrorCode.STATION_HAS_HISTORY: "Trạm đã có dữ liệu giám sát, không thể thực hiện thao tác này.",
    ErrorCode.DEVICE_CODE_EXISTS: "Mã thiết bị đã được gán cho trạm khác.",
    ErrorCode.DEVICE_STATUS_NOT_MANUAL: (
        "Trạng thái ONLINE chỉ do thiết bị báo về; chọn OFFLINE, MAINTENANCE hoặc ERROR."
    ),
    ErrorCode.TRAP_SESSION_NOT_FOUND: "Không tìm thấy phiên bẫy.",
    ErrorCode.TRAP_SESSION_CLOSED: "Phiên bẫy đã kết thúc.",
    ErrorCode.TRAP_SESSION_CONFLICT: (
        "Phiên bẫy vừa được thay đổi bởi yêu cầu khác. Vui lòng thử lại."
    ),
    ErrorCode.INVALID_TRAP_SESSION_TIME: "Thời gian của phiên bẫy không hợp lệ.",
    ErrorCode.AI_DISABLED: "Chức năng nhận diện AI chưa được bật trên máy chủ.",
    ErrorCode.UPLOAD_SIZE_REQUIRED: "Yêu cầu tải ảnh phải có độ dài nội dung (Content-Length).",
    ErrorCode.INVALID_IMAGE_SOURCE: "Chọn đúng một nguồn ảnh: tệp tải lên hoặc ảnh mẫu.",
    ErrorCode.INVALID_CAPTURE_TIME: "Thời điểm chụp không hợp lệ.",
    ErrorCode.SAMPLE_NOT_FOUND: "Không tìm thấy ảnh mẫu.",
    ErrorCode.SAMPLE_UNAVAILABLE: "Ảnh mẫu hiện không đọc được. Vui lòng nhập lại bộ ảnh mẫu.",
    ErrorCode.IMAGE_ALREADY_PROCESSED: (
        "Ảnh này đã được phân tích và xác minh trong phiên bẫy hiện tại."
    ),
    ErrorCode.DETECTION_NOT_FOUND: "Không tìm thấy kết quả nhận diện.",
    ErrorCode.DETECTION_ALREADY_CONFIRMED: "Kết quả này đã được xác minh trước đó.",
    ErrorCode.DETECTION_NOT_PENDING: "Chỉ có thể bỏ kết quả nhận diện chưa xác minh.",
    ErrorCode.DETECTION_MISMATCH: "Mã kết quả hoặc mã ảnh không khớp với kết quả nhận diện.",
    ErrorCode.VERIFICATION_MISMATCH: (
        "Trạng thái xác minh không khớp với các hiệu chỉnh bounding box đã gửi."
    ),
    ErrorCode.INVALID_BOUNDING_BOX: "Bounding box không hợp lệ.",
    ErrorCode.IMAGE_TOKEN_INVALID: "Đường dẫn ảnh không hợp lệ.",
    ErrorCode.IMAGE_TOKEN_EXPIRED: "Đường dẫn ảnh đã hết hạn. Vui lòng tải lại trang.",
    ErrorCode.IMAGE_NOT_FOUND: "Không tìm thấy ảnh.",
    ErrorCode.THRESHOLDS_NOT_CONFIGURED: (
        "Chưa cấu hình đủ ngưỡng cảnh báo. Quản trị viên cần cấu hình ngưỡng trước."
    ),
    ErrorCode.INVALID_THRESHOLDS: (
        "Ngưỡng cảnh báo không hợp lệ: cần đủ 4 mức, mức Bình thường bắt đầu từ 0 "
        "và ngưỡng tăng dần."
    ),
    ErrorCode.SETTINGS_NOT_CONFIGURED: "Chưa có cấu hình hệ thống. Vui lòng chạy seed demo.",
    ErrorCode.ALERT_NOT_FOUND: "Không tìm thấy cảnh báo.",
    ErrorCode.INVALID_STATUS_TRANSITION: "Không thể chuyển cảnh báo sang trạng thái này.",
    ErrorCode.RESOLUTION_NOTE_REQUIRED: (
        "Vui lòng nhập ghi chú kết quả xử lý trước khi đóng cảnh báo."
    ),
    ErrorCode.INVALID_ASSIGNEE: "Người phụ trách không hợp lệ.",
    ErrorCode.ATTACHMENT_LIMIT_REACHED: "Đã đạt số ảnh đính kèm tối đa.",
    ErrorCode.ATTACHMENT_NOT_FOUND: "Không tìm thấy tệp đính kèm.",
    ErrorCode.JOURNAL_NOT_FOUND: "Không tìm thấy nhật ký.",
    ErrorCode.JOURNAL_TYPE_LOCKED: (
        "Không thể đổi loại, vườn hoặc trạm của nhật ký thay bẫy đã tạo phiên bẫy."
    ),
    ErrorCode.TRAP_SESSION_HAS_IMAGES: (
        "Phiên bẫy do nhật ký này tạo đã có ảnh, không thể xóa nhật ký."
    ),
    ErrorCode.MAINTENANCE_NOT_FOUND: "Không tìm thấy bản ghi bảo trì.",
    ErrorCode.REPORT_NOT_FOUND: "Không tìm thấy báo cáo.",
    ErrorCode.REPORT_FILE_NOT_FOUND: "Tệp báo cáo không còn trong kho lưu trữ.",
    ErrorCode.NOTIFICATION_NOT_FOUND: "Không tìm thấy thông báo.",
}

_missing_messages = set(ErrorCode) - ERROR_MESSAGES.keys()
if _missing_messages:
    raise RuntimeError(f"ERROR_MESSAGES is missing: {sorted(_missing_messages)}")

STATUS_ERROR_CODES: dict[int, ErrorCode] = {
    HTTPStatus.BAD_REQUEST: ErrorCode.BAD_REQUEST,
    HTTPStatus.UNAUTHORIZED: ErrorCode.AUTHENTICATION_REQUIRED,
    HTTPStatus.FORBIDDEN: ErrorCode.PERMISSION_DENIED,
    HTTPStatus.NOT_FOUND: ErrorCode.RESOURCE_NOT_FOUND,
    HTTPStatus.METHOD_NOT_ALLOWED: ErrorCode.METHOD_NOT_ALLOWED,
    HTTPStatus.CONFLICT: ErrorCode.CONFLICT,
    HTTPStatus.REQUEST_ENTITY_TOO_LARGE: ErrorCode.PAYLOAD_TOO_LARGE,
    HTTPStatus.UNSUPPORTED_MEDIA_TYPE: ErrorCode.UNSUPPORTED_MEDIA_TYPE,
    HTTPStatus.UNPROCESSABLE_ENTITY: ErrorCode.VALIDATION_ERROR,
    HTTPStatus.INTERNAL_SERVER_ERROR: ErrorCode.INTERNAL_SERVER_ERROR,
    HTTPStatus.NOT_IMPLEMENTED: ErrorCode.NOT_IMPLEMENTED,
    HTTPStatus.SERVICE_UNAVAILABLE: ErrorCode.SERVICE_UNAVAILABLE,
}


def parse_error_code(code: str) -> ErrorCode | None:
    """Return the catalogued ``ErrorCode`` for ``code`` or ``None``."""
    try:
        return ErrorCode(code)
    except ValueError:
        return None


def error_code_for_status(status_code: int) -> ErrorCode:
    """Return the generic error code for an HTTP error status."""
    if status_code in STATUS_ERROR_CODES:
        return STATUS_ERROR_CODES[status_code]
    if status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return ErrorCode.INTERNAL_SERVER_ERROR
    return ErrorCode.HTTP_ERROR


class ErrorDetail(BaseModel):
    """One problem in ``error.details``. Unknown keys are dropped (no input echo)."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    field: str | None = Field(default=None, description="Dotted field path, e.g. farmId.")
    location: str | None = Field(default=None, description="body, query, path, header...")
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$", max_length=64)
    message: str = Field(max_length=500)


ErrorDetailInput = ErrorDetail | Mapping[str, Any]


class AppException(Exception):
    """Base class for every error intentionally returned to API clients."""

    status_code: ClassVar[int] = HTTPStatus.INTERNAL_SERVER_ERROR
    default_error_code: ClassVar[ErrorCode] = ErrorCode.INTERNAL_SERVER_ERROR
    default_headers: ClassVar[Mapping[str, str] | None] = None

    def __init__(
        self,
        error_code: ErrorCode | None = None,
        message: str | None = None,
        *,
        details: Sequence[ErrorDetailInput] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.error_code: ErrorCode = error_code or self.default_error_code
        self.message = message or ERROR_MESSAGES[self.error_code]
        self.details = list(details) if details else []
        merged = {**(self.default_headers or {}), **(headers or {})}
        self.headers: dict[str, str] | None = merged or None
        super().__init__(self.message)

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(error_code={self.error_code.value!r}, "
            f"status_code={self.status_code})"
        )


class BadRequestException(AppException):
    status_code = HTTPStatus.BAD_REQUEST
    default_error_code = ErrorCode.BAD_REQUEST


class UnauthorizedException(AppException):
    """Missing, invalid or expired credentials. Keeps the Bearer challenge."""

    status_code = HTTPStatus.UNAUTHORIZED
    default_error_code = ErrorCode.AUTHENTICATION_REQUIRED
    default_headers = {"WWW-Authenticate": "Bearer"}


class ForbiddenException(AppException):
    status_code = HTTPStatus.FORBIDDEN
    default_error_code = ErrorCode.PERMISSION_DENIED


class NotFoundException(AppException):
    status_code = HTTPStatus.NOT_FOUND
    default_error_code = ErrorCode.RESOURCE_NOT_FOUND


class ConflictException(AppException):
    status_code = HTTPStatus.CONFLICT
    default_error_code = ErrorCode.CONFLICT


class BusinessValidationException(AppException):
    """Well-formed request that violates a business rule."""

    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    default_error_code = ErrorCode.BUSINESS_RULE_VIOLATION


class TooManyRequestsException(AppException):
    """Rate limit reached; ``Retry-After`` tells the client when to retry."""

    status_code = HTTPStatus.TOO_MANY_REQUESTS
    default_error_code = ErrorCode.TOO_MANY_LOGIN_ATTEMPTS


class InternalServerException(AppException):
    status_code = HTTPStatus.INTERNAL_SERVER_ERROR
    default_error_code = ErrorCode.INTERNAL_SERVER_ERROR


class ServiceUnavailableException(AppException):
    """A dependency is temporarily unavailable; clients may retry later."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    default_error_code = ErrorCode.SERVICE_UNAVAILABLE
    default_headers = {"Retry-After": "5"}
