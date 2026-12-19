"""MOCKED_INTEGRATION: YoloInferenceEngine with a fake detector (no model, no PyTorch).

The fake replaces only the model call; checkpoint checks, validation, lifecycle,
concurrency control and result building are the real engine code. Real-model
evidence is in test_inference_real.py. Mocks are used in tests only.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import math
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from configs.settings import Settings
from src.infrastructure.inference import exceptions as exc
from src.infrastructure.inference.schemas import EngineState, InferenceOptions
from src.infrastructure.inference.yolo_engine import (
    Detector,
    RawDetection,
    YoloInferenceEngine,
)
from tests.support import unit_settings

pytestmark = pytest.mark.mocked_integration

WIDTH, HEIGHT = 120, 90


def _jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (WIDTH, HEIGHT), (220, 200, 0)).save(buffer, format="JPEG")
    return buffer.getvalue()


class FakeDetector:
    def __init__(
        self,
        outputs: list[RawDetection] | None = None,
        *,
        names: Mapping[int, str] | None = None,
        task: str = "detect",
        block: bool = False,
        error: BaseException | None = None,
    ) -> None:
        self.outputs = outputs or []
        self.names = dict(names or {0: "ray_chong_canh"})
        self._task = task
        self.error = error
        self.gate = threading.Event()
        if not block:
            self.gate.set()
        self.lock = threading.Lock()
        self.calls = 0
        self.active = 0
        self.max_active = 0
        self.finished = 0
        self.closed = 0
        self.thresholds: list[float] = []

    @property
    def class_names(self) -> Mapping[int, str]:
        return self.names

    @property
    def task(self) -> str:
        return self._task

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
        with self.lock:
            self.calls += 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.thresholds.append(confidence)
        try:
            assert self.gate.wait(timeout=10)
            if self.error is not None:
                raise self.error
            return list(self.outputs)
        finally:
            with self.lock:
                self.active -= 1
                self.finished += 1

    def close(self) -> None:
        self.closed += 1


class Factory:
    def __init__(self, detector: FakeDetector | None = None, error: BaseException | None = None):
        self.detector = detector or FakeDetector()
        self.error = error
        self.calls = 0

    def __call__(self, path: Path, device: str) -> Detector:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.detector


@pytest.fixture
def model_file(tmp_path: Path) -> Path:
    path = tmp_path / "v9" / "best.pt"
    path.parent.mkdir()
    path.write_bytes(b"fake checkpoint bytes (never unpickled in this test)")
    return path


def _settings(model_file: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "AI_MODEL_PATH": str(model_file),
        "AI_MODEL_SHA256": hashlib.sha256(model_file.read_bytes()).hexdigest(),
        "AI_INFERENCE_TIMEOUT_SECONDS": 5,
    }
    values.update(overrides)
    return unit_settings(**values)


async def _ready(model_file: Path, factory: Factory, **overrides: Any) -> YoloInferenceEngine:
    engine = YoloInferenceEngine(_settings(model_file, **overrides), detector_factory=factory)
    await engine.initialize()
    return engine


async def _wait_for(predicate: Any, limit_s: float = 5) -> None:
    deadline = time.monotonic() + limit_s
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.01)


# ------------------------------------------------------------------- success
async def test_successful_inference_with_multiple_detections(model_file: Path) -> None:
    outputs = [
        RawDetection(0, 0.41, 10.123, 5, 30, 25),
        RawDetection(0, 0.93, 50, 40, 70.456, 60),
    ]
    factory = Factory(FakeDetector(outputs))
    engine = await _ready(model_file, factory)
    result = await engine.predict(_jpeg())
    assert (result.image_width, result.image_height) == (WIDTH, HEIGHT)
    assert (result.pest_count, result.detection_count) == (2, 2)
    assert [d.confidence for d in result.detections] == [0.93, 0.41]  # sorted
    assert result.detections[1].bounding_box.x1 == 10.12  # rounded pixels
    assert result.model_version == "v9"
    assert result.confidence_threshold == 0.25
    assert result.timing.inference_ms >= 0
    await engine.close()


async def test_zero_detections_is_success_not_failure(model_file: Path) -> None:
    engine = await _ready(model_file, Factory(FakeDetector([])))
    result = await engine.predict(_jpeg())
    assert (result.pest_count, result.detection_count, result.detections) == (0, 0, ())
    await engine.close()


async def test_target_class_filtering(model_file: Path) -> None:
    detector = FakeDetector(
        [RawDetection(0, 0.9, 1, 1, 5, 5), RawDetection(1, 0.8, 10, 10, 20, 20)],
        names={0: "ray_chong_canh", 1: "other_insect"},
    )
    engine = await _ready(model_file, Factory(detector))
    result = await engine.predict(_jpeg())
    assert (result.pest_count, result.detection_count) == (1, 2)
    assert engine.get_model_info().target_class_id == 0
    await engine.close()


async def test_target_class_need_not_be_id_zero(model_file: Path) -> None:
    detector = FakeDetector(
        [RawDetection(0, 0.9, 1, 1, 5, 5)], names={0: "other", 3: "ray_chong_canh"}
    )
    engine = await _ready(model_file, Factory(detector))
    assert (await engine.predict(_jpeg())).pest_count == 0  # class 0 is not the pest here
    await engine.close()


async def test_options_override_threshold(model_file: Path) -> None:
    detector = FakeDetector()
    engine = await _ready(model_file, Factory(detector))
    await engine.predict(_jpeg())
    result = await engine.predict(_jpeg(), InferenceOptions(confidence_threshold=0.6))
    assert detector.thresholds == [0.25, 0.6]
    assert result.confidence_threshold == 0.6
    await engine.close()


async def test_model_is_loaded_once_and_reused(model_file: Path) -> None:
    factory = Factory()
    engine = await _ready(model_file, factory)
    await engine.initialize()
    for _ in range(5):
        await engine.predict(_jpeg())
    assert factory.calls == 1
    assert factory.detector.calls == 5
    await engine.close()


async def test_invalid_image_is_rejected_before_the_model(model_file: Path) -> None:
    factory = Factory()
    engine = await _ready(model_file, factory)
    with pytest.raises(exc.InvalidImageError):
        await engine.predict(b"not an image")
    assert factory.detector.calls == 0
    await engine.close()


# -------------------------------------------------------------- load failures
async def test_missing_checkpoint(tmp_path: Path) -> None:
    factory = Factory()
    settings = unit_settings(AI_MODEL_PATH=str(tmp_path / "missing.pt"))
    engine = YoloInferenceEngine(settings, detector_factory=factory)
    with pytest.raises(exc.ModelNotFoundError):
        await engine.initialize()
    assert engine.state is EngineState.FAILED
    assert engine.check_health().reason == "MODEL_NOT_FOUND"
    assert factory.calls == 0


async def test_checksum_mismatch_is_never_loaded(model_file: Path) -> None:
    factory = Factory()
    engine = YoloInferenceEngine(
        _settings(model_file, AI_MODEL_SHA256="0" * 64), detector_factory=factory
    )
    with pytest.raises(exc.ModelIntegrityError):
        await engine.initialize()
    assert factory.calls == 0  # the checkpoint was not handed to the loader
    assert engine.state is EngineState.FAILED


async def test_load_failure_is_reported_without_details(model_file: Path) -> None:
    factory = Factory(error=RuntimeError("/secret/path/best.pt: bad magic"))
    engine = YoloInferenceEngine(_settings(model_file), detector_factory=factory)
    with pytest.raises(exc.ModelLoadError) as raised:
        await engine.initialize()
    assert "/secret" not in raised.value.message
    health = engine.check_health()
    assert (health.state, health.ready, health.reason) == (
        EngineState.FAILED,
        False,
        "MODEL_LOAD_FAILED",
    )
    with pytest.raises(exc.ModelNotReadyError):
        await engine.predict(_jpeg())


async def test_unsupported_device_is_reported(model_file: Path) -> None:
    factory = Factory(error=exc.UnsupportedDeviceError())
    engine = YoloInferenceEngine(_settings(model_file), detector_factory=factory)
    with pytest.raises(exc.UnsupportedDeviceError):
        await engine.initialize()
    assert engine.check_health().reason == "UNSUPPORTED_DEVICE"


@pytest.mark.parametrize(
    "detector",
    [FakeDetector(task="classify"), FakeDetector(names={0: "aphid", 1: "mite"})],
)
async def test_unexpected_model_is_refused(model_file: Path, detector: FakeDetector) -> None:
    engine = YoloInferenceEngine(_settings(model_file), detector_factory=Factory(detector))
    with pytest.raises(exc.ModelLoadError):
        await engine.initialize()
    assert detector.closed == 1  # nothing is counted as the pest by default


async def test_retry_after_failure(model_file: Path) -> None:
    factory = Factory(error=RuntimeError("boom"))
    engine = YoloInferenceEngine(_settings(model_file), detector_factory=factory)
    with pytest.raises(exc.ModelLoadError):
        await engine.initialize()
    factory.error = None
    await engine.initialize()
    assert engine.check_health().ready is True
    await engine.close()


# ----------------------------------------------------------- inference errors
async def test_model_error_raises_instead_of_empty_result(model_file: Path) -> None:
    engine = await _ready(model_file, Factory(FakeDetector(error=RuntimeError("tensor"))))
    with pytest.raises(exc.InferenceExecutionError):
        await engine.predict(_jpeg())
    assert engine.check_health().ready is True  # one failed image does not break the engine
    await engine.close()


@pytest.mark.parametrize(
    "bad",
    [
        RawDetection(7, 0.9, 1, 1, 5, 5),  # unknown class id
        RawDetection(0, 1.5, 1, 1, 5, 5),  # confidence > 1
        RawDetection(0, math.nan, 1, 1, 5, 5),
        RawDetection(0, 0.9, 1, 1, math.inf, 5),
        RawDetection(0, 0.9, 10, 10, 5, 20),  # x2 < x1
        RawDetection(0, 0.9, 1, 1, WIDTH + 5, 5),  # outside the image
        RawDetection(0, 0.1, 1, 1, 5, 5),  # below the threshold
    ],
)
async def test_invalid_model_outputs_are_rejected(model_file: Path, bad: RawDetection) -> None:
    engine = await _ready(model_file, Factory(FakeDetector([bad])))
    with pytest.raises(exc.InvalidModelOutputError):
        await engine.predict(_jpeg())
    await engine.close()


# ------------------------------------------------------------------ lifecycle
async def test_lifecycle_states(model_file: Path) -> None:
    engine = YoloInferenceEngine(_settings(model_file), detector_factory=Factory())
    assert engine.check_health().state is EngineState.UNINITIALIZED
    assert engine.check_health().ready is False
    with pytest.raises(exc.ModelNotReadyError):
        await engine.predict(_jpeg())
    with pytest.raises(exc.ModelNotReadyError):
        engine.get_model_info()
    info = await engine.initialize()
    assert engine.check_health().state is EngineState.READY
    assert engine.get_model_info() == info
    await engine.close()
    assert engine.check_health().state is EngineState.CLOSED
    with pytest.raises(exc.InferenceEngineClosedError):
        await engine.predict(_jpeg())
    with pytest.raises(exc.InferenceEngineClosedError):
        await engine.initialize()
    await engine.close()  # idempotent


async def test_close_during_loading(model_file: Path) -> None:
    gate = threading.Event()
    detector = FakeDetector()

    def slow_factory(path: Path, device: str) -> Detector:
        assert gate.wait(timeout=10)
        return detector

    engine = YoloInferenceEngine(_settings(model_file), detector_factory=slow_factory)
    loading = asyncio.create_task(engine.initialize())
    await _wait_for(lambda: engine.state is EngineState.LOADING)
    closing = asyncio.create_task(engine.close())
    await _wait_for(lambda: engine.state is EngineState.CLOSING)
    gate.set()
    with pytest.raises(exc.InferenceEngineClosedError):
        await loading
    await closing
    assert engine.state is EngineState.CLOSED
    assert detector.closed == 1


async def test_shutdown_cancels_queued_and_finishes_running(model_file: Path) -> None:
    detector = FakeDetector([RawDetection(0, 0.9, 1, 1, 5, 5)], block=True)
    engine = await _ready(model_file, Factory(detector))
    running = asyncio.create_task(engine.predict(_jpeg()))
    await _wait_for(lambda: detector.active == 1)
    queued = asyncio.create_task(engine.predict(_jpeg()))
    await _wait_for(lambda: engine.in_flight == 2)
    closing = asyncio.create_task(engine.close())
    await _wait_for(lambda: engine.state is EngineState.CLOSING)
    with pytest.raises(exc.InferenceEngineClosedError):
        await queued  # cancelled before it ran
    detector.gate.set()
    assert (await running).pest_count == 1  # running work completed
    await closing
    assert engine.state is EngineState.CLOSED
    assert (detector.calls, detector.closed, engine.in_flight) == (1, 1, 0)


# ---------------------------------------------------------------- concurrency
async def test_model_runs_one_image_at_a_time(model_file: Path) -> None:
    detector = FakeDetector([RawDetection(0, 0.9, 1, 1, 5, 5)])
    engine = await _ready(model_file, Factory(detector), AI_MAX_PENDING_REQUESTS=10)
    results = await asyncio.gather(*(engine.predict(_jpeg()) for _ in range(8)))
    assert len(results) == 8
    assert (detector.calls, detector.max_active) == (8, 1)
    assert engine.in_flight == 0
    await engine.close()


async def test_busy_engine_fails_fast(model_file: Path) -> None:
    detector = FakeDetector(block=True)
    engine = await _ready(model_file, Factory(detector), AI_MAX_PENDING_REQUESTS=1)
    running = asyncio.create_task(engine.predict(_jpeg()))
    await _wait_for(lambda: detector.active == 1)
    waiting = asyncio.create_task(engine.predict(_jpeg()))
    await _wait_for(lambda: engine.in_flight == 2)
    started = time.monotonic()
    with pytest.raises(exc.InferenceBusyError):
        await engine.predict(_jpeg())
    assert time.monotonic() - started < 1  # rejected immediately, not queued
    detector.gate.set()
    await asyncio.gather(running, waiting)
    assert (detector.calls, detector.max_active, engine.in_flight) == (2, 1, 0)
    await engine.close()


async def test_timeout_keeps_the_slot_until_the_model_finishes(model_file: Path) -> None:
    detector = FakeDetector(block=True)
    engine = await _ready(
        model_file, Factory(detector), AI_INFERENCE_TIMEOUT_SECONDS=0.2, AI_MAX_PENDING_REQUESTS=0
    )
    with pytest.raises(exc.InferenceTimeoutError):
        await engine.predict(_jpeg())
    # The model call is still running in its thread: the slot is still taken.
    assert (detector.active, engine.in_flight) == (1, 1)
    with pytest.raises(exc.InferenceBusyError):
        await engine.predict(_jpeg())
    detector.gate.set()
    await _wait_for(lambda: engine.in_flight == 0)
    assert (await engine.predict(_jpeg())).detection_count == 0
    assert detector.max_active == 1
    await engine.close()


async def test_timeout_while_queued_never_runs(model_file: Path) -> None:
    detector = FakeDetector(block=True)
    engine = await _ready(model_file, Factory(detector), AI_INFERENCE_TIMEOUT_SECONDS=0.2)
    first = asyncio.create_task(engine.predict(_jpeg()))
    await _wait_for(lambda: detector.active == 1)
    with pytest.raises(exc.InferenceTimeoutError):
        await engine.predict(_jpeg())  # queued behind the first one
    with pytest.raises(exc.InferenceTimeoutError):
        await first
    detector.gate.set()
    await _wait_for(lambda: engine.in_flight == 0)
    assert detector.calls == 1  # the timed-out queued request was cancelled, not run
    await engine.close()


async def test_cancellation(model_file: Path) -> None:
    detector = FakeDetector(block=True)
    engine = await _ready(model_file, Factory(detector))
    running = asyncio.create_task(engine.predict(_jpeg()))
    await _wait_for(lambda: detector.active == 1)
    queued = asyncio.create_task(engine.predict(_jpeg()))
    await _wait_for(lambda: engine.in_flight == 2)
    running.cancel()
    queued.cancel()
    for task in (running, queued):
        with pytest.raises(asyncio.CancelledError):
            await task
    # The cancelled queued request released its slot; the running one did not.
    await _wait_for(lambda: engine.in_flight == 1)
    assert detector.active == 1
    detector.gate.set()
    await _wait_for(lambda: engine.in_flight == 0)
    assert detector.calls == 1  # the queued one never reached the model
    assert (await engine.predict(_jpeg())).detection_count == 0
    await engine.close()
