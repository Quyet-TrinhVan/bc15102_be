"""Unit: image validation, inference schemas, rendering and error mapping (no model)."""

from __future__ import annotations

import io
import json
import math
import struct
import zlib
from http import HTTPStatus
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from pydantic import ValidationError

from configs.exceptions import AppException, ErrorCode
from src.infrastructure.inference import exceptions as exc
from src.infrastructure.inference.image_validation import (
    ImageLimits,
    read_image_file,
    validate_image,
)
from src.infrastructure.inference.rendering import render_annotations
from src.infrastructure.inference.schemas import (
    BoundingBox,
    Detection,
    InferenceOptions,
    InferenceResult,
    InferenceTiming,
)
from tests.support import unit_settings

pytestmark = pytest.mark.unit

LIMITS = ImageLimits(max_bytes=5 * 1024 * 1024, max_width=4000, max_height=4000, max_pixels=10**7)


def _encode(image: Image.Image, fmt: str, **kwargs: Any) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


def _png_header_only(width: int, height: int) -> bytes:
    """Tiny PNG that *declares* a huge size (decompression-bomb shape)."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" * 1024)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


# ------------------------------------------------------------- image validation
def test_valid_jpeg() -> None:
    data = _encode(Image.new("RGB", (64, 48), (200, 180, 0)), "JPEG")
    validated = validate_image(data, LIMITS)
    assert (validated.width, validated.height, validated.image.mode) == (64, 48, "RGB")
    assert validated.info.format == "JPEG"
    assert validated.info.size_bytes == len(data)
    assert len(validated.info.sha256) == 64


@pytest.mark.parametrize("mode", ["RGBA", "L", "P", "LA"])
def test_valid_png_is_normalized_to_rgb(mode: str) -> None:
    data = _encode(Image.new(mode, (30, 20)), "PNG")
    validated = validate_image(data, LIMITS)
    assert (validated.image.mode, validated.info.format) == ("RGB", "PNG")
    assert validated.image.size == (30, 20)


def test_exif_orientation_is_applied() -> None:
    image = Image.new("RGB", (40, 20), (0, 0, 0))
    image.putpixel((0, 0), (255, 255, 255))  # marker at top-left of the stored pixels
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees clockwise for display
    data = _encode(image, "JPEG", exif=exif, quality=100)
    validated = validate_image(data, LIMITS)
    assert validated.image.size == (20, 40)  # width/height swapped
    # After a 90-degree clockwise rotation the stored top-left goes to the top-right.
    pixel = validated.image.getpixel((19, 0))
    assert isinstance(pixel, tuple)
    assert min(pixel) > 150


def test_original_bytes_are_not_modified() -> None:
    data = _encode(Image.new("RGB", (10, 10)), "PNG")
    copy = bytes(data)
    validate_image(data, LIMITS)
    assert data == copy


@pytest.mark.parametrize(
    "data",
    [b"not an image at all", b"\xff\xd8\xff\xe0" + b"\x00" * 50, b"%PDF-1.7\n"],
)
def test_invalid_content_is_rejected(data: bytes) -> None:
    with pytest.raises(exc.InvalidImageError):
        validate_image(data, LIMITS)


def test_empty_image_is_rejected() -> None:
    with pytest.raises(exc.InvalidImageError, match="rỗng"):
        validate_image(b"", LIMITS)


def test_corrupted_image_is_rejected() -> None:
    data = _encode(Image.effect_noise((200, 200), 50).convert("RGB"), "JPEG")
    with pytest.raises(exc.InvalidImageError):
        validate_image(data[: len(data) // 2], LIMITS)  # truncated JPEG


def test_extension_is_irrelevant_only_content_counts(tmp_path: Path) -> None:
    gif = tmp_path / "photo.jpg"  # GIF content with a .jpg name
    Image.new("RGB", (10, 10)).save(gif, format="GIF")
    with pytest.raises(exc.UnsupportedImageFormatError):
        read_image_file(gif, LIMITS)
    png_named_txt = tmp_path / "data.txt"
    Image.new("RGB", (10, 10)).save(png_named_txt, format="PNG")
    assert read_image_file(png_named_txt, LIMITS).info.format == "PNG"


def test_oversized_file_is_rejected(tmp_path: Path) -> None:
    small = ImageLimits(max_bytes=100, max_width=4000, max_height=4000, max_pixels=10**7)
    data = _encode(Image.effect_noise((100, 100), 50).convert("RGB"), "PNG")
    with pytest.raises(exc.ImageTooLargeError):
        validate_image(data, small)
    path = tmp_path / "big.png"
    path.write_bytes(data)
    with pytest.raises(exc.ImageTooLargeError):
        read_image_file(path, small)


@pytest.mark.parametrize(("width", "height"), [(4001, 10), (10, 4001), (3500, 3500)])
def test_oversized_dimensions_are_rejected_before_decoding(width: int, height: int) -> None:
    with pytest.raises(exc.ImageTooLargeError):
        validate_image(_png_header_only(width, height), LIMITS)


def test_decompression_bomb_is_rejected() -> None:
    generous = ImageLimits(
        max_bytes=10**6, max_width=20000, max_height=20000, max_pixels=20000 * 20000
    )
    with pytest.raises(exc.ImageTooLargeError):
        validate_image(_png_header_only(20000, 20000), generous)  # above Pillow's bomb limit


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(exc.InvalidImageError):
        read_image_file(tmp_path / "absent.jpg", LIMITS)


def test_limits_come_from_settings() -> None:
    limits = ImageLimits.from_settings(
        unit_settings(MAX_UPLOAD_SIZE_MB=2, MAX_IMAGE_WIDTH=1000, MAX_IMAGE_HEIGHT=500)
    )
    assert limits == ImageLimits(2 * 1024 * 1024, 1000, 500, 500_000)


# ---------------------------------------------------------------------- schemas
def _detection(
    class_id: int = 0, conf: float = 0.9, box: tuple[float, ...] = (1, 2, 30, 40)
) -> Detection:
    x1, y1, x2, y2 = box
    return Detection(
        class_id=class_id,
        class_name="ray_chong_canh" if class_id == 0 else "other",
        confidence=conf,
        bounding_box=BoundingBox(x1=x1, y1=y1, x2=x2, y2=y2),
    )


def _result(detections: tuple[Detection, ...], **overrides: Any) -> InferenceResult:
    values: dict[str, Any] = {
        "model_version": "v3",
        "image_width": 100,
        "image_height": 80,
        "target_class_id": 0,
        "target_class_name": "ray_chong_canh",
        "confidence_threshold": 0.25,
        "pest_count": sum(1 for d in detections if d.class_id == 0),
        "detection_count": len(detections),
        "detections": detections,
        "timing": InferenceTiming(queue_ms=0, inference_ms=1.5),
    }
    values.update(overrides)
    return InferenceResult(**values)


@pytest.mark.parametrize(
    "box",
    [(10, 10, 10, 20), (10, 10, 5, 20), (-1, 0, 5, 5), (0, 0, math.nan, 5), (0, 0, math.inf, 5)],
)
def test_invalid_bounding_boxes_are_rejected(box: tuple[float, float, float, float]) -> None:
    with pytest.raises(ValidationError):
        BoundingBox(x1=box[0], y1=box[1], x2=box[2], y2=box[3])


@pytest.mark.parametrize("confidence", [-0.1, 1.01, math.nan])
def test_invalid_confidence_is_rejected(confidence: float) -> None:
    with pytest.raises(ValidationError):
        _detection(conf=confidence)


def test_bounding_box_size() -> None:
    box = BoundingBox(x1=1, y1=2, x2=11, y2=7)
    assert (box.width, box.height) == (10, 5)


def test_pest_count_counts_only_the_target_class() -> None:
    result = _result((_detection(0), _detection(1), _detection(0, 0.5)))
    assert (result.pest_count, result.detection_count) == (2, 3)


@pytest.mark.parametrize(
    "overrides",
    [
        {"pest_count": 3},
        {"detection_count": 5},
        {"image_width": 20},  # box x2=30 outside the image
        {"confidence_threshold": 0.95},  # detection below threshold
    ],
)
def test_inconsistent_results_are_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _result((_detection(0), _detection(1)), **overrides)


def test_zero_detections_is_a_valid_result() -> None:
    result = _result(())
    assert (result.pest_count, result.detection_count, result.detections) == (0, 0, ())


def test_json_serialization_is_camel_case() -> None:
    payload = _result((_detection(0),)).model_dump(mode="json")
    assert set(payload) >= {"modelVersion", "imageWidth", "pestCount", "detectionCount", "timing"}
    detection = payload["detections"][0]
    assert set(detection) == {"classId", "className", "confidence", "boundingBox"}
    assert detection["boundingBox"] == {"x1": 1.0, "y1": 2.0, "x2": 30.0, "y2": 40.0}
    assert payload["timing"] == {"queueMs": 0.0, "inferenceMs": 1.5}
    json.dumps(payload)
    # Input accepts camelCase as well (round trip).
    assert InferenceResult.model_validate(payload) == _result((_detection(0),))


def test_options_validation() -> None:
    assert InferenceOptions().confidence_threshold is None
    assert InferenceOptions.model_validate({"confidenceThreshold": 0.4}).confidence_threshold == 0.4
    for bad in (0.0, 1.0, -1):
        with pytest.raises(ValidationError):
            InferenceOptions(confidence_threshold=bad)


# -------------------------------------------------------------------- rendering
def test_rendering_draws_boxes_and_keeps_input_untouched() -> None:
    image = Image.new("RGB", (100, 80), (200, 200, 0))
    before = image.tobytes()
    result = _result((_detection(0, box=(40, 30, 90, 70)),))
    annotated = render_annotations(image, result, image_format="PNG")
    assert image.tobytes() == before
    assert (annotated.format, annotated.media_type) == ("PNG", "image/png")
    decoded = Image.open(io.BytesIO(annotated.content))
    assert decoded.size == (100, 80) == (annotated.width, annotated.height)
    assert decoded.convert("RGB").getpixel((89, 69)) == (255, 0, 0)  # box edge (red)
    assert decoded.convert("RGB").getpixel((60, 50)) == (200, 200, 0)  # box inside untouched


def test_rendering_jpeg_and_zero_detections() -> None:
    image = Image.new("RGB", (64, 64))
    annotated = render_annotations(image, _result((), image_width=64, image_height=64))
    assert annotated.media_type == "image/jpeg"
    assert Image.open(io.BytesIO(annotated.content)).size == (64, 64)


def test_rendering_rejects_mismatched_result() -> None:
    with pytest.raises(ValueError):
        render_annotations(Image.new("RGB", (50, 50)), _result(()))


# ---------------------------------------------------------------- error mapping
@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (exc.InvalidImageError, HTTPStatus.UNPROCESSABLE_ENTITY, ErrorCode.INVALID_IMAGE),
        (
            exc.UnsupportedImageFormatError,
            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
            ErrorCode.UNSUPPORTED_IMAGE_FORMAT,
        ),
        (exc.ImageTooLargeError, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, ErrorCode.IMAGE_TOO_LARGE),
        (exc.ModelNotFoundError, HTTPStatus.INTERNAL_SERVER_ERROR, ErrorCode.MODEL_NOT_FOUND),
        (
            exc.ModelIntegrityError,
            HTTPStatus.INTERNAL_SERVER_ERROR,
            ErrorCode.MODEL_INTEGRITY_ERROR,
        ),
        (exc.ModelLoadError, HTTPStatus.INTERNAL_SERVER_ERROR, ErrorCode.MODEL_LOAD_FAILED),
        (exc.ModelNotReadyError, HTTPStatus.SERVICE_UNAVAILABLE, ErrorCode.MODEL_NOT_READY),
        (
            exc.UnsupportedDeviceError,
            HTTPStatus.INTERNAL_SERVER_ERROR,
            ErrorCode.UNSUPPORTED_DEVICE,
        ),
        (exc.InferenceBusyError, HTTPStatus.SERVICE_UNAVAILABLE, ErrorCode.INFERENCE_BUSY),
        (exc.InferenceTimeoutError, HTTPStatus.SERVICE_UNAVAILABLE, ErrorCode.INFERENCE_TIMEOUT),
        (exc.InferenceExecutionError, HTTPStatus.INTERNAL_SERVER_ERROR, ErrorCode.INFERENCE_FAILED),
        (
            exc.InvalidModelOutputError,
            HTTPStatus.INTERNAL_SERVER_ERROR,
            ErrorCode.INFERENCE_INVALID_OUTPUT,
        ),
        (
            exc.InferenceEngineClosedError,
            HTTPStatus.SERVICE_UNAVAILABLE,
            ErrorCode.INFERENCE_ENGINE_CLOSED,
        ),
    ],
)
def test_error_mapping(error: type[AppException], status: int, code: ErrorCode) -> None:
    instance = error()
    assert isinstance(instance, AppException)
    assert (instance.status_code, instance.error_code) == (status, code)
    assert "/" not in instance.message and "\\" not in instance.message  # no paths
