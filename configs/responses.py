"""Error response body of the API and the request id it carries.

Success responses are the typed resource itself (camelCase JSON, no wrapper),
because the frontend HTTP client returns the raw body. Error responses keep
the existing envelope and add ``detail``/``errors``, which the frontend reads::

    {
      "success": false,
      "detail": "<message>",
      "errors": {"<field>": "<message>"},          # only for field errors
      "error": {"code", "message", "details": [ErrorDetail], "request_id"},
      "meta": {"request_id", "timestamp"}
    }

Every error response also has the ``X-Request-ID`` header.
See docs/api/RESPONSE_STANDARD.md.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any, Literal

from fastapi import Request
from fastapi.responses import JSONResponse
from loguru import logger
from pydantic import BaseModel, ValidationError

from configs.exceptions import (
    ERROR_MESSAGES,
    ErrorCode,
    ErrorDetail,
    ErrorDetailInput,
    error_code_for_status,
    parse_error_code,
)

REQUEST_ID_HEADER = "X-Request-ID"


def get_request_id(request: Request) -> str:
    """Return the request id set by the request-id middleware (or create one)."""
    request_id = getattr(request.state, "request_id", None)
    if not isinstance(request_id, str) or not request_id:
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
    return request_id


def _normalize_details(details: Sequence[ErrorDetailInput] | None) -> list[ErrorDetail]:
    normalized: list[ErrorDetail] = []
    for item in details or ():
        try:
            detail = item if isinstance(item, ErrorDetail) else ErrorDetail.model_validate(item)
        except ValidationError:
            logger.warning("Dropped an invalid error detail")
            continue
        normalized.append(detail)
    return normalized


def _field_errors(details: Sequence[ErrorDetail]) -> dict[str, str]:
    """First message per field, for the frontend's ``errors`` map."""
    errors: dict[str, str] = {}
    for detail in details:
        if detail.field and detail.field not in errors:
            errors[detail.field] = detail.message
    return errors


def build_error_body(
    code: ErrorCode,
    message: str,
    *,
    request_id: str,
    details: Sequence[ErrorDetail] = (),
) -> dict[str, Any]:
    body: dict[str, Any] = {"success": False, "detail": message}
    field_errors = _field_errors(details)
    if field_errors:
        body["errors"] = field_errors
    body["error"] = {
        "code": code.value,
        "message": message,
        "details": [d.model_dump(exclude_none=True) for d in details],
        "request_id": request_id,
    }
    body["meta"] = {"request_id": request_id, "timestamp": datetime.now(UTC).isoformat()}
    return body


def error_response(
    code: str,
    message: str | None,
    status_code: int,
    *,
    request: Request,
    details: Sequence[ErrorDetailInput] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build the error response. Unknown codes fall back to the status' code."""
    error_code = parse_error_code(code)
    if error_code is None:
        error_code = error_code_for_status(status_code)
        logger.warning("Uncatalogued error code replaced by {}", error_code.value)
        message = None

    request_id = get_request_id(request)
    body = build_error_body(
        error_code,
        message or ERROR_MESSAGES[error_code],
        request_id=request_id,
        details=_normalize_details(details),
    )
    response_headers = {**(headers or {}), REQUEST_ID_HEADER: request_id}
    return JSONResponse(body, status_code=status_code, headers=response_headers)


# ----------------------------------------------------------------------
# OpenAPI documentation of the error body
# ----------------------------------------------------------------------


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail] = []
    request_id: str


class ErrorMeta(BaseModel):
    request_id: str
    timestamp: datetime


class ErrorResponse(BaseModel):
    success: Literal[False] = False
    detail: str
    errors: dict[str, str] | None = None
    error: ErrorBody
    meta: ErrorMeta


def error_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI ``responses`` entries, e.g. ``responses=error_responses(404, 503)``."""
    return {
        status: {"model": ErrorResponse, "description": HTTPStatus(status).phrase}
        for status in status_codes
    }
