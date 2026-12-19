"""REAL_POSTGRESQL + REAL_MINIO with an injected fake detector: concurrency and failures.

PostgreSQL and MinIO are the real agriguard-test services. Only the model is
replaced (``YoloInferenceEngine(detector_factory=...)`` over a dummy checkpoint
file whose SHA-256 is configured): these tests check transaction, duplicate and
compensation behaviour, never model output. Storage failures are injected by a
wrapper around the real adapter. Fails (not skips) when the stack is unavailable.
"""

from __future__ import annotations

import asyncio
import hashlib
import threading
from collections.abc import AsyncIterator, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from loguru import logger
from PIL import Image

from configs.settings import PROJECT_ROOT, Settings
from src.infrastructure.inference.yolo_engine import Detector, RawDetection, YoloInferenceEngine
from src.infrastructure.storage.exceptions import StorageUnavailableError
from src.infrastructure.storage.minio_storage import MinioStorage
from tests.integration.detection_helpers import (
    analyze_bytes,
    confirm_payload,
    count,
    error_code,
    login,
    query,
    running_app,
    seed,
    station_ids,
    synthetic_jpeg,
    truncate,
)
from tests.support import real_settings

pytestmark = [pytest.mark.real_postgresql, pytest.mark.real_minio]


class FakeDetector:
    """Returns fixed boxes; can block on a gate or raise (thread-safe)."""

    def __init__(self) -> None:
        self.outputs = [RawDetection(0, 0.9, 10, 10, 30, 30), RawDetection(0, 0.6, 50, 40, 70, 60)]
        self.error: BaseException | None = None
        self.gate = threading.Event()
        self.gate.set()
        self.entered = threading.Event()

    @property
    def class_names(self) -> Mapping[int, str]:
        return {0: "ray_chong_canh"}

    @property
    def task(self) -> str:
        return "detect"

    @property
    def architecture(self) -> str | None:
        return "fake"

    @property
    def iou_threshold(self) -> float:
        return 0.7

    @property
    def max_detections(self) -> int:
        return 300

    @property
    def runtime(self) -> Mapping[str, str]:
        return {"fake": "1"}

    def predict(
        self, image: Image.Image, *, image_size: int, confidence: float
    ) -> list[RawDetection]:
        self.entered.set()
        assert self.gate.wait(timeout=20)
        if self.error is not None:
            raise self.error
        return list(self.outputs)

    def close(self) -> None:
        return None


