"""Image URL generation and resolution for the signed image proxy (OD-10).

Business modules call ``ImageUrlService.url_for(bucket, key)`` when they build a
response for a record the user may read; the URL is absolute
(``PUBLIC_BASE_URL`` + ``API_V1_PREFIX`` + ``/images/<token>``), short-lived and
never stored. The request ``Host`` / ``X-Forwarded-Host`` headers are not used.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus

from configs.exceptions import AppException, ErrorCode, ServiceUnavailableException
from configs.settings import Settings
from src.modules.images.tokens import (
    ALLOWED_PREFIXES,
    ImageScope,
    ImageTokenError,
    ImageTokenSigner,
)
from src.utils.clock import Clock, utc_now


class ImageTokenRejected(AppException):
    status_code = HTTPStatus.FORBIDDEN
    default_error_code = ErrorCode.IMAGE_TOKEN_INVALID


@dataclass(frozen=True, slots=True)
class ResolvedImage:
    bucket: str
    key: str
    content_type: str
    max_age: int


class ImageUrlService:
    def __init__(self, settings: Settings, *, clock: Clock = utc_now) -> None:
        self._clock = clock
        self._base = f"{settings.PUBLIC_BASE_URL}{settings.API_V1_PREFIX}/images/"
        self._buckets = {
            ImageScope.ORIGINALS: settings.MINIO_BUCKET_ORIGINALS,
            ImageScope.DETECTIONS: settings.MINIO_BUCKET_DETECTIONS,
            ImageScope.ATTACHMENTS: settings.MINIO_BUCKET_ORIGINALS,
        }
        secret = settings.IMAGE_URL_SECRET
        # Image URLs exist only for logged-in readers: without demo authentication the
        # secret is not validated (it may be a placeholder), so it is never used.
        self._signer = (
            None
            if secret is None or not settings.DEMO_AUTH_ENABLED
            else ImageTokenSigner(
                secret.get_secret_value().encode(), settings.IMAGE_URL_TTL_SECONDS
            )
        )

    def _require_signer(self) -> ImageTokenSigner:
        if self._signer is None:
            raise ServiceUnavailableException(ErrorCode.SERVICE_UNAVAILABLE)
        return self._signer

    def url_for(self, bucket: str, key: str) -> str:
        """Absolute short-lived URL of an image object (trap image, sample, annotated
        image or image attachment); the scope is chosen by bucket and key prefix."""
        scope = next(
            (
                candidate
                for candidate, scope_bucket in self._buckets.items()
                if scope_bucket == bucket and key.startswith(ALLOWED_PREFIXES[candidate])
            ),
            None,
        )
        if scope is None:
            raise ValueError("object cannot be exposed through the image proxy")
        token, _ = self._require_signer().sign(scope, key, now=self._clock())
        return self._base + token

    def maybe_url(self, bucket: str | None, key: str | None) -> str | None:
        return None if bucket is None or key is None else self.url_for(bucket, key)

    def resolve(self, token: str, *, now: datetime | None = None) -> ResolvedImage:
        moment = now or self._clock()
        try:
            ref = self._require_signer().verify(token, now=moment)
        except ImageTokenError as exc:
            code = ErrorCode.IMAGE_TOKEN_EXPIRED if exc.expired else ErrorCode.IMAGE_TOKEN_INVALID
            raise ImageTokenRejected(code) from exc
        remaining = max(1, ref.expires_at - int(moment.timestamp()))
        return ResolvedImage(
            bucket=self._buckets[ref.scope],
            key=ref.key,
            content_type=ref.content_type,
            max_age=remaining,
        )
