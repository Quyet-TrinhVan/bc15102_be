"""REAL_MINIO_INTEGRATION: against the MinIO of the agriguard-test stack.

Requires `docker compose -p agriguard-test --env-file .env.test up -d minio` and
the storage bootstrap. Objects are written under a per-run prefix and deleted
afterwards. Fails (not skips) when MinIO is unavailable.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from minio import Minio
from minio.error import S3Error
from pydantic import SecretStr

from configs.settings import PROJECT_ROOT, Settings
from src.infrastructure.storage.bootstrap import (
    StorageBootstrapError,
    StorageBootstrapSettings,
    bootstrap,
)
from src.infrastructure.storage.exceptions import (
    InvalidObjectKeyError,
    StorageConfigurationError,
    StorageError,
    StorageObjectNotFoundError,
)
from src.infrastructure.storage.keys import generate_object_key
from src.infrastructure.storage.minio_storage import MinioStorage
from tests.support import (
    free_port,
    load_test_env,
    real_settings,
    silent_tcp_server,
    subprocess_env,
)

pytestmark = pytest.mark.real_minio

JPEG_LIKE = b"\xff\xd8\xff\xe0" + os.urandom(2048) + b"\xff\xd9"


@pytest.fixture
def settings() -> Settings:
    return real_settings()


@pytest.fixture
def root() -> StorageBootstrapSettings:
    env = load_test_env()
    return StorageBootstrapSettings(
        _env_file=None,
        MINIO_ROOT_USER=env["MINIO_ROOT_USER"],
        MINIO_ROOT_PASSWORD=env["MINIO_ROOT_PASSWORD"],
    )


@pytest.fixture
async def storage(settings: Settings) -> AsyncIterator[MinioStorage]:
    adapter = MinioStorage(settings)
    health = await adapter.check_health()
    if health.status != "up":
        adapter.close()
        pytest.fail(f"Test MinIO is not ready ({health.reason}); start stack and run bootstrap")
    yield adapter
    adapter.close()


@pytest.fixture
async def run_prefix(storage: MinioStorage, settings: Settings) -> AsyncIterator[str]:
    prefix = f"pytest-{uuid.uuid4().hex[:10]}"
    yield prefix
    # Clean up every object written by this test (all required buckets).
    client = _client(settings, settings.MINIO_ACCESS_KEY, settings.MINIO_SECRET_KEY)
    for bucket in settings.required_buckets():
        for obj in client.list_objects(bucket, prefix=f"{prefix}/", recursive=True):
            if obj.object_name:
                client.remove_object(bucket, obj.object_name)


def _client(settings: Settings, access: SecretStr, secret: SecretStr) -> Minio:
    return Minio(
        settings.MINIO_ENDPOINT,
        access_key=access.get_secret_value(),
        secret_key=secret.get_secret_value(),
        secure=settings.MINIO_SECURE,
        region=settings.MINIO_REGION,
    )


def _key(prefix: str, name: str = "sample.jpg") -> str:
    return f"{prefix}/{uuid.uuid4().hex}-{name}"


def _base_url(settings: Settings) -> str:
    return f"http://{settings.MINIO_ENDPOINT}"


# --------------------------------------------------------------------- health
async def test_health_up_with_every_bucket(storage: MinioStorage, settings: Settings) -> None:
    health = await storage.check_health()
    assert health.status == "up"
    assert health.buckets == dict.fromkeys(settings.required_buckets(), True)


async def test_bucket_exists(storage: MinioStorage, settings: Settings) -> None:
    for bucket in settings.required_buckets():
        assert await storage.bucket_exists(bucket)


async def test_wrong_credentials_reported(settings: Settings) -> None:
    adapter = MinioStorage(
        settings.model_copy(update={"MINIO_SECRET_KEY": SecretStr("wrong-secret-123")})
    )
    health = await adapter.check_health()
    adapter.close()
    assert (health.status, health.reason) == ("down", "permission_denied")


async def test_unreachable_endpoint_reported(settings: Settings) -> None:
    adapter = MinioStorage(
        settings.model_copy(update={"MINIO_ENDPOINT": f"127.0.0.1:{free_port()}"})
    )
    health = await adapter.check_health()
    adapter.close()
    assert (health.status, health.reason) == ("down", "unreachable")


async def test_missing_bucket_reported(settings: Settings, root: StorageBootstrapSettings) -> None:
    """With credentials allowed to see it, a missing bucket is reported as missing."""
    adapter = MinioStorage(
        settings.model_copy(
            update={
                "MINIO_ACCESS_KEY": root.MINIO_ROOT_USER,
                "MINIO_SECRET_KEY": root.MINIO_ROOT_PASSWORD,
                "MINIO_BUCKET_REPORTS": "agriguard-test-missing",
            }
        )
    )
    health = await adapter.check_health()
    adapter.close()
    assert (health.status, health.reason) == ("down", "bucket_missing")
    assert health.buckets["agriguard-test-missing"] is False


async def test_bucket_outside_app_policy_is_permission_denied(settings: Settings) -> None:
    """The app user cannot even probe a bucket its policy does not cover."""
    adapter = MinioStorage(
        settings.model_copy(update={"MINIO_BUCKET_REPORTS": "agriguard-test-missing"})
    )
    health = await adapter.check_health()
    adapter.close()
    assert (health.status, health.reason) == ("down", "permission_denied")


async def test_silent_endpoint_hits_health_timeout(settings: Settings) -> None:
    async with silent_tcp_server() as port:
        adapter = MinioStorage(
            settings.model_copy(
                update={"MINIO_ENDPOINT": f"127.0.0.1:{port}", "MINIO_HEALTH_TIMEOUT_SECONDS": 0.5}
            )
        )
        started = time.perf_counter()
        health = await adapter.check_health()
        adapter.close()
    assert (health.status, health.reason) == ("down", "timeout")
    assert time.perf_counter() - started < 3


# -------------------------------------------------------------------- objects
async def test_put_stat_get_delete_round_trip(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    bucket = settings.MINIO_BUCKET_ORIGINALS
    key = _key(run_prefix)
    stored = await storage.put_bytes(bucket, key, JPEG_LIKE, content_type="image/jpeg")
    assert stored.size == len(JPEG_LIKE)
    assert stored.sha256 == hashlib.sha256(JPEG_LIKE).hexdigest()
    info = await storage.stat_object(bucket, key)
    assert (info.size, info.content_type, info.sha256) == (
        len(JPEG_LIKE),
        "image/jpeg",
        stored.sha256,
    )
    assert info.last_modified is not None and info.last_modified.tzinfo is not None
    assert await storage.get_bytes(bucket, key) == JPEG_LIKE
    assert await storage.object_exists(bucket, key)
    await storage.delete_object(bucket, key)
    assert not await storage.object_exists(bucket, key)


async def test_stream_object_in_chunks(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    data = os.urandom(300_000)
    key = _key(run_prefix, "blob.bin")
    await storage.put_bytes(
        settings.MINIO_BUCKET_DETECTIONS, key, data, content_type="application/octet-stream"
    )
    chunks = [
        c
        async for c in storage.stream_object(
            settings.MINIO_BUCKET_DETECTIONS, key, chunk_size=65536
        )
    ]
    assert len(chunks) >= 5
    assert b"".join(chunks) == data


async def test_put_stream_multipart_from_file(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    size = 12 * 1024 * 1024  # > 5 MiB: exercises multipart upload permissions
    with tempfile.TemporaryFile() as handle:
        digest = hashlib.sha256()
        for _ in range(size // (1024 * 1024)):
            block = os.urandom(1024 * 1024)
            digest.update(block)
            handle.write(block)
        handle.seek(0)
        key = _key(run_prefix, "report.pdf")
        stored = await storage.put_stream(
            settings.MINIO_BUCKET_REPORTS, key, handle, length=size, content_type="application/pdf"
        )
    assert stored.sha256 == digest.hexdigest()
    info = await storage.stat_object(settings.MINIO_BUCKET_REPORTS, key)
    assert info.size == size
    assert info.sha256 == digest.hexdigest()


async def test_put_stream_rejects_wrong_length(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:

    with pytest.raises(StorageError):
        await storage.put_stream(
            settings.MINIO_BUCKET_ORIGINALS,
            _key(run_prefix),
            io.BytesIO(b"abc"),
            length=10,
            content_type="image/jpeg",
        )


async def test_missing_object_errors(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    key = _key(run_prefix, "missing.jpg")
    with pytest.raises(StorageObjectNotFoundError):
        await storage.stat_object(settings.MINIO_BUCKET_ORIGINALS, key)
    with pytest.raises(StorageObjectNotFoundError):
        await storage.get_bytes(settings.MINIO_BUCKET_ORIGINALS, key)
    assert not await storage.object_exists(settings.MINIO_BUCKET_ORIGINALS, key)
    await storage.delete_object(settings.MINIO_BUCKET_ORIGINALS, key)  # idempotent


async def test_generated_keys_are_accepted(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    key = f"{run_prefix}/" + generate_object_key("originals", "jpg")
    await storage.put_bytes(settings.MINIO_BUCKET_ORIGINALS, key, b"x", content_type="image/jpeg")
    assert await storage.object_exists(settings.MINIO_BUCKET_ORIGINALS, key)


async def test_adapter_rejects_foreign_bucket_and_bad_key(
    storage: MinioStorage, settings: Settings
) -> None:
    with pytest.raises(StorageConfigurationError):
        await storage.put_bytes("some-other-bucket", "a/b.jpg", b"x", content_type="image/jpeg")
    with pytest.raises(InvalidObjectKeyError):
        await storage.put_bytes(
            settings.MINIO_BUCKET_ORIGINALS, "../etc/passwd", b"x", content_type="text/plain"
        )


async def test_concurrent_uploads(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    keys = [_key(run_prefix, f"c{i}.jpg") for i in range(24)]
    await asyncio.gather(
        *(
            storage.put_bytes(
                settings.MINIO_BUCKET_ORIGINALS, k, JPEG_LIKE, content_type="image/jpeg"
            )
            for k in keys
        )
    )
    results = await asyncio.gather(
        *(storage.object_exists(settings.MINIO_BUCKET_ORIGINALS, k) for k in keys)
    )
    assert all(results)


async def test_real_blocking_calls_respect_concurrency_limit(
    settings: Settings, run_prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Counts SDK put_object calls running at once against the real server."""
    limited = MinioStorage(settings.model_copy(update={"MINIO_MAX_CONCURRENCY": 3}))
    real_put = limited._client.put_object
    lock = threading.Lock()
    active = 0
    peak = 0

    def counting_put(*args: Any, **kwargs: Any) -> Any:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.02)  # widen the window so overlap is observable
            return real_put(*args, **kwargs)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(limited._client, "put_object", counting_put)
    try:
        await asyncio.gather(
            *(
                limited.put_bytes(
                    settings.MINIO_BUCKET_ORIGINALS,
                    _key(run_prefix, f"p{i}.jpg"),
                    JPEG_LIKE,
                    content_type="image/jpeg",
                )
                for i in range(24)
            )
        )
    finally:
        limited.close()
    assert 1 < peak <= 3


