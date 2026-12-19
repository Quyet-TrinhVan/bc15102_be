"""MOCKED_INTEGRATION: MinioStorage concurrency, cancellation and stream cleanup.

The SDK client is replaced by a thread-safe fake whose calls block on events,
so the number of blocking operations running at the same time can be measured
deterministically. Real-MinIO evidence for the same behaviour is in
test_minio_real.py.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from urllib3.exceptions import ProtocolError

from src.infrastructure.storage.exceptions import StorageUnavailableError
from src.infrastructure.storage.minio_storage import MinioStorage, _ResponseCloser
from tests.support import unit_settings

pytestmark = pytest.mark.mocked_integration

BUCKET = "agriguard-originals"
KEY = "a/b.jpg"


class Tracker:
    """Counts blocking calls running at once (in worker threads)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.started = 0
        self.finished = 0
        self.gate = threading.Event()

    @contextlib.contextmanager
    def running(self) -> Iterator[None]:
        with self._lock:
            self.active += 1
            self.started += 1
            self.max_active = max(self.max_active, self.active)
        try:
            yield
        finally:
            with self._lock:
                self.active -= 1
                self.finished += 1


class FakeClient:
    def __init__(self, tracker: Tracker, *, block: bool, sleep: float = 0.0) -> None:
        self.tracker = tracker
        self.block = block
        self.sleep = sleep

    def bucket_exists(self, bucket: str) -> bool:
        with self.tracker.running():
            if self.block:
                assert self.tracker.gate.wait(timeout=10)
            if self.sleep:
                time.sleep(self.sleep)
        return True


class FakeResponse:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        gate: threading.Event | None = None,
        fail_at: int | None = None,
    ) -> None:
        self.chunks = list(chunks)
        self.gate = gate
        self.fail_at = fail_at
        self.reads = 0
        self.close_calls = 0
        self.release_calls = 0
        self.read_in_progress = False

    def read(self, amt: int | None = None) -> bytes:
        self.read_in_progress = True
        try:
            self.reads += 1
            if self.gate is not None and self.reads > 1:
                assert self.gate.wait(timeout=10)
            if self.fail_at is not None and self.reads == self.fail_at:
                raise ProtocolError("connection reset")
            return self.chunks.pop(0) if self.chunks else b""
        finally:
            self.read_in_progress = False

    def close(self) -> None:
        assert not self.read_in_progress, "closed while a read was running"
        self.close_calls += 1

    def release_conn(self) -> None:
        self.release_calls += 1


def _storage(limit: int, client: Any) -> MinioStorage:
    storage = MinioStorage(unit_settings(MINIO_MAX_CONCURRENCY=limit))
    storage._client = client
    return storage


async def _wait_for(predicate: Any, limit_s: float = 5) -> None:
    deadline = time.monotonic() + limit_s
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.01)


# ------------------------------------------------------------------ concurrency
async def test_blocking_calls_never_exceed_the_limit() -> None:
    tracker = Tracker()
    storage = _storage(3, FakeClient(tracker, block=False, sleep=0.05))
    results = await asyncio.gather(*(storage.bucket_exists(BUCKET) for _ in range(20)))
    storage.close()
    assert all(results)
    assert tracker.finished == 20
    assert tracker.max_active == 3


async def test_cancelled_call_keeps_its_slot_until_the_thread_finishes() -> None:
    tracker = Tracker()
    storage = _storage(2, FakeClient(tracker, block=True))
    running = [asyncio.create_task(storage.bucket_exists(BUCKET)) for _ in range(2)]
    await _wait_for(lambda: tracker.active == 2)
    for task in running:
        task.cancel()
    for task in running:
        with pytest.raises(asyncio.CancelledError):
            await task
    # Coroutines are cancelled, but the SDK calls are still running in threads.
    assert tracker.active == 2

    third = asyncio.create_task(storage.bucket_exists(BUCKET))
    await asyncio.sleep(0.3)
    assert tracker.started == 2, "a third blocking call started while 2 threads were busy"

    tracker.gate.set()
    assert await asyncio.wait_for(third, timeout=5) is True
    assert tracker.max_active == 2
    assert tracker.finished == 3
    storage.close()


