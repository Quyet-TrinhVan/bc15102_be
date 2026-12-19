"""Request/response schemas of the detection API (frontend ``CaptureImage``,
``DetectionResult``, ``AnalyzeImageResult``, ``SaveDetectionPayload`` …).

Bounding boxes are sent to the frontend normalized to 0..1 of the stored image
(``x = x1 / width`` …); the database keeps pixel coordinates.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator

from src.core.ids import EntityId, to_api_id
from src.core.schemas import ApiSchema
from src.db.models import Detection, TrapImage
from src.db.models.enums import BoxSource, CaptureTimeSource, ImageSource, VerificationStatus
from src.modules.alerts.schemas import AlertResponse
from src.modules.monitoring.schemas import MonitoringRecordResponse
from src.modules.stations.schemas import StationDetailResponse, TrapSessionResponse

DetectionMode = Literal["MODEL"]


class CaptureImageResponse(ApiSchema):
    """Frontend ``CaptureImage``. ``imageRef`` is a short-lived signed URL.

    ``syncedAt`` stays ``null``: a manual upload is not a device synchronisation.
    ``capturedAtSource`` says whether ``capturedAt`` was given by the uploader
    (``CLIENT``), is the server receive time (``UPLOAD_TIME``) or an observation
    moment chosen in historical DEMO mode (``DEMO_OBSERVATION``, not a real capture
    time)."""

    id: str
    station_id: str
    trap_session_id: str
    source: ImageSource
    image_ref: str
    file_name: str
    width: int
    height: int
    size_bytes: int
    content_type: str
    captured_at: datetime
    captured_at_source: CaptureTimeSource
    synced_at: datetime | None = None
    uploaded_at: datetime
    uploaded_by: str | None
    created_at: datetime
    detection_id: str | None = None
    verification: VerificationStatus | None = None

    @classmethod
    def from_model(
        cls, image: TrapImage, detection: Detection | None, image_ref: str
    ) -> CaptureImageResponse:
        return cls(
            id=to_api_id(image.id),
            station_id=to_api_id(image.station_id),
            trap_session_id=to_api_id(image.trap_session_id),
            source=image.source,
            image_ref=image_ref,
            file_name=image.original_filename,
            width=image.width,
            height=image.height,
            size_bytes=image.size_bytes,
            content_type=image.content_type,
            captured_at=image.captured_at,
            captured_at_source=image.captured_at_source,
            uploaded_at=image.uploaded_at,
            uploaded_by=image.uploaded_by,
            created_at=image.created_at,
            detection_id=None if detection is None else to_api_id(detection.id),
            verification=None if detection is None else detection.verification_status,
        )


class BoundingBoxResponse(ApiSchema):
    """Frontend ``BoundingBox`` (0..1). ``confidence`` is ``null`` for MANUAL boxes."""

    id: str
    x: float
    y: float
    w: float
    h: float
    label: str
    class_id: int
    confidence: float | None
    source: BoxSource
    rejected: bool


class DetectionResponse(ApiSchema):
    """Frontend ``DetectionResult``.

    - ``rawCount``: target-class boxes found by the model (immutable).
    - ``count``: boxes not rejected (model + manual) — equals ``rawCount`` before
      verification, ``verifiedCount`` after VERIFIED/ADJUSTED.
    - ``verifiedCount``: count confirmed by a person (``null`` while PENDING and
      for REJECTED observations).
    - ``annotatedImageRef``: image rendered with the *model* boxes only (it does
      not show manual corrections); ``null`` when it could not be stored."""

    id: str
    image_id: str
    station_id: str
    trap_session_id: str
    model_name: str
    model_version: str
    model_sha256: str
    mode: DetectionMode = "MODEL"
    target_name: str
    scientific_name: str
    boxes: list[BoundingBoxResponse]
    count: int
    raw_count: int
    verified_count: int | None
    avg_confidence: float
    processing_ms: int
    confidence_threshold: float
    iou_threshold: float
    image_size: int
    inference_device: str
    verification: VerificationStatus
    verified_by: str | None = None
    verified_at: datetime | None = None
    note: str
    annotated_image_ref: str | None
    processed_at: datetime
    created_at: datetime


class AnalyzeImageResponse(ApiSchema):
    """Frontend ``AnalyzeImageResult``. ``duplicate`` is true when the same photo
    was already analysed (same trap session; historical DEMO mode: same station and
    observation moment) and its PENDING result is returned. ``trapSession``: the
    trap session the backend resolved for the image (``origin`` ``DEMO_HISTORICAL``
    when created automatically for a historical DEMO observation)."""

    image: CaptureImageResponse
    detection: DetectionResponse
    duplicate: bool = False
    trap_session: TrapSessionResponse | None = None


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("must be a finite number")
    return value


class BoundingBoxInput(ApiSchema):
    """A box of ``SaveDetectionPayload``. ``source`` is required (BE-10A FIX-01):
    a missing, ``null`` or unknown source is a 422 — the backend never guesses.

    - ``MODEL``: ``id`` of a model box of this detection; only ``rejected`` may
      change. Coordinates must equal the stored box (as returned by the API);
      ``confidence``/``label``, when sent, must equal it too (model output is
      immutable);
    - ``MANUAL``: a new box drawn by a person: 0 <= x, y; w, h > 0; x + w <= 1;
      y + h <= 1; ``confidence`` must be ``null`` (a person is not a model score);
      it may not carry the id of a model box."""

    id: str | None = Field(default=None, max_length=64)
    x: float
    y: float
    w: float
    h: float
    label: str | None = Field(default=None, max_length=100)
    confidence: float | None = None
    source: BoxSource
    rejected: bool = False

    @field_validator("x", "y", "w", "h")
    @classmethod
    def _finite_coordinates(cls, value: float) -> float:
        return _finite(value)


class SaveDetectionRequest(ApiSchema):
    """Frontend ``SaveDetectionPayload``. The backend derives the verified count
    and checks that ``verification`` matches the box changes."""

    image_id: EntityId
    detection_id: EntityId
    boxes: Annotated[list[BoundingBoxInput], Field(max_length=1000)] = Field(default_factory=list)
    verification: Literal[
        VerificationStatus.VERIFIED, VerificationStatus.ADJUSTED, VerificationStatus.REJECTED
    ]
    note: str = Field(default="", max_length=2000)


class SaveDetectionResponse(ApiSchema):
    """Frontend ``SaveDetectionResult``. ``record`` is ``null`` for REJECTED (not a
    monitoring observation). ``alert`` is the alert raised or escalated by this
    confirmation (BE-08 alert engine, same transaction), else ``null``; an identical
    retry (``unchanged``) returns the alert whose evidence is this detection, if any."""

    record: MonitoringRecordResponse | None
    detection: DetectionResponse
    alert: AlertResponse | None = None
    unchanged: bool = False


class DetectionItemResponse(ApiSchema):
    """Frontend ``LatestDetectionItem`` / ``DetectionWithContext``."""

    detection: DetectionResponse
    image: CaptureImageResponse
    station: StationDetailResponse | None = None
    record: MonitoringRecordResponse | None = None


class SampleImageResponse(ApiSchema):
    """Frontend ``SampleImage``. A sample is a real trap photo with no station,
    capture time or known count: ``stationId`` and ``expectedCount`` are ``null``."""

    key: str
    title: str
    description: str
    station_id: str | None = None
    image_ref: str
    file_name: str
    width: int
    height: int
    size_bytes: int
    content_type: str
    expected_count: int | None = None
