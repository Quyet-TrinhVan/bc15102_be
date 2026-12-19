"""REAL_MODEL_INTEGRATION: the real checkpoint and the Project Owner's local test images.

Loads ``models/yolo/v3/best.pt`` once (CPU, offline, restricted ``weights_only``
loading) and runs one inference per image in ``datasets/test/images``. No
database, object storage or network is used. Functional checks only: there is
no ground truth, so correctness of individual detections is NOT evaluated and
no accuracy or performance figure is produced. Fails (never skips) when the
checkpoint or the images are missing.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import io
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from PIL import Image

from configs.settings import APPROVED_MODEL_SHA256, PROJECT_ROOT
from scripts.model_validation.validate_inference import collect_images, run
from src.infrastructure.inference.exceptions import InvalidImageError
from src.infrastructure.inference.image_validation import ImageLimits, read_image_file
from src.infrastructure.inference.rendering import render_annotations
from src.infrastructure.inference.schemas import EngineState, InferenceResult
from src.infrastructure.inference.yolo_engine import (
    Detector,
    YoloInferenceEngine,
    load_ultralytics_detector,
)
from tests.support import unit_settings

pytestmark = pytest.mark.real_model

MODEL = PROJECT_ROOT / "models/yolo/v3/best.pt"
IMAGES = PROJECT_ROOT / "datasets/test/images"
EXPECTED_IMAGE_COUNT = 10  # provided by the Project Owner for BE-04
EXPECTED_MODEL_SIZE = 5_444_037


@dataclass
class Loaded:
    engine: YoloInferenceEngine
    loop: asyncio.AbstractEventLoop
    loads: list[Detector]


def _images() -> list[Path]:
    if not IMAGES.is_dir():
        pytest.fail(f"{IMAGES.relative_to(PROJECT_ROOT)} is missing (local test images)")
    return sorted(p for p in IMAGES.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})


@pytest.fixture(scope="module")
def loaded() -> Iterator[Loaded]:
    if not MODEL.is_file():
        pytest.fail("models/yolo/v3/best.pt is missing")
    loads: list[Detector] = []

    def counting_factory(path: Path, device: str) -> Detector:
        detector = load_ultralytics_detector(path, device)
        loads.append(detector)
        return detector

    engine = YoloInferenceEngine(unit_settings(), detector_factory=counting_factory)
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(engine.initialize())
        yield Loaded(engine, loop, loads)
    finally:
        loop.run_until_complete(engine.close())
        loop.close()


def test_checkpoint_identity() -> None:
    assert MODEL.stat().st_size == EXPECTED_MODEL_SIZE
    assert hashlib.sha256(MODEL.read_bytes()).hexdigest() == APPROVED_MODEL_SHA256


def test_model_loaded_safely_with_verified_class_mapping(loaded: Loaded) -> None:
    info = loaded.engine.get_model_info()
    assert loaded.engine.state is EngineState.READY
    assert info.task == "detect"
    assert info.class_names == {0: "ray_chong_canh"}
    assert (info.num_classes, info.target_class_id, info.target_class_name) == (
        1,
        0,
        "ray_chong_canh",
    )
    assert info.sha256 == APPROVED_MODEL_SHA256
    assert (info.device, info.image_size, info.confidence_threshold) == ("cpu", 640, 0.25)
    assert (info.iou_threshold, info.max_detections) == (0.7, 300)  # verified runtime defaults
    assert info.architecture == "yolo26n"  # not YOLOv3: "v3" is the model version folder
    assert info.runtime["ultralytics"] == "8.4.182"
    # Restricted, offline loading was really in effect.
    utils = importlib.import_module("ultralytics.utils")
    tasks = importlib.import_module("ultralytics.nn.tasks")
    assert tasks.SAFE_LOAD is True and utils.ONLINE is False and utils.AUTOINSTALL is False
    # No filesystem path of this or the training machine leaks into the model info.
    dumped = json.dumps(info.model_dump(mode="json"))
    assert "/" not in dumped.replace("\\/", "") and "\\" not in dumped


def test_all_local_images_run_through_the_real_model(loaded: Loaded) -> None:
    images = _images()
    assert len(images) == EXPECTED_IMAGE_COUNT
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in images}
    limits = ImageLimits.from_settings(unit_settings())
    for path in images:
        image = read_image_file(path, limits)
        result = loaded.loop.run_until_complete(loaded.engine.predict(image))
        _check_result(result, image.width, image.height)
        annotated = render_annotations(image.image, result)
        decoded = Image.open(io.BytesIO(annotated.content))
        decoded.load()
        assert decoded.size == (image.width, image.height)
        assert decoded.format == "JPEG"
        # JSON round trip (camelCase) keeps the result intact.
        payload = json.loads(json.dumps(result.model_dump(mode="json")))
        assert InferenceResult.model_validate(payload) == result
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in images}
    assert after == before  # originals untouched
    assert len(loaded.loads) == 1  # one model load for every image


def _check_result(result: InferenceResult, width: int, height: int) -> None:
    assert (result.image_width, result.image_height) == (width, height)
    assert result.detection_count == len(result.detections)
    assert result.pest_count == sum(1 for d in result.detections if d.class_id == 0)
    for detection in result.detections:
        box = detection.bounding_box
        assert 0 <= box.x1 < box.x2 <= width and 0 <= box.y1 < box.y2 <= height
        assert 0.25 <= detection.confidence <= 1.0
        assert (detection.class_id, detection.class_name) == (0, "ray_chong_canh")


def test_png_input_gives_the_same_result_as_jpeg(loaded: Loaded) -> None:
    jpeg_path = _images()[0]
    limits = ImageLimits.from_settings(unit_settings())
    jpeg = read_image_file(jpeg_path, limits)
    buffer = io.BytesIO()
    jpeg.image.save(buffer, format="PNG")  # lossless copy of the decoded pixels (in memory)
    from_jpeg = loaded.loop.run_until_complete(loaded.engine.predict(jpeg))
    from_png = loaded.loop.run_until_complete(loaded.engine.predict(buffer.getvalue()))
    assert from_png.detections == from_jpeg.detections
    assert len(loaded.loads) == 1


async def test_script_reports_failed_images_without_results(tmp_path: Path) -> None:
    source = _images()[0]
    inputs = tmp_path / "in"
    inputs.mkdir()
    (inputs / "good.jpg").write_bytes(source.read_bytes())
    (inputs / "broken.jpg").write_bytes(source.read_bytes()[:2048])  # truncated copy
    output = tmp_path / "out"
    (output / "annotated_images").mkdir(parents=True)
    images = collect_images([inputs])
    assert await run(unit_settings(), images, output) == 1  # one image failed
    summary = json.loads((output / "inference_results.json").read_text(encoding="utf-8"))
    by_name = {r["filename"]: r for r in summary["results"]}
    assert by_name["broken.jpg"]["status"] == "FAILED"
    assert by_name["broken.jpg"]["errorCode"] == "INVALID_IMAGE"
    assert "result" not in by_name["broken.jpg"]  # nothing invented for a failure
    assert by_name["good.jpg"]["status"] == "SUCCESS"
    assert (output / by_name["good.jpg"]["annotatedImage"]).is_file()


def test_invalid_image_rejected_by_real_engine(loaded: Loaded) -> None:
    with pytest.raises(InvalidImageError):
        loaded.loop.run_until_complete(loaded.engine.predict(b"\xff\xd8\xff\xe0broken"))
    assert loaded.engine.check_health().ready is True