class FaultyStorage:
    """The real adapter, with optional failures on put/delete for one bucket."""

    def __init__(self, inner: MinioStorage) -> None:
        self.inner = inner
        self.fail_put: str | None = None
        self.fail_delete = False
        self.deleted: list[tuple[str, str]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    async def put_bytes(self, bucket: str, key: str, data: bytes, *, content_type: str) -> Any:
        if bucket == self.fail_put:
            raise StorageUnavailableError()
        return await self.inner.put_bytes(bucket, key, data, content_type=content_type)

    async def delete_object(self, bucket: str, key: str) -> None:
        self.deleted.append((bucket, key))
        if self.fail_delete:
            raise StorageUnavailableError()
        await self.inner.delete_object(bucket, key)


@pytest.fixture(scope="module")
def checkpoint(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("fake-model") / "v0" / "best.pt"
    path.parent.mkdir()
    path.write_bytes(b"dummy checkpoint for fault tests (never unpickled)")
    return path


@pytest.fixture
def settings(checkpoint: Path) -> Settings:
    base = real_settings()
    return base.model_copy(
        update={
            "AI_ENABLED": False,  # the lifespan loads nothing; the fake engine is injected
            "AI_MODEL_PATH": str(checkpoint),
            "AI_MODEL_SHA256": hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
            "AI_INFERENCE_TIMEOUT_SECONDS": 2,
            "AI_MAX_PENDING_REQUESTS": 8,
        }
    )


@pytest.fixture
def detector() -> FakeDetector:
    return FakeDetector()


@pytest.fixture
def logs() -> Iterator[list[str]]:
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="INFO")
    yield messages
    logger.remove(sink)


@pytest.fixture
async def env(settings: Settings, detector: FakeDetector) -> AsyncIterator[dict[str, Any]]:
    await truncate(settings)
    await seed(settings)
    engine = YoloInferenceEngine(settings, detector_factory=lambda _p, _d: _as_detector(detector))
    await engine.initialize()
    inner = MinioStorage(settings)
    storage = FaultyStorage(inner)
    try:
        async with running_app(settings, engine=engine, storage=storage) as (_app, client):
            headers = await login(client, "FARMER")
            yield {
                "client": client,
                "headers": headers,
                "station": (await station_ids(client, headers))[0],
                "storage": storage,
                "inner": inner,
            }
    finally:
        await engine.close()
        inner.close()
        await truncate(settings)


def _as_detector(detector: FakeDetector) -> Detector:
    return detector


async def _object_keys(settings: Settings) -> list[tuple[str, str | None]]:
    rows = await query(
        settings,
        "SELECT i.object_key, d.annotated_object_key FROM trap_images i"
        " JOIN detections d ON d.trap_image_id = i.id",
    )
    return [(row["object_key"], row["annotated_object_key"]) for row in rows]


def _put_keys(logs: list[str]) -> list[str]:
    """Object keys the adapter reports as stored (its INFO log, no content)."""
    keys = []
    for line in logs:
        if "Stored object" in line and "key=" in line:
            keys.append(line.split("key=", 1)[1].split()[0])
    return keys


def _bucket(settings: Settings, key: str) -> str:
    if key.startswith("annotated/"):
        return settings.MINIO_BUCKET_DETECTIONS
    return settings.MINIO_BUCKET_ORIGINALS


async def _rows(settings: Settings) -> tuple[int, int, int]:
    return (
        await count(settings, "trap_images"),
        await count(settings, "detections"),
        await count(settings, "detection_boxes"),
    )


# --------------------------------------------------------------------------- concurrency
async def test_concurrent_duplicate_analyze_creates_one_detection(
    env: dict[str, Any], settings: Settings, detector: FakeDetector, logs: list[str]
) -> None:
    client: httpx.AsyncClient = env["client"]
    data = synthetic_jpeg(1)
    detector.gate.clear()
    first = asyncio.create_task(analyze_bytes(client, env["headers"], env["station"], data))
    second = asyncio.create_task(analyze_bytes(client, env["headers"], env["station"], data))
    await asyncio.sleep(0.5)
    detector.gate.set()
    responses = await asyncio.gather(first, second)
    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200, 201], [r.text for r in responses]
    ids = {r.json()["detection"]["id"] for r in responses}
    assert len(ids) == 1
    assert await _rows(settings) == (1, 1, 2)
    # The loser's objects were removed: only the winner's objects remain.
    storage: FaultyStorage = env["storage"]
    ((original, annotated),) = await _object_keys(settings)
    assert annotated is not None
    assert await storage.inner.object_exists(settings.MINIO_BUCKET_ORIGINALS, original)
    assert await storage.inner.object_exists(settings.MINIO_BUCKET_DETECTIONS, annotated)
    stored = _put_keys(logs)
    assert len(stored) == 4  # both requests stored original + annotated
    for key in set(stored) - {original, annotated}:
        assert not await storage.inner.object_exists(_bucket(settings, key), key)


