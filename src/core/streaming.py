"""Streaming response that always closes its storage stream."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send


class ClosingStreamingResponse(StreamingResponse):
    """Close the storage stream whatever ends the response: completion, client
    disconnect, a stream error or cancellation (the HTTP connection to MinIO is
    released by ``MinioStorage.stream_object``'s ``finally``)."""

    def __init__(
        self, chunks: AsyncGenerator[bytes, None], *, media_type: str, headers: dict[str, str]
    ) -> None:
        super().__init__(chunks, media_type=media_type, headers=headers)
        self._chunks = chunks

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._chunks.aclose()