async def test_timeout_while_limit_is_full_does_not_start_extra_work() -> None:
    tracker = Tracker()
    storage = _storage(1, FakeClient(tracker, block=True))
    first = asyncio.create_task(storage.bucket_exists(BUCKET))
    await _wait_for(lambda: tracker.active == 1)

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.2):
            await storage.bucket_exists(BUCKET)  # waits for the slot, then times out
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.2):
            await first  # the running call itself times out (thread keeps running)
    assert tracker.started == 1

    tracker.gate.set()
    await _wait_for(lambda: tracker.finished == 1)
    assert await asyncio.wait_for(storage.bucket_exists(BUCKET), timeout=5) is True
    assert tracker.started == 2  # the timed-out waiter never ran
    assert tracker.max_active == 1
    storage.close()


async def test_close_rejects_new_work_and_lets_running_work_finish() -> None:
    tracker = Tracker()
    storage = _storage(1, FakeClient(tracker, block=True))
    first = asyncio.create_task(storage.bucket_exists(BUCKET))
    await _wait_for(lambda: tracker.active == 1)
    storage.close()
    tracker.gate.set()
    assert await asyncio.wait_for(first, timeout=5) is True  # running call completes
    with pytest.raises(RuntimeError):
        await asyncio.wait_for(storage.bucket_exists(BUCKET), timeout=5)  # no new work
    assert tracker.started == 1


# -------------------------------------------------------------------- streaming
def _stream_storage(response: FakeResponse) -> MinioStorage:
    class Client:
        def get_object(self, bucket: str, key: str) -> FakeResponse:
            return response

    return _storage(2, Client())


async def test_stream_read_to_the_end_releases_once() -> None:
    response = FakeResponse([b"a", b"b", b"c"])
    storage = _stream_storage(response)
    assert [c async for c in storage.stream_object(BUCKET, KEY)] == [b"a", b"b", b"c"]
    assert (response.close_calls, response.release_calls) == (1, 1)
    storage.close()


async def test_stream_early_stop_releases_once() -> None:
    response = FakeResponse([b"a", b"b", b"c"])
    storage = _stream_storage(response)
    async with contextlib.aclosing(storage.stream_object(BUCKET, KEY)) as chunks:
        async for chunk in chunks:
            assert chunk == b"a"
            break
    assert (response.close_calls, response.release_calls) == (1, 1)
    assert response.reads == 1
    storage.close()


async def test_stream_consumer_exception_releases_once() -> None:
    response = FakeResponse([b"a", b"b"])
    storage = _stream_storage(response)
    with pytest.raises(ValueError):
        async with contextlib.aclosing(storage.stream_object(BUCKET, KEY)) as chunks:
            async for _ in chunks:
                raise ValueError("consumer failed")
    assert (response.close_calls, response.release_calls) == (1, 1)
    storage.close()


async def test_stream_cancelled_during_read_closes_after_the_read_finishes() -> None:
    gate = threading.Event()
    response = FakeResponse([b"a", b"b"], gate=gate)
    storage = _stream_storage(response)

    async def consume() -> None:
        async with contextlib.aclosing(storage.stream_object(BUCKET, KEY)) as chunks:
            async for _ in chunks:
                pass

    task = asyncio.create_task(consume())
    await _wait_for(lambda: response.read_in_progress)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # The second read is still blocked in a worker thread: not closed under it.
    assert response.close_calls == 0
    gate.set()
    await _wait_for(lambda: response.close_calls == 1)
    assert response.release_calls == 1
    storage.close()


async def test_stream_sdk_read_failure_is_translated_and_released() -> None:
    response = FakeResponse([b"a", b"b"], fail_at=2)
    storage = _stream_storage(response)
    received: list[bytes] = []
    with pytest.raises(StorageUnavailableError):
        async with contextlib.aclosing(storage.stream_object(BUCKET, KEY)) as chunks:
            async for chunk in chunks:
                received.append(chunk)
    assert received == [b"a"]
    assert (response.close_calls, response.release_calls) == (1, 1)
    storage.close()


def test_response_closer_is_idempotent_across_threads() -> None:
    response = FakeResponse([])
    closer = _ResponseCloser(response)
    threads = [threading.Thread(target=closer.close) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    closer.close()
    assert (response.close_calls, response.release_calls) == (1, 1)
