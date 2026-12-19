"""Typed inference inputs and results (no tensors or Ultralytics objects leak out).

Python attributes are snake_case; ``model_dump(mode="json")`` produces camelCase,
following the accepted response conventions (ADR-030).

Bounding boxes are absolute pixel coordinates ``x1, y1, x2, y2`` with a top-left
origin, in the orientation-normalized image (EXIF orientation applied). They are
never normalized (0..1) coordinates.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

ImageFormat = Literal["JPEG", "PNG"]


class _Schema(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
        frozen=True,
        extra="forbid",
    )


class EngineState(StrEnum):
    UNINITIALIZED = "UNINITIALIZED"
    LOADING = "LOADING"
    READY = "READY"
    FAILED = "FAILED"
    CLOSING = "CLOSING"
    CLOSED = "CLOSED"


class InferenceOptions(_Schema):
    """Per-call options. ``None`` means the configured value (AI_CONFIDENCE_THRESHOLD)."""

    confidence_threshold: float | None = Field(default=None, gt=0.0, lt=1.0)


class BoundingBox(_Schema):
    x1: float = Field(ge=0)
    y1: float = Field(ge=0)
    x2: float = Field(ge=0)
    y2: float = Field(ge=0)

    @field_validator("x1", "y1", "x2", "y2")
    @classmethod
    def _finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("coordinates must be finite")
        return value

    @model_validator(mode="after")
    def _positive_area(self) -> Self:
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError("bounding box must have x2 > x1 and y2 > y1")
        return self

    @property
    def width(self) -> float:
        return self.x2 - self.x1

    @property
    def height(self) -> float:
        return self.y2 - self.y1


class Detection(_Schema):
    class_id: int = Field(ge=0)
    class_name: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    bounding_box: BoundingBox

    @field_validator("confidence")
    @classmethod
    def _finite_confidence(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("confidence must be finite")
        return value


class InferenceTiming(_Schema):
    """Processing durations for logging and display (not a benchmark)."""

    queue_ms: float = Field(ge=0)
    inference_ms: float = Field(ge=0)


class InferenceResult(_Schema):
    """Result of one successful inference on one image.

    ``pest_count`` is the number of detections of the target class in *this*
    image. It is not cumulative across images and is not the number of new
    pests between two captures (that is a business computation).
    """

    model_version: str
    image_width: int = Field(gt=0)
    image_height: int = Field(gt=0)
    target_class_id: int = Field(ge=0)
    target_class_name: str
    confidence_threshold: float = Field(gt=0.0, lt=1.0)
    pest_count: int = Field(ge=0)
    detection_count: int = Field(ge=0)
    detections: tuple[Detection, ...]
    timing: InferenceTiming

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.detection_count != len(self.detections):
            raise ValueError("detection_count must equal the number of detections")
        target = sum(1 for d in self.detections if d.class_id == self.target_class_id)
        if self.pest_count != target:
            raise ValueError("pest_count must equal the number of target-class detections")
        for detection in self.detections:
            box = detection.bounding_box
            if box.x2 > self.image_width or box.y2 > self.image_height:
                raise ValueError("bounding box outside the image")
            if detection.confidence < self.confidence_threshold:
                raise ValueError("detection below the confidence threshold")
        return self


class ModelInfo(_Schema):
    """Metadata needed by callers; no training statistics or filesystem paths."""

    model_version: str
    architecture: str | None
    task: str
    class_names: dict[int, str]
    num_classes: int
    target_class_id: int
    target_class_name: str
    sha256: str
    device: str
    image_size: int
    confidence_threshold: float
    iou_threshold: float
    max_detections: int
    runtime: dict[str, str]


class InferenceHealth(_Schema):
    state: EngineState
    ready: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ImageInfo:
    width: int
    height: int
    format: ImageFormat
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class AnnotatedImage:
    """Rendered result image (bytes, never embedded in JSON by default)."""

    content: bytes
    media_type: str
    format: ImageFormat
    width: int
    height: int
