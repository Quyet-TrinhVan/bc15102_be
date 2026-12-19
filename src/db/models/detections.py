"""Trap images, AI detection results and detected objects.

Lifecycle (docs/api/DETECTION_WORKFLOW.md):

- One image has exactly one detection (``UNIQUE (trap_image_id)``): no
  re-inference in the demo. Only successful inferences are stored; a failed
  inference stores nothing and its MinIO objects are removed (compensation).
- A detection starts ``PENDING`` (draft). The user confirms it as ``VERIFIED``,
  ``ADJUSTED`` or ``REJECTED``. A ``PENDING`` draft may be discarded (deleted with
  its image); a confirmed detection is history and is never deleted.
- Model boxes are immutable; verification only flags them ``rejected``.
  Boxes drawn by the user are stored with ``source = 'MANUAL'``.

Coordinates are pixels of the stored original image, as returned by the
inference engine (``InferenceResult``). The API converts them to the 0..1
``BoundingBox`` used by the frontend.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base
from src.db.models.common import (
    ACTOR_ID,
    SHA256_PATTERN,
    UTC_DATETIME,
    CreatedAt,
    IdentityPk,
    Timestamps,
    content_type_check,
    enum_type,
)
from src.db.models.enums import BoxSource, CaptureTimeSource, ImageSource, VerificationStatus
from src.db.models.stations import TrapSession


class TrapImage(IdentityPk, CreatedAt, Base):
    """Original trap photo stored in MinIO (frontend ``CaptureImage``).

    PostgreSQL keeps metadata and the object reference only, never image bytes
    or URLs. ``(trap_session_id, station_id)`` must match one trap session of the
    same station (composite foreign key).
    """

    __tablename__ = "trap_images"
    __table_args__ = (
        ForeignKeyConstraint(
            ["trap_session_id", "station_id"],
            ["trap_sessions.id", "trap_sessions.station_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("bucket", "object_key"),
        # The same photo cannot be analysed twice in one trap session (retry
        # safety; OD-12). ``trap_session_id`` is NOT NULL, so no NULL loophole.
        # Historical DEMO observations (BE-10A.1) may reuse a photo at another
        # moment: their identity is (station, observation moment, sha256).
        Index(
            "uq_trap_images_trap_session_id_sha256",
            "trap_session_id",
            "sha256",
            unique=True,
            postgresql_where=text("captured_at_source <> 'DEMO_OBSERVATION'"),
        ),
        Index(
            "uq_trap_images_demo_observation",
            "station_id",
            "captured_at",
            "sha256",
            unique=True,
            postgresql_where=text("captured_at_source = 'DEMO_OBSERVATION'"),
        ),
        Index("ix_trap_images_station_id_captured_at", "station_id", "captured_at"),
        Index("ix_trap_images_trap_session_id_captured_at", "trap_session_id", "captured_at"),
        CheckConstraint(content_type_check("content_type"), name="content_type_supported"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint(f"sha256 ~ '{SHA256_PATTERN}'", name="sha256_format"),
        CheckConstraint("width > 0 AND height > 0", name="dimensions_positive"),
        CheckConstraint("length(object_key) > 0", name="object_key_not_empty"),
    )

    station_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stations.id", ondelete="RESTRICT")
    )
    trap_session_id: Mapped[int] = mapped_column(BigInteger)
    source: Mapped[ImageSource] = mapped_column(enum_type(ImageSource, "source"))
    # Display only; never used to build the object key.
    original_filename: Mapped[str] = mapped_column(String(255))
    bucket: Mapped[str] = mapped_column(String(63))
    object_key: Mapped[str] = mapped_column(String(512))
    content_type: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    captured_at: Mapped[datetime] = mapped_column(UTC_DATETIME)
    captured_at_source: Mapped[CaptureTimeSource] = mapped_column(
        enum_type(CaptureTimeSource, "captured_at_source")
    )
    uploaded_at: Mapped[datetime] = mapped_column(UTC_DATETIME)
    uploaded_by: Mapped[str | None] = mapped_column(ACTOR_ID)

    trap_session: Mapped[TrapSession] = relationship(lazy="raise")
    detection: Mapped[Detection | None] = relationship(back_populates="trap_image", lazy="raise")


class Detection(IdentityPk, Timestamps, Base):
    """Result of one successful inference on one trap image (frontend
    ``DetectionResult``) plus its human verification."""

    __tablename__ = "detections"
    __table_args__ = (
        UniqueConstraint("trap_image_id"),
        UniqueConstraint("annotated_bucket", "annotated_object_key"),
        Index("ix_detections_verification_status", "verification_status"),
        CheckConstraint(f"model_sha256 ~ '{SHA256_PATTERN}'", name="model_sha256_format"),
        CheckConstraint("image_size > 0", name="image_size_positive"),
        CheckConstraint(
            "confidence_threshold > 0 AND confidence_threshold < 1",
            name="confidence_threshold_range",
        ),
        CheckConstraint("iou_threshold > 0 AND iou_threshold <= 1", name="iou_threshold_range"),
        CheckConstraint("max_detections > 0", name="max_detections_positive"),
        CheckConstraint("target_class_id >= 0", name="target_class_id_non_negative"),
        CheckConstraint("model_pest_count >= 0", name="model_pest_count_non_negative"),
        CheckConstraint(
            "model_detection_count >= model_pest_count", name="detection_count_covers_pests"
        ),
        CheckConstraint("queue_ms >= 0 AND inference_ms >= 0", name="timings_non_negative"),
        CheckConstraint(
            "(annotated_bucket IS NULL) = (annotated_object_key IS NULL)",
            name="annotated_reference_complete",
        ),
        CheckConstraint("verified_count >= 0", name="verified_count_non_negative"),
        CheckConstraint(
            "(verification_status = 'PENDING') = (verified_at IS NULL)",
            name="verified_at_matches_status",
        ),
        CheckConstraint(
            "(verification_status IN ('VERIFIED', 'ADJUSTED')) = (verified_count IS NOT NULL)",
            name="verified_count_matches_status",
        ),
    )

    trap_image_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("trap_images.id", ondelete="RESTRICT")
    )
    # Model metadata snapshot (InferenceEngine.get_model_info()).
    model_version: Mapped[str] = mapped_column(String(64))
    model_architecture: Mapped[str] = mapped_column(String(64))
    model_sha256: Mapped[str] = mapped_column(String(64))
    inference_device: Mapped[str] = mapped_column(String(16))
    image_size: Mapped[int] = mapped_column(Integer)
    confidence_threshold: Mapped[float] = mapped_column(Double)
    iou_threshold: Mapped[float] = mapped_column(Double)
    max_detections: Mapped[int] = mapped_column(Integer)
    target_class_id: Mapped[int] = mapped_column(SmallInteger)
    target_class_name: Mapped[str] = mapped_column(String(64))
    # Counting semantics 1: target-class objects found by the model on this image.
    model_pest_count: Mapped[int] = mapped_column(Integer)
    model_detection_count: Mapped[int] = mapped_column(Integer)
    queue_ms: Mapped[float] = mapped_column(Double)
    inference_ms: Mapped[float] = mapped_column(Double)
    processed_at: Mapped[datetime] = mapped_column(UTC_DATETIME)
    annotated_bucket: Mapped[str | None] = mapped_column(String(63))
    annotated_object_key: Mapped[str | None] = mapped_column(String(512))
    verification_status: Mapped[VerificationStatus] = mapped_column(
        enum_type(VerificationStatus, "verification_status"),
        server_default=VerificationStatus.PENDING.value,
    )
    # Counting semantics 2: pests on the trap confirmed by a person.
    verified_count: Mapped[int | None] = mapped_column(Integer)
    verified_by: Mapped[str | None] = mapped_column(ACTOR_ID)
    verified_at: Mapped[datetime | None] = mapped_column(UTC_DATETIME)
    note: Mapped[str] = mapped_column(Text, server_default="")

    trap_image: Mapped[TrapImage] = relationship(back_populates="detection", lazy="raise")
    boxes: Mapped[list[DetectionBox]] = relationship(
        back_populates="detection", lazy="raise", passive_deletes=True
    )


class DetectionBox(IdentityPk, CreatedAt, Base):
    """One detected (``MODEL``) or user-drawn (``MANUAL``) object."""

    __tablename__ = "detection_boxes"
    __table_args__ = (
        Index("ix_detection_boxes_detection_id", "detection_id"),
        CheckConstraint("class_id >= 0", name="class_id_non_negative"),
        CheckConstraint(
            "(source = 'MODEL' AND confidence IS NOT NULL AND confidence BETWEEN 0 AND 1)"
            " OR (source = 'MANUAL' AND confidence IS NULL)",
            name="confidence_matches_source",
        ),
        CheckConstraint("x1 >= 0 AND y1 >= 0", name="origin_non_negative"),
        CheckConstraint("x2 > x1 AND y2 > y1", name="box_positive_size"),
    )

    detection_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("detections.id", ondelete="CASCADE")
    )
    source: Mapped[BoxSource] = mapped_column(enum_type(BoxSource, "source"))
    class_id: Mapped[int] = mapped_column(SmallInteger)
    class_name: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[float | None] = mapped_column(Double)
    x1: Mapped[float] = mapped_column(Double)
    y1: Mapped[float] = mapped_column(Double)
    x2: Mapped[float] = mapped_column(Double)
    y2: Mapped[float] = mapped_column(Double)
    # Marked as a false positive during verification (model boxes are never deleted).
    rejected: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

    detection: Mapped[Detection] = relationship(back_populates="boxes", lazy="raise")
