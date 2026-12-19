"""Centralized FastAPI exception handling.

Every error is rendered by ``configs.responses.error_response`` (see
docs/api/RESPONSE_STANDARD.md). Handled sources:

1. ``AppException`` — status, code, details and headers as raised
   (storage errors subclass it, each with its own status).
2. ``RequestValidationError`` — 422 VALIDATION_ERROR with field paths, no input.
3. Starlette/FastAPI ``HTTPException`` — status and headers (``WWW-Authenticate``,
   ``Allow``, ``Retry-After``) kept; the framework ``detail`` text is not exposed.
4. ``SQLAlchemyError`` — 503 only when the database is unreachable or timed out;
   every other database error is a safe 500 (a duplicate key is not assumed to
   be a 409: services translate the errors they expect).
5. Any other ``Exception`` — 500 with a safe message; traceback in logs only.

Call ``register_exception_handlers(app)`` once in the application factory.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from loguru import logger
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from configs.database import classify_database_error
from configs.exceptions import (
    AppException,
    ErrorCode,
    ErrorDetail,
    error_code_for_status,
)
from configs.responses import error_response, get_request_id

_REGISTERED_FLAG = "exception_handlers_registered"
_DB_UNAVAILABLE_REASONS = frozenset({"unreachable", "timeout"})
_NON_CODE_CHARS = re.compile(r"[^A-Z0-9_]+")


def _log_handled_error(
    request: Request, *, status_code: int, code: str, exc: BaseException
) -> None:
    """Log one line per handled error; 5xx include the traceback (cause chain).

    Only method, path (no query string), status, code and request id are logged;
    never request bodies, headers, tokens or ``details``.
    """
    template = "Request failed | method={} | path={} | status={} | code={} | exception={}"
    fields = (
        request.method,
        request.url.path,
        status_code,
        code,
        type(exc).__name__,
    )
    bound = logger.bind(request_id=get_request_id(request), error_code=code, status=status_code)
    if status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
        bound.opt(exception=exc).error(template, *fields)
    else:
        bound.info(template, *fields)


# ======================================================
# Handlers
# ======================================================


async def app_exception_handler(request: Request, exc: Exception) -> Response:
    """Render an ``AppException`` with its own status, code and details."""
    assert isinstance(exc, AppException)
    _log_handled_error(request, status_code=exc.status_code, code=exc.error_code, exc=exc)
    return error_response(
        exc.error_code,
        exc.message,
        exc.status_code,
        request=request,
        details=exc.details,
        headers=exc.headers,
    )


def _format_validation_errors(errors: Sequence[Any]) -> list[ErrorDetail]:
    """Keep location/field/code/message only; drop ``input``, ``ctx`` and ``url``
    (they may hold raw client values such as passwords)."""
    formatted: list[ErrorDetail] = []
    for error in errors:
        loc = [str(part) for part in error.get("loc", ())]
        location = loc[0] if loc else "body"
        error_type = str(error.get("type") or "invalid").upper()
        formatted.append(
            ErrorDetail(
                location=location,
                field=".".join(loc[1:]) or location,
                code=_NON_CODE_CHARS.sub("_", error_type).strip("_")[:64] or "INVALID",
                message=str(error.get("msg") or "Invalid value.")[:500],
            )
        )
    return formatted


async def request_validation_exception_handler(request: Request, exc: Exception) -> Response:
    """Render FastAPI request validation errors as 422 VALIDATION_ERROR."""
    assert isinstance(exc, RequestValidationError)
    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    _log_handled_error(request, status_code=status_code, code=ErrorCode.VALIDATION_ERROR, exc=exc)
    return error_response(
        ErrorCode.VALIDATION_ERROR,
        None,
        status_code,
        request=request,
        details=_format_validation_errors(exc.errors()),
    )


async def http_exception_handler(request: Request, exc: Exception) -> Response:
    """Render Starlette/FastAPI ``HTTPException`` (incl. routing 404/405 and
    ``HTTPBearer`` 401), keeping headers such as ``WWW-Authenticate``/``Allow``.

    ``detail`` is not exposed: framework texts are English/internal; services
    should raise ``AppException`` to send a specific code and message.
    """
    assert isinstance(exc, StarletteHTTPException)
    status_code = exc.status_code
    if status_code < HTTPStatus.BAD_REQUEST:
        return Response(status_code=status_code, headers=exc.headers)

    code = error_code_for_status(status_code)
    _log_handled_error(request, status_code=status_code, code=code, exc=exc)
    return error_response(code, None, status_code, request=request, headers=exc.headers)


async def database_exception_handler(request: Request, exc: Exception) -> Response:
    """503 when PostgreSQL is unreachable/timed out or the pool is exhausted; else 500."""
    assert isinstance(exc, SQLAlchemyError)
    unavailable = isinstance(exc, PoolTimeoutError) or (
        classify_database_error(exc) in _DB_UNAVAILABLE_REASONS
    )
    if not unavailable:
        return await unhandled_exception_handler(request, exc)
    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    code = ErrorCode.DATABASE_UNAVAILABLE
    _log_handled_error(request, status_code=status_code, code=code, exc=exc)
    return error_response(code, None, status_code, request=request, headers={"Retry-After": "5"})


async def unhandled_exception_handler(request: Request, exc: Exception) -> Response:
    """Render any unexpected error as a safe 500; the traceback goes to logs."""
    status_code = HTTPStatus.INTERNAL_SERVER_ERROR
    code = ErrorCode.INTERNAL_SERVER_ERROR
    _log_handled_error(request, status_code=status_code, code=code, exc=exc)
    return error_response(code, None, status_code, request=request)


# ======================================================
# Unhandled-exception middleware
# ======================================================


class UnhandledExceptionMiddleware:
    """Turn unexpected errors into the 500 envelope and log them exactly once.

    Starlette's ``ServerErrorMiddleware`` re-raises after calling the 500
    handler, so the server logs the same traceback a second time. This pure ASGI
    middleware sits inside it and does not re-raise once the 500 is sent. If the
    response already started (streaming), the error is re-raised so the server
    aborts the connection; ``ServerErrorMiddleware`` then remains the fallback.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            if response_started:
                raise
            response = await unhandled_exception_handler(Request(scope), exc)
            await response(scope, receive, send)


# ======================================================
# Registration
# ======================================================


def register_exception_handlers(app: FastAPI) -> None:
    """Register all centralized handlers on ``app``; safe to call twice.

    Call it in the app factory before adding other middleware so that
    correlation/CORS middleware added later wrap the error responses.
    """
    if getattr(app.state, _REGISTERED_FLAG, False):
        return

    app.add_exception_handler(AppException, app_exception_handler)
    app.add_exception_handler(RequestValidationError, request_validation_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(SQLAlchemyError, database_exception_handler)
    # Fallback for errors raised outside UnhandledExceptionMiddleware.
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.add_middleware(UnhandledExceptionMiddleware)

    setattr(app.state, _REGISTERED_FLAG, True)