async def test_concurrent_confirm_and_discard_leave_one_outcome(
    env: dict[str, Any], settings: Settings
) -> None:
    client: httpx.AsyncClient = env["client"]
    headers = env["headers"]
    analyzed = (await analyze_bytes(client, headers, env["station"], synthetic_jpeg(2))).json()
    detection_id = analyzed["detection"]["id"]
    confirm, discard = await asyncio.gather(
        client.post(
            f"/api/v1/detections/{detection_id}/confirm",
            headers=headers,
            json=confirm_payload(analyzed, "VERIFIED"),
        ),
        client.delete(f"/api/v1/detections/{detection_id}", headers=headers),
    )
    rows = await query(settings, "SELECT verification_status FROM detections")
    if confirm.status_code == 200:
        assert discard.status_code == 409 and error_code(discard) == "DETECTION_NOT_PENDING"
        assert rows == [{"verification_status": "VERIFIED"}]
    else:
        assert discard.status_code == 204
        assert confirm.status_code == 404 and error_code(confirm) == "DETECTION_NOT_FOUND"
        assert rows == []

    # Two different decisions at once: exactly one wins, the other is a 409.
    analyzed = (await analyze_bytes(client, headers, env["station"], synthetic_jpeg(3))).json()
    url = f"/api/v1/detections/{analyzed['detection']['id']}/confirm"
    verified, rejected = await asyncio.gather(
        client.post(url, headers=headers, json=confirm_payload(analyzed, "VERIFIED")),
        client.post(url, headers=headers, json=confirm_payload(analyzed, "REJECTED")),
    )
    assert sorted([verified.status_code, rejected.status_code]) == [200, 409]
    loser = rejected if verified.status_code == 200 else verified
    assert error_code(loser) == "DETECTION_ALREADY_CONFIRMED"


# --------------------------------------------------------------------------- failures
async def test_original_upload_failure_stores_nothing(
    env: dict[str, Any], settings: Settings, detector: FakeDetector
) -> None:
    storage: FaultyStorage = env["storage"]
    storage.fail_put = settings.MINIO_BUCKET_ORIGINALS
    response = await analyze_bytes(env["client"], env["headers"], env["station"], synthetic_jpeg(4))
    assert response.status_code == 503 and error_code(response) == "STORAGE_UNAVAILABLE"
    assert not detector.entered.is_set()  # no inference without a stored original
    assert await _rows(settings) == (0, 0, 0)


async def test_inference_failure_and_timeout_remove_the_original(
    env: dict[str, Any], settings: Settings, detector: FakeDetector, logs: list[str]
) -> None:
    storage: FaultyStorage = env["storage"]
    detector.error = RuntimeError("detector crashed")
    failed = await analyze_bytes(env["client"], env["headers"], env["station"], synthetic_jpeg(5))
    assert failed.status_code >= 500
    assert "detector crashed" not in failed.text
    assert await _rows(settings) == (0, 0, 0)
    stored = _put_keys(logs)
    assert len(stored) == 1 and stored[0].startswith("trap-images/")
    assert not await storage.inner.object_exists(settings.MINIO_BUCKET_ORIGINALS, stored[0])

    detector.error = None
    detector.gate.clear()
    logs.clear()
    timed_out = await analyze_bytes(
        env["client"], env["headers"], env["station"], synthetic_jpeg(6)
    )
    detector.gate.set()
    assert timed_out.status_code == 503 and error_code(timed_out) == "INFERENCE_TIMEOUT"
    assert await _rows(settings) == (0, 0, 0)
    for key in _put_keys(logs):
        assert not await storage.inner.object_exists(settings.MINIO_BUCKET_ORIGINALS, key)


async def test_annotated_upload_failure_keeps_the_detection(
    env: dict[str, Any], settings: Settings
) -> None:
    storage: FaultyStorage = env["storage"]
    storage.fail_put = settings.MINIO_BUCKET_DETECTIONS
    response = await analyze_bytes(env["client"], env["headers"], env["station"], synthetic_jpeg(7))
    assert response.status_code == 201, response.text
    assert response.json()["detection"]["annotatedImageRef"] is None
    assert await _rows(settings) == (1, 1, 2)
    ((original, annotated),) = await _object_keys(settings)
    assert annotated is None
    assert await storage.inner.object_exists(settings.MINIO_BUCKET_ORIGINALS, original)


