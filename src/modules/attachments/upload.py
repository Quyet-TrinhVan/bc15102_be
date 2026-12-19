"""HTTP helper for one-file ``multipart/form-data`` attachment uploads (router layer).

The request size is checked from ``Content-Length`` before the body is parsed;
the parser accepts exactly one part named ``file`` (plus nothing else). JSON or
``data:`` URL bodies are refused: the browser sends the file itself.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request, status
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException

from configs.exceptions import AppException, ErrorCode
from configs.settings import Settings
from src.infrastructure.inference.exceptions import ImageTooLargeError
from src.modules.common import field_invalid

FORM_OVERHEAD_BYTES = 64 * 1024

UPLOAD_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {
                            "type": "string",
                            "format": "binary",
                            "description": "Ảnh JPEG/PNG (kiểm tra theo nội dung), "
                            "tối đa MAX_UPLOAD_SIZE_MB.",
                        }
                    },
                }
            }
        },
    }
}


class LengthRequired(AppException):
    status_code = status.HTTP_411_LENGTH_REQUIRED
    default_error_code = ErrorCode.UPLOAD_SIZE_REQUIRED


async def read_image_upload(request: Request, settings: Settings) -> tuple[bytes, str | None]:
    """Return ``(bytes, client file name)`` of the single uploaded file."""
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        raise LengthRequired()
    if int(length) > settings.max_upload_size_bytes + FORM_OVERHEAD_BYTES:
        raise ImageTooLargeError(message="Ảnh vượt quá dung lượng cho phép.")
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise field_invalid(ErrorCode.VALIDATION_ERROR, "file", "Gửi ảnh bằng multipart/form-data.")
    try:
        form = await request.form(max_files=1, max_fields=1, max_part_size=1024)
    except MultiPartException as exc:
        raise field_invalid(
            ErrorCode.VALIDATION_ERROR, "file", "Dữ liệu multipart không hợp lệ."
        ) from exc
    items = form.multi_items()
    if len(items) != 1 or items[0][0] != "file" or not isinstance(items[0][1], UploadFile):
        raise field_invalid(
            ErrorCode.VALIDATION_ERROR, "file", "Gửi đúng một tệp ảnh trong trường file."
        )
    upload = items[0][1]
    try:
        data = await upload.read(settings.max_upload_size_bytes + 1)
    finally:
        await upload.close()
    if len(data) > settings.max_upload_size_bytes:
        raise ImageTooLargeError(message="Ảnh vượt quá dung lượng cho phép.")
    return data, upload.filename
