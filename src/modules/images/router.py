"""IMG-01: ``GET /images/{token}`` streams one image object from private MinIO.

No ``Authorization`` header is needed (``<img src>`` cannot send one): the
signed token is the capability, minted only in responses to authenticated
requests. Responses are ``private`` cacheable until the token expires, never
shared caches; the browser is never redirected to the MinIO host. The token is
redacted from the access log (``RequestIDMiddleware``).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path
from starlette.responses import StreamingResponse

from configs.exceptions import ErrorCode, NotFoundException
from configs.responses import error_responses
from src.core.dependencies import StorageDep
from src.core.streaming import ClosingStreamingResponse
from src.infrastructure.storage.exceptions import StorageObjectNotFoundError
from src.modules.images.dependencies import ImageUrlDep

router = APIRouter(tags=["images"])


@router.get(
    "/images/{token}",
    summary="Ảnh qua token ký ngắn hạn (không cần Authorization)",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"image/jpeg": {}, "image/png": {}}, "description": "Ảnh"},
        **error_responses(403, 404, 503),
    },
)
async def get_image(
    token: Annotated[str, Path(max_length=800)],
    images: ImageUrlDep,
    storage: StorageDep,
) -> StreamingResponse:
    resolved = images.resolve(token)
    try:
        info = await storage.stat_object(resolved.bucket, resolved.key)
    except StorageObjectNotFoundError as exc:
        raise NotFoundException(ErrorCode.IMAGE_NOT_FOUND) from exc
    headers = {
        "Cache-Control": f"private, max-age={resolved.max_age}",
        "Content-Length": str(info.size),
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cross-Origin-Resource-Policy": "cross-origin",
    }
    chunks = storage.stream_object(resolved.bucket, resolved.key)
    return ClosingStreamingResponse(chunks, media_type=resolved.content_type, headers=headers)
