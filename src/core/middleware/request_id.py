"""Request id and access log middleware (pure ASGI).

- Accepts a client ``X-Request-ID`` only if it is 1-128 characters of
  ``[A-Za-z0-9._:-]``; otherwise a new UUID4 hex id is generated.
- Stores the id in ``request.state.request_id``, in a context variable and in
  every Loguru line of the request; returns it in the ``X-Request-ID`` header.
- Writes one access line per request: method, path (no query string), status,
  duration. Health probes are logged at DEBUG to keep logs readable. The signed
  token of image URLs (``/images/<token>``) is redacted: it is a capability.
"""

from __future__ import annotations

import re
import time
import uuid

from loguru import logger
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.core.request_context import reset_request_id, set_request_id

REQUEST_ID_HEADER = "X-Request-ID"
MAX_REQUEST_ID_LENGTH = 128
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_QUIET_PATH_PREFIX = "/health/"
_IMAGE_TOKEN = re.compile(r"(/images/)[^/]+")


def loggable_path(path: str) -> str:
    """Path for the access log, with image URL tokens redacted."""
    return _IMAGE_TOKEN.sub(r"\1<redacted>", path)


def resolve_request_id(candidate: str | None) -> str:
    """Return ``candidate`` if it is a safe request id, else a new one."""
    if candidate and _VALID_REQUEST_ID.fullmatch(candidate):
        return candidate
    return uuid.uuid4().hex


class RequestIDMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = None
        for name, value in scope.get("headers", ()):
            if name == b"x-request-id":
                incoming = value.decode("latin-1")
                break
        request_id = resolve_request_id(incoming)
        scope.setdefault("state", {})["request_id"] = request_id

        status_code = 500
        started = time.perf_counter()

        async def send_with_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        token = set_request_id(request_id)
        try:
            with logger.contextualize(request_id=request_id):
                try:
                    await self.app(scope, receive, send_with_id)
                finally:
                    path: str = scope.get("path", "")
                    duration_ms = round((time.perf_counter() - started) * 1000, 2)
                    level = "DEBUG" if path.startswith(_QUIET_PATH_PREFIX) else "INFO"
                    logger.log(
                        level,
                        "{} {} -> {} ({} ms)",
                        scope.get("method", "-"),
                        loggable_path(path),
                        status_code,
                        duration_ms,
                    )
        finally:
            reset_request_id(token)
