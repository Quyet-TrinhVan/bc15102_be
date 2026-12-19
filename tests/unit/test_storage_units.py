"""UNIT: object keys, error translation, policy (no MinIO)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from minio.error import S3Error, ServerError
from urllib3.exceptions import (
    MaxRetryError,
    NewConnectionError,
    ProtocolError,
    ReadTimeoutError,
)

from src.infrastructure.storage.bootstrap import build_app_policy
from src.infrastructure.storage.exceptions import (
    InvalidObjectKeyError,
    StorageBucketNotFoundError,
    StorageConfigurationError,
    StorageError,
    StorageObjectNotFoundError,
    StoragePermissionError,
    StorageTimeoutError,
    StorageUnavailableError,
)
from src.infrastructure.storage.keys import generate_object_key, validate_object_key
from src.infrastructure.storage.minio_storage import (
    MinioStorage,
    health_reason,
    translate_storage_error,
)
from tests.support import unit_settings

pytestmark = pytest.mark.unit


def _s3_error(code: str) -> S3Error:
    return S3Error(Mock(), code, "message", "resource", "request-id", "host-id")


def test_generate_object_key_format() -> None:
    key = generate_object_key("originals", ".JPG", now=datetime(2026, 3, 5, tzinfo=UTC))
    assert re.fullmatch(r"originals/2026/03/[0-9a-f]{32}\.jpg", key)
    assert generate_object_key("originals", "jpg") != generate_object_key("originals", "jpg")
    assert validate_object_key(key) == key


@pytest.mark.parametrize(("category", "ext"), [("../x", "jpg"), ("Orig", "jpg"), ("a", "j/p")])
def test_generate_object_key_rejects_bad_parts(category: str, ext: str) -> None:
    with pytest.raises(InvalidObjectKeyError):
        generate_object_key(category, ext)


@pytest.mark.parametrize(
    "key",
    ["", "/abs", "a/../b", "a//b", "a/./b", "dir/", "a/b c", "a\\b", "x" * 600, "a/%2e%2e/b"],
)
def test_validate_object_key_rejects_unsafe_keys(key: str) -> None:
    with pytest.raises(InvalidObjectKeyError):
        validate_object_key(key)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_s3_error("NoSuchBucket"), StorageBucketNotFoundError),
        (_s3_error("NoSuchKey"), StorageObjectNotFoundError),
        (_s3_error("ResourceNotFound"), StorageObjectNotFoundError),
        (_s3_error("AccessDenied"), StoragePermissionError),
        (_s3_error("InvalidAccessKeyId"), StoragePermissionError),
        (_s3_error("SignatureDoesNotMatch"), StoragePermissionError),
        (_s3_error("SomethingElse"), StorageError),
        (ServerError("boom", 503), StorageUnavailableError),
        (
            MaxRetryError(Mock(), "/", NewConnectionError(Mock(), "refused")),
            StorageUnavailableError,
        ),
        (MaxRetryError(Mock(), "/", ReadTimeoutError(Mock(), "/", "t")), StorageTimeoutError),
        (NewConnectionError(Mock(), "refused"), StorageUnavailableError),
        (ReadTimeoutError(Mock(), "/", "slow"), StorageTimeoutError),
        (ProtocolError("reset"), StorageUnavailableError),
        (ConnectionRefusedError(), StorageUnavailableError),
        (TimeoutError(), StorageTimeoutError),
    ],
)
def test_translate_storage_error(exc: BaseException, expected: type[StorageError]) -> None:
    assert type(translate_storage_error(exc)) is expected


def test_storage_errors_have_distinct_http_statuses() -> None:
    assert StorageUnavailableError.status_code == 503
    assert StorageTimeoutError.status_code == 503
    assert StorageObjectNotFoundError.status_code == 404
    assert StoragePermissionError.status_code == 500
    assert StorageBucketNotFoundError.status_code == 500
    assert InvalidObjectKeyError.status_code == 400
    assert StorageUnavailableError().headers == {"Retry-After": "5"}


def test_health_reasons() -> None:
    assert health_reason(StorageTimeoutError()) == "timeout"
    assert health_reason(StorageUnavailableError()) == "unreachable"
    assert health_reason(StoragePermissionError()) == "permission_denied"
    assert health_reason(StorageBucketNotFoundError()) == "bucket_missing"
    assert health_reason(StorageError()) == "storage_error"


def test_app_policy_is_limited_to_agriguard_buckets() -> None:
    policy = build_app_policy(("b1", "b2"))
    actions = {a for statement in policy["Statement"] for a in statement["Action"]}
    resources = {r for statement in policy["Statement"] for r in statement["Resource"]}
    assert all(statement["Effect"] == "Allow" for statement in policy["Statement"])
    assert resources == {
        "arn:aws:s3:::b1",
        "arn:aws:s3:::b2",
        "arn:aws:s3:::b1/*",
        "arn:aws:s3:::b2/*",
    }
    assert not any(a in actions for a in ("s3:*", "s3:DeleteBucket", "s3:CreateBucket"))
    assert not any(a.startswith("admin:") for a in actions)


def test_presign_requires_public_endpoint_and_valid_ttl() -> None:
    no_public = MinioStorage(unit_settings(MINIO_PUBLIC_ENDPOINT=None))
    with pytest.raises(StorageConfigurationError):
        no_public.generate_presigned_get_url("agriguard-originals", "a/b.jpg")
    storage = MinioStorage(unit_settings(MINIO_PRESIGNED_URL_TTL_SECONDS=600))
    for ttl in (0, 601):
        with pytest.raises(StorageConfigurationError):
            storage.generate_presigned_get_url("agriguard-originals", "a/b.jpg", ttl_seconds=ttl)
    with pytest.raises(StorageConfigurationError):
        storage.generate_presigned_get_url("other-bucket", "a/b.jpg")
    presigned = storage.generate_presigned_get_url("agriguard-originals", "a/b.jpg", ttl_seconds=60)
    assert presigned.url.startswith("http://localhost:9999/agriguard-originals/a/b.jpg?")
    assert "X-Amz-Expires=60" in presigned.url
    assert presigned.expires_at.tzinfo is not None
    storage.close()
    no_public.close()
