"""Short-lived signed image tokens (OD-10). Pure functions, no I/O.

A token is a bearer *capability* to read one image object until it expires. It
is not a login session: it stays valid until its expiry even after logout (no
revocation list in the demo), so its lifetime is short (``IMAGE_URL_TTL_SECONDS``).

Format: ``v1.<payload>.<signature>`` (base64url, no padding), where
``payload = "<scope>|<expires unix>|<object key>"`` and
``signature = HMAC-SHA256(IMAGE_URL_SECRET, "agriguard-image-v1." + payload)``.

Only objects of the allowed scopes can be signed or read: original trap images
and samples in the originals bucket, annotated images in the detections bucket,
image attachments of alerts/journals (``attachments/`` in the originals bucket,
BE-08), JPEG or PNG only. Reports and any other object are never reachable.
Clients never choose a bucket or key: tokens are minted by the backend for
records the user is allowed to read. The signature is checked before
anything in the payload is trusted, and the expiry only after the signature.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from src.infrastructure.storage.exceptions import InvalidObjectKeyError
from src.infrastructure.storage.keys import validate_object_key

_PURPOSE = b"agriguard-image-v1."
_VERSION = "v1"
_MAX_TOKEN_LENGTH = 800
_TOKEN_RE = re.compile(r"^v1\.([A-Za-z0-9_-]{8,700})\.([A-Za-z0-9_-]{43})$")
CONTENT_TYPES: dict[str, str] = {"jpg": "image/jpeg", "png": "image/png"}


class ImageScope(StrEnum):
    """Bucket role of a signed object (the bucket name itself is never in the token)."""

    ORIGINALS = "o"
    DETECTIONS = "d"
    ATTACHMENTS = "a"


ALLOWED_PREFIXES: dict[ImageScope, tuple[str, ...]] = {
    ImageScope.ORIGINALS: ("trap-images/", "samples/"),
    ImageScope.DETECTIONS: ("annotated/",),
    ImageScope.ATTACHMENTS: ("attachments/",),
}


class ImageTokenError(Exception):
    """Token rejected. ``expired`` is only set for an authentic, expired token."""

    def __init__(self, *, expired: bool = False) -> None:
        super().__init__("expired" if expired else "invalid")
        self.expired = expired


@dataclass(frozen=True, slots=True)
class ImageRef:
    scope: ImageScope
    key: str
    expires_at: int

    @property
    def content_type(self) -> str:
        return CONTENT_TYPES[self.key.rsplit(".", 1)[1]]


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def check_scope(scope: ImageScope, key: str) -> None:
    """Raise ``ImageTokenError`` unless ``key`` is an image object of ``scope``."""
    try:
        validate_object_key(key)
    except InvalidObjectKeyError as exc:
        raise ImageTokenError() from exc
    extension = key.rsplit(".", 1)[-1] if "." in key else ""
    if not key.startswith(ALLOWED_PREFIXES[scope]) or extension not in CONTENT_TYPES:
        raise ImageTokenError()


class ImageTokenSigner:
    def __init__(self, secret: bytes, ttl_seconds: int) -> None:
        if len(secret) < 32:
            raise ValueError("image token secret too short")
        self._secret = secret
        self._ttl = ttl_seconds

    @property
    def ttl_seconds(self) -> int:
        return self._ttl

    def _signature(self, payload: str) -> str:
        mac = hmac.new(self._secret, _PURPOSE + payload.encode("ascii"), hashlib.sha256)
        return _b64encode(mac.digest())

    def sign(self, scope: ImageScope, key: str, *, now: datetime) -> tuple[str, datetime]:
        check_scope(scope, key)
        expires = int(now.timestamp()) + self._ttl
        payload = _b64encode(f"{scope.value}|{expires}|{key}".encode())
        token = f"{_VERSION}.{payload}.{self._signature(payload)}"
        if len(token) > _MAX_TOKEN_LENGTH:
            raise ImageTokenError()
        return token, datetime.fromtimestamp(expires, UTC)

    def verify(self, token: str, *, now: datetime) -> ImageRef:
        if len(token) > _MAX_TOKEN_LENGTH:
            raise ImageTokenError()
        match = _TOKEN_RE.fullmatch(token)
        if match is None:
            raise ImageTokenError()
        payload, signature = match.groups()
        if not hmac.compare_digest(signature, self._signature(payload)):
            raise ImageTokenError()
        try:
            scope_text, expires_text, key = _b64decode(payload).decode("utf-8").split("|", 2)
            scope = ImageScope(scope_text)
            expires = int(expires_text)
        except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
            raise ImageTokenError() from exc
        check_scope(scope, key)
        if now.timestamp() >= expires:
            raise ImageTokenError(expired=True)
        return ImageRef(scope=scope, key=key, expires_at=expires)