async def test_database_failure_compensates_objects(
    env: dict[str, Any],
    settings: Settings,
    logs: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.modules.detections.repository import DetectionRepository

    async def broken_add(self: DetectionRepository, *rows: Any) -> None:
        raise RuntimeError("simulated database write failure")

    monkeypatch.setattr(DetectionRepository, "add", broken_add)
    storage: FaultyStorage = env["storage"]
    response = await analyze_bytes(env["client"], env["headers"], env["station"], synthetic_jpeg(8))
    assert response.status_code == 500 and error_code(response) == "INTERNAL_SERVER_ERROR"
    assert "simulated" not in response.text
    assert await _rows(settings) == (0, 0, 0)
    stored = _put_keys(logs)
    assert {key.split("/", 1)[0] for key in stored} == {"trap-images", "annotated"}
    for key in stored:
        bucket = _bucket(settings, key)
        assert not await storage.inner.object_exists(bucket, key)


async def test_compensation_failure_is_logged_as_orphan(
    env: dict[str, Any],
    settings: Settings,
    logs: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.modules.detections.repository import DetectionRepository

    async def broken_add(self: DetectionRepository, *rows: Any) -> None:
        raise RuntimeError("simulated database write failure")

    monkeypatch.setattr(DetectionRepository, "add", broken_add)
    storage: FaultyStorage = env["storage"]
    storage.fail_delete = True
    response = await analyze_bytes(env["client"], env["headers"], env["station"], synthetic_jpeg(9))
    assert response.status_code == 500
    orphans = [line for line in logs if "Orphan object requires cleanup" in line]
    stored = _put_keys(logs)
    assert len(orphans) == len(stored) == 2
    for key in stored:  # the orphan log names the key so an operator can delete it
        assert any(key in line for line in orphans)
        bucket = _bucket(settings, key)
        await storage.inner.delete_object(bucket, key)  # test cleanup


async def test_trap_session_change_during_inference_is_a_conflict(
    env: dict[str, Any], settings: Settings, detector: FakeDetector, logs: list[str]
) -> None:
    client: httpx.AsyncClient = env["client"]
    detector.gate.clear()
    task = asyncio.create_task(
        analyze_bytes(client, env["headers"], env["station"], synthetic_jpeg(10))
    )
    await asyncio.to_thread(detector.entered.wait, 10)
    created = await client.post(
        f"/api/v1/stations/{env['station']}/trap-sessions",
        headers=await login(client, "TECHNICIAN"),
        # Starts before the capture time: the capture now belongs to the new session.
        json={"startedAt": (datetime.now(UTC) - timedelta(hours=1)).isoformat()},
    )
    assert created.status_code == 201
    detector.gate.set()
    response = await task
    assert response.status_code == 409 and error_code(response) == "TRAP_SESSION_CONFLICT"
    assert await _rows(settings) == (0, 0, 0)
    for key in _put_keys(logs):
        bucket = _bucket(settings, key)
        assert not await env["storage"].inner.object_exists(bucket, key)


async def test_client_cancellation_compensates(
    env: dict[str, Any], settings: Settings, detector: FakeDetector, logs: list[str]
) -> None:
    detector.gate.clear()
    task = asyncio.create_task(
        analyze_bytes(env["client"], env["headers"], env["station"], synthetic_jpeg(11))
    )
    await asyncio.to_thread(detector.entered.wait, 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    detector.gate.set()
    await asyncio.sleep(1.0)  # let the shielded compensation finish
    assert await _rows(settings) == (0, 0, 0)
    stored = _put_keys(logs)
    assert stored and all(key.startswith("trap-images/") for key in stored)
    for key in stored:
        assert not await env["storage"].inner.object_exists(settings.MINIO_BUCKET_ORIGINALS, key)


def test_fault_settings_never_point_at_the_real_checkpoint(settings: Settings) -> None:
    assert settings.ai_model_path() != PROJECT_ROOT / "models/yolo/v3/best.pt"