async def test_stream_early_stop_releases_connection_real(
    storage: MinioStorage, settings: Settings, run_prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    bucket = settings.MINIO_BUCKET_DETECTIONS
    key = _key(run_prefix, "big.bin")
    data = os.urandom(1_000_000)
    await storage.put_bytes(bucket, key, data, content_type="application/octet-stream")

    responses: list[Any] = []
    real_get = storage._client.get_object

    def capturing_get(*args: Any, **kwargs: Any) -> Any:
        response = real_get(*args, **kwargs)
        responses.append(response)
        return response

    monkeypatch.setattr(storage._client, "get_object", capturing_get)
    # Many early stops: leaked connections would exhaust the pool / hang.
    for _ in range(40):
        async with contextlib.aclosing(storage.stream_object(bucket, key, chunk_size=8192)) as it:
            async for _chunk in it:
                break
    # Consumer exception mid-stream.
    with pytest.raises(LookupError):
        async with contextlib.aclosing(storage.stream_object(bucket, key, chunk_size=8192)) as it:
            async for _chunk in it:
                raise LookupError("consumer failed")
    assert len(responses) == 41
    assert all(r.closed and r.connection is None for r in responses)
    # The adapter still works normally afterwards.
    assert await storage.get_bytes(bucket, key) == data


# ------------------------------------------------------------- presigned URLs
async def test_presigned_url_is_signed_for_public_endpoint_and_works(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    key = _key(run_prefix)
    await storage.put_bytes(
        settings.MINIO_BUCKET_ORIGINALS, key, JPEG_LIKE, content_type="image/jpeg"
    )
    presigned = storage.generate_presigned_get_url(
        settings.MINIO_BUCKET_ORIGINALS, key, ttl_seconds=120
    )
    assert urlsplit(presigned.url).netloc == settings.MINIO_PUBLIC_ENDPOINT
    async with httpx.AsyncClient(timeout=10) as http:
        response = await http.get(presigned.url)
    assert response.status_code == 200
    assert response.content == JPEG_LIKE
    assert response.headers["content-type"] == "image/jpeg"


async def test_presigned_url_expires(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    key = _key(run_prefix)
    await storage.put_bytes(settings.MINIO_BUCKET_ORIGINALS, key, b"x", content_type="image/jpeg")
    presigned = storage.generate_presigned_get_url(
        settings.MINIO_BUCKET_ORIGINALS, key, ttl_seconds=1
    )
    await asyncio.sleep(2.5)
    async with httpx.AsyncClient(timeout=10) as http:
        response = await http.get(presigned.url)
    assert response.status_code == 403


async def test_tampered_presigned_url_is_rejected(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    key = _key(run_prefix)
    await storage.put_bytes(settings.MINIO_BUCKET_ORIGINALS, key, b"x", content_type="image/jpeg")
    presigned = storage.generate_presigned_get_url(
        settings.MINIO_BUCKET_ORIGINALS, key, ttl_seconds=120
    )
    other_key = _key(run_prefix, "other.jpg")
    await storage.put_bytes(
        settings.MINIO_BUCKET_ORIGINALS, other_key, b"y", content_type="image/jpeg"
    )
    tampered = presigned.url.replace(key, other_key)
    async with httpx.AsyncClient(timeout=10) as http:
        response = await http.get(tampered)
    assert response.status_code == 403


# ------------------------------------------------------------ access control
async def test_anonymous_access_is_denied(
    storage: MinioStorage, settings: Settings, run_prefix: str
) -> None:
    bucket = settings.MINIO_BUCKET_ORIGINALS
    key = _key(run_prefix)
    await storage.put_bytes(bucket, key, b"x", content_type="image/jpeg")
    base = _base_url(settings)
    async with httpx.AsyncClient(timeout=10) as http:
        assert (await http.get(f"{base}/{bucket}/{key}")).status_code == 403
        assert (await http.get(f"{base}/{bucket}?list-type=2")).status_code == 403
        assert (
            await http.put(f"{base}/{bucket}/{run_prefix}/anon.txt", content=b"x")
        ).status_code == 403
        assert (await http.delete(f"{base}/{bucket}/{key}")).status_code == 403
    assert await storage.object_exists(bucket, key)


def test_app_user_cannot_manage_buckets(settings: Settings) -> None:
    client = _client(settings, settings.MINIO_ACCESS_KEY, settings.MINIO_SECRET_KEY)
    with pytest.raises(S3Error) as created:
        client.make_bucket("agriguard-test-forbidden")
    assert created.value.code == "AccessDenied"
    with pytest.raises(S3Error) as removed:
        client.remove_bucket(settings.MINIO_BUCKET_REPORTS)
    assert removed.value.code == "AccessDenied"
    # MinIO filters ListBuckets by policy: only the AgriGuard buckets are visible.
    assert {b.name for b in client.list_buckets()} <= set(settings.required_buckets())


def test_app_user_cannot_touch_other_buckets(
    settings: Settings, root: StorageBootstrapSettings
) -> None:
    root_client = _client(settings, root.MINIO_ROOT_USER, root.MINIO_ROOT_PASSWORD)
    foreign = f"pytest-foreign-{uuid.uuid4().hex[:8]}"
    root_client.make_bucket(foreign)
    try:
        app_client = _client(settings, settings.MINIO_ACCESS_KEY, settings.MINIO_SECRET_KEY)

        with pytest.raises(S3Error) as put:
            app_client.put_object(foreign, "x.txt", io.BytesIO(b"x"), 1)
        assert put.value.code == "AccessDenied"
        with pytest.raises(S3Error) as exists:
            app_client.bucket_exists(foreign)
        assert exists.value.code == "AccessDenied"
    finally:
        root_client.remove_bucket(foreign)


# ------------------------------------------------------------------ bootstrap
async def test_bootstrap_is_idempotent(settings: Settings, root: StorageBootstrapSettings) -> None:
    await bootstrap(settings, root)
    await bootstrap(settings, root)
    adapter = MinioStorage(settings)
    assert (await adapter.check_health()).status == "up"
    adapter.close()


async def test_bootstrap_refuses_root_as_app_user(
    settings: Settings, root: StorageBootstrapSettings
) -> None:
    same = settings.model_copy(update={"MINIO_ACCESS_KEY": root.MINIO_ROOT_USER})
    with pytest.raises(StorageBootstrapError):
        await bootstrap(same, root)


def test_bootstrap_cli_exit_codes() -> None:
    env = subprocess_env()
    ok = subprocess.run(
        [sys.executable, "-m", "src.infrastructure.storage.bootstrap"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "Storage bootstrap completed" in ok.stdout
    for secret_key in ("MINIO_ROOT_PASSWORD", "MINIO_SECRET_KEY", "DB_PASSWORD"):
        assert env[secret_key] not in ok.stdout + ok.stderr

    env_missing = {k: v for k, v in env.items() if k != "MINIO_ROOT_PASSWORD"}
    missing = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from src.infrastructure.storage.bootstrap import main;"
            "from src.infrastructure.storage import bootstrap as b;"
            "b.StorageBootstrapSettings.model_config['env_file'] = None; sys.exit(main())",
        ],
        cwd=PROJECT_ROOT,
        env=env_missing,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert missing.returncode == 2
    assert "MINIO_ROOT_PASSWORD" in missing.stdout + missing.stderr
