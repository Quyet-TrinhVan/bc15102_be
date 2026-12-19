"""Typed results returned by the storage adapter (no SDK types leak out)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal


@dataclass(frozen=True, slots=True)
class StoredObject:
    """Result of a successful upload."""

    bucket: str
    key: str
    size: int
    content_type: str
    sha256: str
    etag: str | None


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    """Metadata of an existing object."""

    bucket: str
    key: str
    size: int
    content_type: str | None
    etag: str | None
    last_modified: datetime | None
    sha256: str | None


@dataclass(frozen=True, slots=True)
class PresignedUrl:
    """Short-lived GET URL; generated per response, never stored."""

    url: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class StorageHealth:
    """Readiness of MinIO and of each required bucket. ``reason`` is a stable code."""

    status: Literal["up", "down"]
    latency_ms: float
    buckets: dict[str, bool] = field(default_factory=dict)
    reason: str | None = None
