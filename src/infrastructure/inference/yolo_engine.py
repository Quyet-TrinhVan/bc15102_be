"""YOLO inference engine: one model instance, loaded once, used sequentially.

Lifecycle: UNINITIALIZED -> LOADING -> READY (or FAILED) -> CLOSING -> CLOSED.
Nothing is loaded at import time; ``initialize()`` loads the checkpoint once.

Loading safety (AGENTS.md section 14):
- the path comes from settings only; the file must exist (never downloaded) and
  its SHA-256 must equal ``AI_MODEL_SHA256`` (the approved digest);
- Ultralytics runs offline (no telemetry, no DNS checks, no auto-install) and
  loads with ``torch.load(weights_only=True)`` against its allow-list of known
  model classes (``ULTRALYTICS_SAFE_LOAD``). If that mode is not active the
  engine refuses to load: there is no fallback to full unpickling.

Execution: inference runs in a single dedicated worker thread, so the shared
model never runs two images at once and the event loop is never blocked. A
request is admitted only while ``running + waiting <= 1 + AI_MAX_PENDING_REQUESTS``
(otherwise ``InferenceBusyError``). ``AI_INFERENCE_TIMEOUT_SECONDS`` bounds the
caller's total wait (queue + inference). On timeout or cancellation, queued work
is cancelled; work already running cannot be interrupted, finishes in the worker
thread and keeps its slot until then. A failure always raises: it is never
reported as an empty detection list.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import importlib
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol

from loguru import logger
from PIL import Image
from pydantic import ValidationError

from configs.settings import Settings
from src.infrastructure.inference.exceptions import (
    InferenceBusyError,
    InferenceEngineClosedError,
    InferenceError,
    InferenceExecutionError,
    InferenceTimeoutError,
    InvalidModelOutputError,
    ModelIntegrityError,
    ModelLoadError,
    ModelNotFoundError,
    ModelNotReadyError,
    UnsupportedDeviceError,
)
from src.infrastructure.inference.image_validation import (
    ImageLimits,
    ValidatedImage,
    validate_image,
)
from src.infrastructure.inference.schemas import (
    BoundingBox,
    Detection,
    EngineState,
    InferenceHealth,
    InferenceOptions,
    InferenceResult,
    InferenceTiming,
    ModelInfo,
)

TARGET_CLASS_NAME = "ray_chong_canh"
_HASH_BLOCK = 1024 * 1024
# Forced before Ultralytics is imported: offline, no auto-install, restricted loading.
_ULTRALYTICS_ENV = {
    "YOLO_OFFLINE": "1",
    "YOLO_AUTOINSTALL": "false",
    "ULTRALYTICS_SAFE_LOAD": "1",
    "YOLO_VERBOSE": "false",
}


@dataclass(frozen=True, slots=True)
class RawDetection:
    """One box as produced by the detector, before validation."""

    class_id: int
    confidence: float
    x1: float
    y1: float
    x2: float
    y2: float


class Detector(Protocol):
    """Minimal model interface used by the engine (lets tests replace the model)."""

    @property
    def class_names(self) -> Mapping[int, str]: ...
    @property
    def task(self) -> str: ...
    @property
    def architecture(self) -> str | None: ...
    @property
    def iou_threshold(self) -> float: ...
    @property
    def max_detections(self) -> int: ...
    @property
    def runtime(self) -> Mapping[str, str]: ...

    def predict(
        self, image: Image.Image, *, image_size: int, confidence: float
    ) -> list[RawDetection]: ...

    def close(self) -> None: ...


DetectorFactory = Callable[[Path, str], Detector]


# ------------------------------------------------------------------ Ultralytics
def _import_ultralytics() -> tuple[ModuleType, ModuleType, ModuleType]:
    """Import Ultralytics in offline, restricted-loading mode, and verify it."""
    os.environ.update(_ULTRALYTICS_ENV)
    ultralytics = importlib.import_module("ultralytics")
    utils = importlib.import_module("ultralytics.utils")
    tasks = importlib.import_module("ultralytics.nn.tasks")
    safe = bool(tasks.SAFE_LOAD) and bool(tasks._SafeLoad.SUPPORTED) and not bool(utils.AUTOINSTALL)
    if not safe or bool(utils.ONLINE):
        # Ultralytics was imported earlier with other settings: refuse, never load unsafely.
        raise ModelLoadError(message="Không thể nạp mô hình AI ở chế độ an toàn.")
    return ultralytics, utils, tasks


def _check_device(device: str) -> None:
    torch = importlib.import_module("torch")
    available = {
        "cpu": True,
        "cuda": bool(torch.cuda.is_available()),
        "mps": bool(torch.backends.mps.is_available()),
    }
    if not available.get(device, False):
        raise UnsupportedDeviceError()


class UltralyticsDetector:
    """Typed adapter over an Ultralytics YOLO model (untyped library kept inside)."""

    def __init__(self, model: Any, device: str, iou: float, max_det: int, runtime: dict[str, str]):
        self._model = model
        self._device = device
        self._iou = iou
        self._max_det = max_det
        self._runtime = runtime

    @property
    def class_names(self) -> Mapping[int, str]:
        return {int(k): str(v) for k, v in dict(self._model.names).items()}

    @property
    def task(self) -> str:
        return str(self._model.task)

    @property
    def architecture(self) -> str | None:
        yaml = getattr(self._model.model, "yaml", None)
        name = yaml.get("yaml_file") if isinstance(yaml, dict) else None
        return Path(str(name)).stem if name else None

    @property
    def iou_threshold(self) -> float:
        return self._iou

    @property
    def max_detections(self) -> int:
        return self._max_det

    @property
    def runtime(self) -> Mapping[str, str]:
        return self._runtime

    def predict(
        self, image: Image.Image, *, image_size: int, confidence: float
    ) -> list[RawDetection]:
        results = self._model.predict(
            image,
            imgsz=image_size,
            conf=confidence,
            iou=self._iou,
            max_det=self._max_det,
            device=self._device,
            verbose=False,
            save=False,
        )
        if len(results) != 1:
            raise InvalidModelOutputError()
        result = results[0]
        if tuple(result.orig_shape) != (image.height, image.width):
            raise InvalidModelOutputError()
        boxes = result.boxes
        classes = boxes.cls.tolist()
        scores = boxes.conf.tolist()
        coords = boxes.xyxy.tolist()
        if not len(classes) == len(scores) == len(coords):
            raise InvalidModelOutputError()
        return [
            RawDetection(int(c), float(s), float(b[0]), float(b[1]), float(b[2]), float(b[3]))
            for c, s, b in zip(classes, scores, coords, strict=True)
        ]

    def close(self) -> None:
        self._model = None


def load_ultralytics_detector(path: Path, device: str) -> Detector:
    """Load the verified checkpoint with Ultralytics (blocking; call from a worker thread)."""
    ultralytics, _, _ = _import_ultralytics()
    _check_device(device)
    torch = importlib.import_module("torch")
    defaults = importlib.import_module("ultralytics.cfg").get_cfg()
    model = ultralytics.YOLO(str(path), task="detect")
    model.to(device)
    runtime = {"ultralytics": str(ultralytics.__version__), "torch": str(torch.__version__)}
    return UltralyticsDetector(model, device, float(defaults.iou), int(defaults.max_det), runtime)


def sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_HASH_BLOCK):
            digest.update(block)
    return digest.hexdigest()


# ----------------------------------------------------------------------- engine
class YoloInferenceEngine:
    """Reusable inference engine; independent of HTTP, database and storage."""

    def __init__(
        self,
        settings: Settings,
        *,
        detector_factory: DetectorFactory = load_ultralytics_detector,
    ) -> None:
        self._settings = settings
        self._factory = detector_factory
        self._limits = ImageLimits.from_settings(settings)
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=settings.AI_MAX_CONCURRENCY, thread_name_prefix="inference"
        )
        self._capacity = settings.AI_MAX_CONCURRENCY + settings.AI_MAX_PENDING_REQUESTS
        self._in_flight = 0  # admitted and not yet finished in the worker (or cancelled)
        self._counter_lock = threading.Lock()
        self._init_lock = asyncio.Lock()
        self._state = EngineState.UNINITIALIZED
        self._failure: str | None = None
        self._detector: Detector | None = None
        self._info: ModelInfo | None = None

    # ------------------------------------------------------------- lifecycle
    @property
    def state(self) -> EngineState:
        return self._state

    @property
    def in_flight(self) -> int:
        with self._counter_lock:
            return self._in_flight

    async def initialize(self) -> ModelInfo:
        """Verify and load the checkpoint once. Raises on failure (state FAILED)."""
        async with self._init_lock:
            self._ensure_open()
            if self._state is EngineState.READY and self._info is not None:
                return self._info
            self._state = EngineState.LOADING
            loop = asyncio.get_running_loop()
            try:
                detector, info = await loop.run_in_executor(self._executor, self._load)
            except InferenceError as exc:
                self._mark_failed(exc)
                raise
            except Exception as exc:
                logger.opt(exception=exc).error("Model load failed ({})", type(exc).__name__)
                error = ModelLoadError()
                self._mark_failed(error)
                raise error from exc
            if self._state is not EngineState.LOADING:  # closed while loading
                detector.close()
                raise InferenceEngineClosedError()
            self._detector, self._info = detector, info
            self._state, self._failure = EngineState.READY, None
            logger.info(
                "Inference engine ready: model {} ({}), classes {}, device {}",
                info.model_version,
                info.architecture,
                info.class_names,
                info.device,
            )
            return info

    async def close(self) -> None:
        """Reject new work, cancel queued work, wait for running work, release the model."""
        if self._state in (EngineState.CLOSING, EngineState.CLOSED):
            return
        self._state = EngineState.CLOSING
        self._executor.shutdown(wait=False, cancel_futures=True)
        await asyncio.to_thread(self._executor.shutdown, wait=True)
        if self._detector is not None:
            self._detector.close()
        self._detector = None
        self._state = EngineState.CLOSED
        logger.info("Inference engine closed")

    def check_health(self) -> InferenceHealth:
        return InferenceHealth(
            state=self._state, ready=self._state is EngineState.READY, reason=self._failure
        )

    def get_model_info(self) -> ModelInfo:
        self._ensure_ready()
        assert self._info is not None
        return self._info

    # ------------------------------------------------------------- inference
    async def predict(
        self, image: ValidatedImage | bytes, options: InferenceOptions | None = None
    ) -> InferenceResult:
        """Run inference on one image (bytes are validated first)."""
        self._ensure_ready()
        if isinstance(image, bytes):
            image = await asyncio.to_thread(validate_image, image, self._limits)
        confidence = (options or InferenceOptions()).confidence_threshold
        threshold = confidence or self._settings.AI_CONFIDENCE_THRESHOLD

        self._admit()
        submitted = time.perf_counter()
        try:
            future = self._executor.submit(self._run, image, threshold, submitted)
        except RuntimeError as exc:  # executor shut down between the check and submit
            self._release(None)
            raise InferenceEngineClosedError() from exc
        future.add_done_callback(self._release)
        try:
            async with asyncio.timeout(self._settings.AI_INFERENCE_TIMEOUT_SECONDS):
                return await asyncio.wrap_future(future)
        except TimeoutError as exc:
            future.cancel()  # only effective if still queued
            logger.warning(
                "Inference timed out after {}s", self._settings.AI_INFERENCE_TIMEOUT_SECONDS
            )
            raise InferenceTimeoutError() from exc
        except asyncio.CancelledError as exc:
            future.cancel()
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise  # the caller was cancelled
            # The queued work was cancelled by close(), not the caller.
            raise InferenceEngineClosedError() from exc

    # ------------------------------------------------------------- internals
    def _ensure_open(self) -> None:
        if self._state in (EngineState.CLOSING, EngineState.CLOSED):
            raise InferenceEngineClosedError()

    def _ensure_ready(self) -> None:
        self._ensure_open()
        if self._state is not EngineState.READY or self._detector is None:
            raise ModelNotReadyError()

    def _mark_failed(self, error: InferenceError) -> None:
        if self._state is EngineState.LOADING:
            self._state = EngineState.FAILED
        self._failure = error.error_code.value
        logger.error("Inference engine failed to initialize: {}", self._failure)

    def _admit(self) -> None:
        with self._counter_lock:
            if self._in_flight >= self._capacity:
                busy = True
            else:
                busy = False
                self._in_flight += 1
        if busy:
            raise InferenceBusyError()

    def _release(self, _future: concurrent.futures.Future[InferenceResult] | None) -> None:
        # Runs when the worker has finished (or the queued work was cancelled):
        # a slot is never freed while the model is still running.
        with self._counter_lock:
            self._in_flight -= 1

    def _load(self) -> tuple[Detector, ModelInfo]:
        settings = self._settings
        path = settings.ai_model_path()
        if not path.is_file():
            raise ModelNotFoundError()
        if sha256_of_file(path) != settings.AI_MODEL_SHA256:
            raise ModelIntegrityError()
        detector = self._factory(path, settings.AI_DEVICE)
        try:
            info = self._model_info(detector, path)
        except InferenceError:
            detector.close()
            raise
        return detector, info

    def _model_info(self, detector: Detector, path: Path) -> ModelInfo:
        names = dict(detector.class_names)
        if detector.task != "detect":
            raise ModelLoadError(message="Mô hình AI không phải mô hình nhận diện đối tượng.")
        targets = [class_id for class_id, name in names.items() if name == TARGET_CLASS_NAME]
        if len(targets) != 1:
            raise ModelLoadError(message="Mô hình AI không có lớp rầy chổng cánh.")
        return ModelInfo(
            model_version=path.parent.name,
            architecture=detector.architecture,
            task=detector.task,
            class_names=names,
            num_classes=len(names),
            target_class_id=targets[0],
            target_class_name=TARGET_CLASS_NAME,
            sha256=self._settings.AI_MODEL_SHA256,
            device=self._settings.AI_DEVICE,
            image_size=self._settings.AI_IMAGE_SIZE,
            confidence_threshold=self._settings.AI_CONFIDENCE_THRESHOLD,
            iou_threshold=detector.iou_threshold,
            max_detections=detector.max_detections,
            runtime=dict(detector.runtime),
        )

    def _run(self, image: ValidatedImage, threshold: float, submitted: float) -> InferenceResult:
        """Worker thread: one model call plus validation of its output."""
        started = time.perf_counter()
        detector, info = self._detector, self._info
        if detector is None or info is None:
            raise InferenceEngineClosedError()
        try:
            raw = detector.predict(
                image.image, image_size=self._settings.AI_IMAGE_SIZE, confidence=threshold
            )
        except InferenceError:
            raise
        except Exception as exc:
            logger.opt(exception=exc).error("Inference failed ({})", type(exc).__name__)
            raise InferenceExecutionError() from exc
        finished = time.perf_counter()
        return _build_result(
            raw,
            info,
            image,
            threshold,
            InferenceTiming(
                queue_ms=round((started - submitted) * 1000, 2),
                inference_ms=round((finished - started) * 1000, 2),
            ),
        )


def _build_result(
    raw: list[RawDetection],
    info: ModelInfo,
    image: ValidatedImage,
    threshold: float,
    timing: InferenceTiming,
) -> InferenceResult:
    try:
        detections = tuple(
            sorted(
                (
                    Detection(
                        class_id=item.class_id,
                        class_name=info.class_names[item.class_id],
                        confidence=item.confidence,
                        bounding_box=BoundingBox(
                            x1=round(item.x1, 2),
                            y1=round(item.y1, 2),
                            x2=round(item.x2, 2),
                            y2=round(item.y2, 2),
                        ),
                    )
                    for item in raw
                ),
                key=lambda d: d.confidence,
                reverse=True,
            )
        )
        return InferenceResult(
            model_version=info.model_version,
            image_width=image.width,
            image_height=image.height,
            target_class_id=info.target_class_id,
            target_class_name=info.target_class_name,
            confidence_threshold=threshold,
            pest_count=sum(1 for d in detections if d.class_id == info.target_class_id),
            detection_count=len(detections),
            detections=detections,
            timing=timing,
        )
    except (KeyError, ValidationError) as exc:
        logger.error("Invalid model output ({})", type(exc).__name__)
        raise InvalidModelOutputError() from exc
