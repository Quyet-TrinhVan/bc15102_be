"""MinIO storage adapter (S3 API through the official ``minio`` SDK).

The SDK is synchronous, so every blocking call runs in a dedicated thread pool
of ``MINIO_MAX_CONCURRENCY`` workers; the event loop is never blocked.

Concurrency and cancellation:
- A slot (semaphore) is taken before a call is submitted and released only when
  the worker thread has really finished, not when the awaiting coroutine is
  cancelled or times out. Blocking operations therefore never exceed
  ``MINIO_MAX_CONCURRENCY``.
- Cancelling a coroutine does NOT stop a synchronous SDK request that is already
  running: it keeps running until it completes or hits the urllib3 connect/read
  timeout. A call that has not started yet is cancelled before it runs.
- Timeouts and retries are configured on the urllib3 pool; only idempotent
  requests (GET/HEAD) are retried.

Rules enforced here:
- Only the configured AgriGuard buckets can be used.
- Object keys are validated (see ``keys.py``); callers generate them.
- Presigned URLs are signed for ``MINIO_PUBLIC_ENDPOINT`` by a dedicated client
  (no host rewriting after signing) and are never stored.
- Errors are translated to ``StorageError`` subclasses; SDK messages,
  endpoints and credentials never reach API clients.

Creating the client does not open a connection.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import contextvars
import functools
import hashlib
import io
import threading
import time
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, datetime, timedelta
from typing import BinaryIO, ParamSpec, Protocol, TypeVar

import urllib3
from loguru import logger
from minio import Minio
from minio.error import InvalidResponseError, S3Error, ServerError
from urllib3.exceptions import HTTPError as Urllib3HTTPError
from urllib3.exceptions import MaxRetryError, NewConnectionError
from urllib3.exceptions import TimeoutError as Urllib3TimeoutError

from configs.settings import Settings
from src.infrastructure.storage.exceptions import (
    StorageBucketNotFoundError,
    StorageConfigurationError,
    StorageError,
    StorageObjectNotFoundError,
    StoragePermissionError,
    StorageTimeoutError,
    StorageUnavailableError,
)
from src.infrastructure.storage.keys import validate_object_key
from src.infrastructure.storage.schemas import (
    ObjectInfo,
    PresignedUrl,
    StorageHealth,
    StoredObject,
)

P = ParamSpec("P")
T = TypeVar("T")

SHA256_METADATA_KEY = "sha256"
DEFAULT_CHUNK_SIZE = 64 * 1024
_HASH_BLOCK = 1024 * 1024

_NOT_FOUND_CODES = frozenset({"NoSuchKey", "NoSuchObject", "ResourceNotFound"})
_PERMISSION_CODES = frozenset(
    {"AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch", "AllAccessDisabled"}
)
_SDK_ERRORS = (S3Error, ServerError, InvalidResponseError, Urllib3HTTPError, OSError)


def _build_http_client(*, connect: float, read: float, retries: int) -> urllib3.PoolManager:
    return urllib3.PoolManager(
        timeout=urllib3.Timeout(connect=connect, read=read),
        retries=urllib3.Retry(
            total=retries,
            connect=retries,
            read=retries,
            backoff_factor=0.2,
            status_forcelist=(500, 502, 503, 504),
            # Retry only idempotent requests; PUT/POST/DELETE uploads are not replayed.
            allowed_methods=frozenset({"GET", "HEAD"}),
            raise_on_status=False,
        ),
        maxsize=10,
    )


def translate_storage_error(exc: BaseException) -> StorageError:
    """Map an SDK/transport error to a ``StorageError`` subclass."""
    if isinstance(exc, StorageError):
        return exc
    if isinstance(exc, S3Error):
        if exc.code == "NoSuchBucket":
            return StorageBucketNotFoundError()
        if exc.code in _NOT_FOUND_CODES:
            return StorageObjectNotFoundError()
        if exc.code in _PERMISSION_CODES:
            return StoragePermissionError()
        return StorageError()
    if isinstance(exc, ServerError):
        return StorageUnavailableError()
    if isinstance(exc, MaxRetryError):
        return translate_storage_error(exc.reason) if exc.reason else StorageUnavailableError()
    # NewConnectionError (refused, DNS failure) subclasses ConnectTimeoutError in
    # urllib3 2.x: it means "unreachable", not "slow", so check it first.
    if isinstance(exc, NewConnectionError):
        return StorageUnavailableError()
    if isinstance(exc, Urllib3TimeoutError | TimeoutError):
        return StorageTimeoutError()
    if isinstance(exc, Urllib3HTTPError | OSError):
        return StorageUnavailableError()
    return StorageError()


def health_reason(exc: StorageError) -> str:
    """Stable, non-sensitive reason code for readiness output."""
    if isinstance(exc, StorageTimeoutError):
        return "timeout"
    if isinstance(exc, StorageUnavailableError):
        return "unreachable"
    if isinstance(exc, StoragePermissionError):
        return "permission_denied"
    if isinstance(exc, StorageBucketNotFoundError):
        return "bucket_missing"
    return "storage_error"


class _ResponseCloser:
    """Close and release an SDK response exactly once, from any thread."""

    def __init__(self, response: _Releasable) -> None:
        self._response = response
        self._lock = threading.Lock()
        self.closed = False

    def close(self) -> None:
        with self._lock:
            if self.closed:
                return
            self.closed = True
        try:
            self._response.close()
        finally:
            self._response.release_conn()


class _Releasable(Protocol):
    def read(self, amt: int | None = None) -> bytes: ...
    def close(self) -> None: ...
    def release_conn(self) -> None: ...


def _sha256_of_stream(stream: BinaryIO) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while block := stream.read(_HASH_BLOCK):
        digest.update(block)
        size += len(block)
    return digest.hexdigest(), size


class MinioStorage:
    """Async facade over the MinIO SDK for the AgriGuard buckets."""

    def __init__(self, settings: Settings) -> None:
        self._buckets = frozenset(settings.required_buckets())
        self._required_buckets = settings.required_buckets()
        self._default_ttl = settings.MINIO_PRESIGNED_URL_TTL_SECONDS
        self._health_timeout = settings.MINIO_HEALTH_TIMEOUT_SECONDS
        self._max_concurrency = settings.MINIO_MAX_CONCURRENCY
        self._semaphore = asyncio.Semaphore(self._max_concurrency)
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=self._max_concurrency, thread_name_prefix="minio"
        )
        self._pools: list[urllib3.PoolManager] = []
        access_key = settings.MINIO_ACCESS_KEY.get_secret_value()
        secret_key = settings.MINIO_SECRET_KEY.get_secret_value()

        def client(endpoint: str, secure: bool, http_client: urllib3.PoolManager) -> Minio:
            self._pools.append(http_client)
            return Minio(
                endpoint,
                access_key=access_key,
                secret_key=secret_key,
                secure=secure,
                # A fixed region avoids a GetBucketLocation round trip and lets
                # presigning work without any network call.
                region=settings.MINIO_REGION,
                http_client=http_client,
            )

        self._client = client(
            settings.MINIO_ENDPOINT,
            settings.MINIO_SECURE,
            _build_http_client(
                connect=settings.MINIO_CONNECT_TIMEOUT_SECONDS,
                read=settings.MINIO_READ_TIMEOUT_SECONDS,
                retries=settings.MINIO_MAX_RETRIES,
            ),
        )
        self._health_client = client(
            settings.MINIO_ENDPOINT,
            settings.MINIO_SECURE,
            _build_http_client(
                connect=settings.MINIO_HEALTH_TIMEOUT_SECONDS,
                read=settings.MINIO_HEALTH_TIMEOUT_SECONDS,
                retries=0,
            ),
        )
        self._public_client: Minio | None = None
        if settings.MINIO_PUBLIC_ENDPOINT:
            self._public_client = client(
                settings.MINIO_PUBLIC_ENDPOINT,
                settings.MINIO_PUBLIC_SECURE,
                _build_http_client(connect=1.0, read=1.0, retries=0),
            )

    @property
    def required_buckets(self) -> tuple[str, ...]:
        return self._required_buckets

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _check_bucket(self, bucket: str) -> str:
        if bucket not in self._buckets:
            raise StorageConfigurationError(message="Bucket lưu trữ không được phép.")
        return bucket

    async def _submit(
        self, func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
    ) -> concurrent.futures.Future[T]:
        """Take a slot, then run ``func`` in the pool. The slot is released by the
        worker thread's completion callback, never by coroutine cancellation."""
        await self._semaphore.acquire()
        loop = asyncio.get_running_loop()

        def release(_: concurrent.futures.Future[T]) -> None:
            # RuntimeError: event loop already closed (process shutdown).
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._semaphore.release)

        context = contextvars.copy_context()
        try:
            future = self._executor.submit(context.run, functools.partial(func, *args, **kwargs))
        except BaseException:
            self._semaphore.release()
            raise
        future.add_done_callback(release)
        return future

    async def _await(self, operation: str, future: concurrent.futures.Future[T]) -> T:
        try:
            return await asyncio.wrap_future(future)
        except _SDK_ERRORS as exc:
            error = translate_storage_error(exc)
            logger.warning(
                "Storage operation failed: operation={} error={} s3_code={}",
                operation,
                type(error).__name__,
                exc.code if isinstance(exc, S3Error) else None,
            )
            raise error from exc

    async def _call(
        self,
        operation: str,
        func: Callable[P, T],
        /,
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        future = await self._submit(func, *args, **kwargs)
        return await self._await(operation, future)

    # ------------------------------------------------------------------
    # Health and buckets
    # ------------------------------------------------------------------
    async def check_health(self) -> StorageHealth:
        """Check connectivity, credentials and every required bucket. Never raises."""
        started = time.perf_counter()
        buckets: dict[str, bool] = {}
        try:
            async with asyncio.timeout(self._health_timeout):
                for bucket in self._required_buckets:
                    buckets[bucket] = await self._call(
                        "health", self._health_client.bucket_exists, bucket
                    )
        except TimeoutError:
            return StorageHealth("down", _elapsed_ms(started), buckets, "timeout")
        except StorageError as exc:
            return StorageHealth("down", _elapsed_ms(started), buckets, health_reason(exc))
        if not all(buckets.values()) or len(buckets) != len(self._required_buckets):
            missing = [b for b in self._required_buckets if not buckets.get(b)]
            logger.warning("Storage not ready: missing bucket(s) {}", ", ".join(missing))
            return StorageHealth("down", _elapsed_ms(started), buckets, "bucket_missing")
        return StorageHealth("up", _elapsed_ms(started), buckets)

    async def bucket_exists(self, bucket: str) -> bool:
        return await self._call("bucket_exists", self._client.bucket_exists, bucket)

    async def initialize_buckets(self) -> dict[str, bool]:
        """Create missing required buckets. Idempotent; returns ``{bucket: created}``.

        Needs credentials allowed to create buckets (the bootstrap's root user);
        the application user is not.
        """
        created: dict[str, bool] = {}
        for bucket in self._required_buckets:
            if await self.bucket_exists(bucket):
                created[bucket] = False
                continue
            try:
                await self._call("make_bucket", self._client.make_bucket, bucket)
            except StorageError as exc:
                cause = exc.__cause__
                if isinstance(cause, S3Error) and cause.code in (
                    "BucketAlreadyOwnedByYou",
                    "BucketAlreadyExists",
                ):
                    created[bucket] = False
                    continue
                raise
            created[bucket] = True
        return created

    async def verify_buckets(self) -> None:
        """Raise ``StorageBucketNotFoundError`` if a required bucket is missing."""
        for bucket in self._required_buckets:
            if not await self.bucket_exists(bucket):
                raise StorageBucketNotFoundError()

    # ------------------------------------------------------------------
    # Objects
    # ------------------------------------------------------------------
    async def put_bytes(
        self,
        bucket: str,
        key: str,
        data: bytes,
        *,
        content_type: str,
    ) -> StoredObject:
        """Upload ``data``; its SHA-256 is stored as object metadata."""
        return await self.put_stream(
            bucket, key, io.BytesIO(data), length=len(data), content_type=content_type
        )

    async def put_stream(
        self,
        bucket: str,
        key: str,
        stream: BinaryIO,
        *,
        length: int,
        content_type: str,
    ) -> StoredObject:
        """Upload a seekable stream of exactly ``length`` bytes.

        The stream is read twice (SHA-256, then upload) so the checksum can be
        sent as metadata; memory use stays bounded.
        """
        self._check_bucket(bucket)
        validate_object_key(key)
        if length < 0:
            raise StorageError(message="Kích thước tệp không hợp lệ.")
        if not stream.seekable():
            raise StorageError(message="Luồng dữ liệu tải lên phải hỗ trợ seek.")
        start = stream.tell()
        sha256, size = await self._call("hash_upload", _sha256_of_stream, stream)
        if size != length:
            raise StorageError(message="Kích thước tệp không khớp với dữ liệu.")
        stream.seek(start)
        result = await self._call(
            "put_object",
            self._client.put_object,
            bucket,
            key,
            stream,
            length,
            content_type=content_type,
            metadata={SHA256_METADATA_KEY: sha256},
        )
        logger.info("Stored object: bucket={} key={} size={}", bucket, key, size)
        return StoredObject(
            bucket=bucket,
            key=key,
            size=size,
            content_type=content_type,
            sha256=sha256,
            etag=result.etag,
        )

    async def get_bytes(self, bucket: str, key: str) -> bytes:
        """Download a whole object into memory (use ``stream_object`` for large ones)."""
        async with contextlib.aclosing(self.stream_object(bucket, key)) as chunks:
            return b"".join([chunk async for chunk in chunks])

    async def stream_object(
        self, bucket: str, key: str, *, chunk_size: int = DEFAULT_CHUNK_SIZE
    ) -> AsyncGenerator[bytes, None]:
        """Yield the object in chunks.

        Consume it with ``contextlib.aclosing(...)`` (or read it to the end) so the
        HTTP connection is released as soon as the consumer stops. The response is
        closed exactly once; if a chunk read is still running in a worker thread
        (e.g. the consumer was cancelled), closing waits for that read to finish
        instead of closing the socket under it.
        """
        self._check_bucket(bucket)
        validate_object_key(key)
        response = await self._call("get_object", self._client.get_object, bucket, key)
        closer = _ResponseCloser(response)
        pending: concurrent.futures.Future[bytes] | None = None
        try:
            while True:
                pending = await self._submit(response.read, chunk_size)
                chunk = await self._await("read_object", pending)
                if not chunk:
                    break
                yield chunk
        finally:
            if pending is not None and not pending.done():
                pending.add_done_callback(lambda _: closer.close())
            else:
                closer.close()

    async def stat_object(self, bucket: str, key: str) -> ObjectInfo:
        self._check_bucket(bucket)
        validate_object_key(key)
        obj = await self._call("stat_object", self._client.stat_object, bucket, key)
        metadata = obj.metadata or {}
        sha256 = metadata.get(f"x-amz-meta-{SHA256_METADATA_KEY}")
        return ObjectInfo(
            bucket=bucket,
            key=key,
            size=obj.size or 0,
            content_type=obj.content_type,
            etag=obj.etag,
            last_modified=obj.last_modified,
            sha256=sha256 if isinstance(sha256, str) else None,
        )

    async def object_exists(self, bucket: str, key: str) -> bool:
        try:
            await self.stat_object(bucket, key)
        except StorageObjectNotFoundError:
            return False
        return True

    async def delete_object(self, bucket: str, key: str) -> None:
        """Delete an object. Deleting a missing object succeeds (S3 semantics)."""
        self._check_bucket(bucket)
        validate_object_key(key)
        await self._call("remove_object", self._client.remove_object, bucket, key)
        logger.info("Deleted object: bucket={} key={}", bucket, key)

    def generate_presigned_get_url(
        self, bucket: str, key: str, *, ttl_seconds: int | None = None
    ) -> PresignedUrl:
        """Sign a short-lived GET URL for the public endpoint. No network call."""
        self._check_bucket(bucket)
        validate_object_key(key)
        if self._public_client is None:
            raise StorageConfigurationError(message="Chưa cấu hình địa chỉ công khai của MinIO.")
        ttl = self._default_ttl if ttl_seconds is None else ttl_seconds
        if not 1 <= ttl <= self._default_ttl:
            raise StorageConfigurationError(message="Thời hạn URL không hợp lệ.")
        now = datetime.now(UTC)
        try:
            url = self._public_client.presigned_get_object(
                bucket, key, expires=timedelta(seconds=ttl), request_date=now
            )
        except _SDK_ERRORS as exc:
            raise translate_storage_error(exc) from exc
        return PresignedUrl(url=url, expires_at=now + timedelta(seconds=ttl))

    def close(self) -> None:
        """Stop accepting work and release pooled HTTP connections.

        Calls that have not started are cancelled; calls already running finish
        in the background (bounded by the urllib3 timeouts).
        """
        self._executor.shutdown(wait=False, cancel_futures=True)
        for pool in self._pools:
            pool.clear()


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)
