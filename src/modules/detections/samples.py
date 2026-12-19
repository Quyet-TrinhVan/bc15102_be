"""Trusted catalog of the demo sample images (DET-01, OD-03 / BE-07 D04).

The samples are the Project Owner's real trap photos from ``datasets/test/images``,
uploaded by the explicit command ``python -m scripts.import_sample_images`` into the
private originals bucket:

- objects ``samples/<sha256>.<jpg|png>`` (content-addressed: re-importing the same
  photo maps to the same key, nothing is overwritten with different content);
- one manifest ``samples/manifest.json`` listing them (no database table).

A sample id is derived from the content hash (``smp-`` + 16 hex digits), never from
the file name, which is display text only. Clients send a sample id; the object key
always comes from this catalog. Bytes read back are checked against the manifest
SHA-256. No prediction, label or expected count is stored: a sample has no
ground truth and no station or capture time of its own.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Any

from loguru import logger

from configs.exceptions import AppException, ErrorCode, NotFoundException
from src.infrastructure.storage.exceptions import StorageObjectNotFoundError
from src.infrastructure.storage.minio_storage import MinioStorage

SAMPLE_PREFIX = "samples/"
MANIFEST_KEY = "samples/manifest.json"
MANIFEST_VERSION = 1
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_ID_RE = re.compile(r"^smp-[0-9a-f]{16}$")
_EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png"}


class SampleUnavailable(AppException):
    status_code = 503
    default_error_code = ErrorCode.SAMPLE_UNAVAILABLE


@dataclass(frozen=True, slots=True)
class SampleEntry:
    id: str
    sha256: str
    key: str
    file_name: str
    content_type: str
    size_bytes: int
    width: int
    height: int


def sample_id_for(sha256: str) -> str:
    return f"smp-{sha256[:16]}"


def object_key_for(sha256: str, content_type: str) -> str:
    return f"{SAMPLE_PREFIX}{sha256}.{_EXTENSIONS[content_type]}"


def _entry(raw: Any) -> SampleEntry:
    if not isinstance(raw, dict):
        raise ValueError("entry must be an object")
    entry = SampleEntry(
        id=str(raw["id"]),
        sha256=str(raw["sha256"]),
        key=str(raw["key"]),
        file_name=str(raw["file_name"])[:255],
        content_type=str(raw["content_type"]),
        size_bytes=int(raw["size_bytes"]),
        width=int(raw["width"]),
        height=int(raw["height"]),
    )
    if (
        not _SHA_RE.fullmatch(entry.sha256)
        or entry.content_type not in _EXTENSIONS
        or entry.id != sample_id_for(entry.sha256)
        or entry.key != object_key_for(entry.sha256, entry.content_type)
        or min(entry.size_bytes, entry.width, entry.height) <= 0
    ):
        raise ValueError("inconsistent sample entry")
    return entry


def parse_manifest(data: bytes) -> list[SampleEntry]:
    """Strictly validated manifest entries (raises ``ValueError``)."""
    document = json.loads(data.decode("utf-8"))
    if not isinstance(document, dict) or document.get("version") != MANIFEST_VERSION:
        raise ValueError("unsupported manifest")
    raw_entries = document.get("samples")
    if not isinstance(raw_entries, list):
        raise ValueError("samples must be a list")
    entries = [_entry(item) for item in raw_entries]
    if len({entry.id for entry in entries}) != len(entries):
        raise ValueError("duplicate sample id")
    return entries


def render_manifest(entries: list[SampleEntry]) -> bytes:
    ordered = sorted(entries, key=lambda entry: (entry.file_name, entry.id))
    document = {"version": MANIFEST_VERSION, "samples": [asdict(entry) for entry in ordered]}
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


class SampleCatalog:
    def __init__(self, storage: MinioStorage, bucket: str) -> None:
        self._storage = storage
        self._bucket = bucket

    @property
    def bucket(self) -> str:
        return self._bucket

    async def load(self) -> list[SampleEntry]:
        """Catalog entries; empty when no sample was imported yet."""
        try:
            data = await self._storage.get_bytes(self._bucket, MANIFEST_KEY)
        except StorageObjectNotFoundError:
            return []
        try:
            return parse_manifest(data)
        except (ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
            logger.error("Sample manifest is invalid ({})", type(exc).__name__)
            raise SampleUnavailable() from exc

    async def get(self, sample_id: str) -> SampleEntry:
        if _ID_RE.fullmatch(sample_id):
            for entry in await self.load():
                if entry.id == sample_id:
                    return entry
        raise NotFoundException(ErrorCode.SAMPLE_NOT_FOUND)

    async def read(self, entry: SampleEntry) -> bytes:
        """Bytes of a sample, verified against the catalog SHA-256."""
        try:
            data = await self._storage.get_bytes(self._bucket, entry.key)
        except StorageObjectNotFoundError as exc:
            logger.error("Sample object missing: key={}", entry.key)
            raise SampleUnavailable() from exc
        if hashlib.sha256(data).hexdigest() != entry.sha256:
            logger.error("Sample object does not match its catalog digest: key={}", entry.key)
            raise SampleUnavailable()
        return data
