"""Detection workflow (DET-01..06, STA-09): real YOLO inference, MinIO storage,
PostgreSQL persistence and human verification. docs/api/DETECTION_WORKFLOW.md.

Analyze (one image per request, synchronous):

1. exactly one source (uploaded file or trusted sample id); AI enabled and ready;
2. image validated by content (``validate_image``), SHA-256 computed;
3. short read transaction: station, trap session whose ``[started_at, ended_at)``
   holds ``capturedAt``, duplicate ``(trap session, sha256)``. Historical DEMO mode
   (``DEMO_HISTORICAL_OBSERVATIONS_ENABLED`` and an explicit ``capturedAt``,
   BE-10A.1): ``capturedAt`` is an observation moment (``DEMO_OBSERVATION``), a
   CLOSED ``DEMO_HISTORICAL`` session is planned when none holds it
   (``historical.py``) and the duplicate identity is (station, moment, sha256);
4. original uploaded to MinIO; real inference (outside the event loop, bounded);
   annotated image rendered and uploaded (best effort);
5. write transaction: station row locked ``FOR UPDATE`` (same lock as trap session
   changes), trap session re-resolved (a planned historical DEMO session is created
   here, in the same transaction as the image), rows inserted, activity written.

No database connection or row lock is held while the model runs. PostgreSQL and
MinIO are not one atomic transaction: objects are written first and removed again
(best effort, logged when that fails) whenever the request does not commit, so a
row never points to a missing object; the worst case is an orphan object.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import PurePosixPath

from loguru import logger
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import (
    ConflictException,
    ErrorCode,
    NotFoundException,
    ServiceUnavailableException,
)
from configs.settings import Settings
from src.core.ids import to_api_id
from src.core.security import CurrentUser
from src.db.errors import constraint_name
from src.db.models import Activity, Detection, DetectionBox, Station, TrapImage, TrapSession
from src.db.models.enums import (
    ActivityKind,
    BoxSource,
    CaptureTimeSource,
    ImageSource,
    TrapSessionOrigin,
    TrapSessionStatus,
    VerificationStatus,
)
from src.infrastructure.inference.exceptions import ModelNotReadyError
from src.infrastructure.inference.image_validation import (
    ImageLimits,
    ValidatedImage,
    validate_image,
)
from src.infrastructure.inference.rendering import render_annotations
from src.infrastructure.inference.schemas import EngineState, InferenceResult, ModelInfo
from src.infrastructure.inference.yolo_engine import YoloInferenceEngine
from src.infrastructure.storage.exceptions import StorageError
from src.infrastructure.storage.keys import generate_object_key
from src.infrastructure.storage.minio_storage import MinioStorage
from src.modules.alerts.engine import AlertEngine
from src.modules.alerts.views import AlertViews
from src.modules.common import LOCAL_TZ, OBSERVATION_STATUSES, field_invalid, new_activity
from src.modules.detections.historical import (
    DEMO_SESSION_NOTE,
    DEMO_TRAP_TYPE,
    demo_code_base,
    demo_window,
    next_code,
)
from src.modules.detections.repository import DetectionQuery, DetectionRepository
from src.modules.detections.samples import SampleCatalog
from src.modules.detections.schemas import (
    AnalyzeImageResponse,
    BoundingBoxInput,
    BoundingBoxResponse,
    CaptureImageResponse,
    DetectionItemResponse,
    DetectionResponse,
    SampleImageResponse,
    SaveDetectionRequest,
    SaveDetectionResponse,
)
from src.modules.images.service import ImageUrlService
from src.modules.monitoring.service import MonitoringService
from src.modules.stations.schemas import StationDetailResponse, TrapSessionResponse
from src.utils.clock import Clock, utc_now
from src.utils.text import safe_file_name

TARGET_DISPLAY_NAME = "Rầy chổng cánh"
SCIENTIFIC_NAME = "Diaphorina citri"
TARGET_LABELS = frozenset({TARGET_DISPLAY_NAME, "ray_chong_canh"})
CAPTURE_CLOCK_SKEW = timedelta(minutes=5)
DUPLICATE_CONSTRAINT = "uq_trap_images_trap_session_id_sha256"
DEMO_DUPLICATE_CONSTRAINT = "uq_trap_images_demo_observation"
NO_SESSION_MESSAGE = "Không có phiên bẫy của trạm chứa thời điểm chụp này."
HISTORICAL_DISABLED_HINT = " Chế độ quan sát lịch sử DEMO đang tắt trên máy chủ."
OPEN_TAIL_MESSAGE = (
    "Thời điểm quan sát nằm sau phiên bẫy cuối cùng của trạm và chưa có phiên đang hoạt "
    "động. Hãy chọn một ngày trước hôm nay hoặc bắt đầu phiên bẫy mới."
)
_CONTENT_TYPES = {"JPEG": ("image/jpeg", "jpg"), "PNG": ("image/png", "png")}
_EPSILON = 1e-6
# The API returns model boxes rounded to 4 decimals (0..1): a returned box must
# match its stored geometry within that rounding (about 0.2 px on a 1920 px side).
_MODEL_COORD_TOLERANCE = 1e-4 + 1e-9
SAMPLE_DESCRIPTION = (
    "Ảnh bẫy dính thật trong bộ ảnh kiểm thử của dự án. Ảnh mẫu không gắn với trạm hay "
    "thời điểm chụp thật: khi phân tích, kết quả được ghi cho trạm bạn chọn với nguồn SAMPLE."
)


@dataclass(frozen=True, slots=True)
class UploadedImage:
    data: bytes
    file_name: str


@dataclass(frozen=True, slots=True)
class AnalyzeOutcome:
    response: AnalyzeImageResponse
    created: bool


@dataclass(frozen=True, slots=True)
class ConfirmationPlan:
    """What a confirmation does: derived by the backend, never trusted from the client."""

    status: VerificationStatus
    rejected_model_ids: frozenset[int]
    manual_boxes: tuple[tuple[float, float, float, float, bool], ...]
    verified_count: int | None
    note: str


@dataclass(slots=True)
class _Uploaded:
    """MinIO objects written by the current request (removed if it does not commit)."""

    objects: list[tuple[str, str]] = field(default_factory=list)


class _DuplicateRace(Exception):
    """Another request stored the same photo in the same trap session first."""


def _historical_note(captured: datetime, created_session: str | None, historical: bool) -> str:
    if not historical:
        return ""
    moment = captured.astimezone(LOCAL_TZ).strftime("%H:%M %d/%m/%Y")
    note = f" Quan sát lịch sử DEMO tại {moment} (thời điểm do người dùng chọn)."
    if created_session:
        note += f" Phiên lịch sử DEMO {created_session} được tạo tự động."
    return note


def model_display_name(architecture: str, version: str) -> str:
    name = "YOLO" + architecture[4:] if architecture.lower().startswith("yolo") else architecture
    return f"{name} ({version})"


def plan_confirmation(
    payload: SaveDetectionRequest,
    model_boxes: Sequence[DetectionBox],
    *,
    width: int,
    height: int,
    target_class_id: int,
) -> ConfirmationPlan:
    """Validate the client's boxes and derive status and verified count.

    MODEL boxes are referenced by id and only their ``rejected`` flag is read.
    Other boxes are new MANUAL boxes (normalized 0..1, ``confidence`` null).
    ``ADJUSTED`` = at least one model box rejected or one manual box drawn;
    ``VERIFIED`` = neither. The client's ``verification`` must agree (422).
    ``REJECTED`` ignores boxes: the photo is not an observation.
    """
    note = payload.note.strip()
    if payload.verification is VerificationStatus.REJECTED:
        return ConfirmationPlan(VerificationStatus.REJECTED, frozenset(), (), None, note)
    known = {box.id: box for box in model_boxes}
    rejected: set[int] = set()
    seen: set[int] = set()
    manual: list[tuple[float, float, float, float, bool]] = []
    for index, box in enumerate(payload.boxes):
        if box.source is BoxSource.MODEL:
            model_id = _model_box_id(
                box, known, index, width=width, height=height, target_class_id=target_class_id
            )
            if model_id in seen:
                raise _box_error(index, "Bounding box của mô hình bị gửi trùng.")
            seen.add(model_id)
            if box.rejected:
                rejected.add(model_id)
            continue
        if box.id is not None and box.id.isdigit() and int(box.id) in known:
            raise _box_error(index, "Bounding box thủ công không được dùng mã của box mô hình.")
        manual.append(_manual_box(box, index, width=width, height=height))
    accepted_model = sum(
        1 for b in model_boxes if b.class_id == target_class_id and b.id not in rejected
    )
    accepted_manual = sum(1 for item in manual if not item[4])
    status = VerificationStatus.ADJUSTED if rejected or manual else VerificationStatus.VERIFIED
    if payload.verification is not status:
        raise field_invalid(ErrorCode.VERIFICATION_MISMATCH, "verification")
    return ConfirmationPlan(
        status, frozenset(rejected), tuple(manual), accepted_model + accepted_manual, note
    )


def _box_error(index: int, message: str) -> Exception:
    return field_invalid(ErrorCode.INVALID_BOUNDING_BOX, f"boxes[{index}]", message)


def _model_box_id(
    box: BoundingBoxInput,
    known: dict[int, DetectionBox],
    index: int,
    *,
    width: int,
    height: int,
    target_class_id: int,
) -> int:
    """Resolve a MODEL reference; its geometry, score and label are immutable."""
    if box.id is None or not box.id.isdigit() or int(box.id) not in known:
        raise _box_error(index, "Bounding box của mô hình không thuộc kết quả này.")
    stored = known[int(box.id)]
    expected = (
        stored.x1 / width,
        stored.y1 / height,
        (stored.x2 - stored.x1) / width,
        (stored.y2 - stored.y1) / height,
    )
    if any(
        abs(sent - value) > _MODEL_COORD_TOLERANCE
        for sent, value in zip((box.x, box.y, box.w, box.h), expected, strict=True)
    ):
        raise _box_error(index, "Không được thay đổi tọa độ bounding box của mô hình.")
    if box.confidence is not None and (
        stored.confidence is None or abs(box.confidence - stored.confidence) > 1e-6
    ):
        raise _box_error(index, "Không được thay đổi độ tin cậy của bounding box mô hình.")
    labels = {stored.class_name}
    if stored.class_id == target_class_id:
        labels |= TARGET_LABELS
    if box.label is not None and box.label not in labels:
        raise _box_error(index, "Không được thay đổi nhãn của bounding box mô hình.")
    return stored.id


def _manual_box(
    box: BoundingBoxInput, index: int, *, width: int, height: int
) -> tuple[float, float, float, float, bool]:
    if box.confidence is not None:
        raise _box_error(index, "Bounding box thủ công không có độ tin cậy (confidence = null).")
    if box.label is not None and box.label not in TARGET_LABELS:
        raise _box_error(index, "Chỉ hỗ trợ đối tượng rầy chổng cánh.")
    if (
        box.x < 0
        or box.y < 0
        or box.w <= 0
        or box.h <= 0
        or box.x + box.w > 1 + _EPSILON
        or box.y + box.h > 1 + _EPSILON
    ):
        raise _box_error(index, "Bounding box phải nằm trong ảnh (0 ≤ x, y; x + w, y + h ≤ 1).")
    x1, y1 = round(box.x * width, 2), round(box.y * height, 2)
    x2 = round(min(box.x + box.w, 1.0) * width, 2)
    y2 = round(min(box.y + box.h, 1.0) * height, 2)
    if x2 <= x1 or y2 <= y1:
        raise _box_error(index, "Bounding box quá nhỏ so với kích thước ảnh.")
    return (x1, y1, x2, y2, box.rejected)


def _stored_plan(detection: Detection, boxes: Sequence[DetectionBox]) -> ConfirmationPlan:
    return ConfirmationPlan(
        detection.verification_status,
        frozenset(b.id for b in boxes if b.source is BoxSource.MODEL and b.rejected),
        tuple(
            sorted(
                (b.x1, b.y1, b.x2, b.y2, b.rejected) for b in boxes if b.source is BoxSource.MANUAL
            )
        ),
        detection.verified_count,
        detection.note,
    )


def _same_plan(stored: ConfirmationPlan, requested: ConfirmationPlan) -> bool:
    return (
        stored.status is requested.status
        and stored.rejected_model_ids == requested.rejected_model_ids
        and stored.manual_boxes == tuple(sorted(requested.manual_boxes))
        and stored.note == requested.note
    )


class DetectionService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings,
        storage: MinioStorage,
        images: ImageUrlService,
        engine: YoloInferenceEngine | None,
        clock: Clock = utc_now,
    ) -> None:
        self.session = session
        self.repo = DetectionRepository(session)
        self.storage = storage
        self.images = images
        self.engine = engine
        self.catalog = SampleCatalog(storage, settings.MINIO_BUCKET_ORIGINALS)
        self.monitoring = MonitoringService(session, images, clock=clock)
        self.alert_engine = AlertEngine(session, clock=clock)
        self.alert_views = AlertViews(session, images)
        self._limits = ImageLimits.from_settings(settings)
        self._originals = settings.MINIO_BUCKET_ORIGINALS
        self._annotated = settings.MINIO_BUCKET_DETECTIONS
        self._historical = settings.DEMO_HISTORICAL_OBSERVATIONS_ENABLED
        self._clock = clock

    # ================================================================== samples
    async def list_samples(self) -> list[SampleImageResponse]:
        entries = await self.catalog.load()
        return [
            SampleImageResponse(
                key=entry.id,
                title=PurePosixPath(entry.file_name).stem,
                description=SAMPLE_DESCRIPTION,
                image_ref=self.images.url_for(self.catalog.bucket, entry.key),
                file_name=entry.file_name,
                width=entry.width,
                height=entry.height,
                size_bytes=entry.size_bytes,
                content_type=entry.content_type,
            )
            for entry in entries
        ]

    # ================================================================== analyze
    def _require_engine(self) -> YoloInferenceEngine:
        if self.engine is None:
            raise ServiceUnavailableException(ErrorCode.AI_DISABLED)
        if self.engine.state is not EngineState.READY:
            raise ModelNotReadyError()
        return self.engine

    async def analyze(
        self,
        user: CurrentUser,
        *,
        station_id: int,
        captured_at: datetime | None,
        upload: UploadedImage | None,
        sample_id: str | None,
    ) -> AnalyzeOutcome:
        if (upload is None) == (sample_id is None):
            raise field_invalid(ErrorCode.INVALID_IMAGE_SOURCE, "file")
        engine = self._require_engine()
        received_at = self._clock()
        # Historical DEMO semantics only for a moment the user chose explicitly: an
        # empty field keeps the normal identity (retry/double-click safe, rule OD-12).
        historical = self._historical and captured_at is not None
        if captured_at is not None and captured_at > received_at + CAPTURE_CLOCK_SKEW:
            raise field_invalid(
                ErrorCode.INVALID_CAPTURE_TIME,
                "capturedAt",
                "Thời điểm quan sát không được ở tương lai."
                if historical
                else "Thời điểm chụp không được ở tương lai.",
            )
        captured = captured_at or received_at
        if historical:
            time_source = CaptureTimeSource.DEMO_OBSERVATION
        else:
            time_source = CaptureTimeSource.CLIENT if captured_at else CaptureTimeSource.UPLOAD_TIME

        if sample_id is not None:
            entry = await self.catalog.get(sample_id)
            data, file_name, source = (
                await self.catalog.read(entry),
                entry.file_name,
                ImageSource.SAMPLE,
            )
        else:
            assert upload is not None
            data, file_name, source = (
                upload.data,
                safe_file_name(upload.file_name),
                ImageSource.UPLOAD,
            )
        validated = await asyncio.to_thread(validate_image, data, self._limits)
        sha256 = validated.info.sha256

        async with self.session.begin():  # short read-only transaction
            station = await self.repo.get_station(station_id)
            if station is None:
                raise NotFoundException(ErrorCode.STATION_NOT_FOUND)
            trap = await self.repo.session_containing(station_id, captured)
            if trap is None:
                if not historical:
                    hint = HISTORICAL_DISABLED_HINT if captured_at and not self._historical else ""
                    raise field_invalid(
                        ErrorCode.TRAP_SESSION_NOT_FOUND, "capturedAt", NO_SESSION_MESSAGE + hint
                    )
                if await self._demo_window(station_id, captured, received_at) is None:
                    raise field_invalid(
                        ErrorCode.TRAP_SESSION_NOT_FOUND, "capturedAt", OPEN_TAIL_MESSAGE
                    )
            # None: a historical DEMO session is created in the write transaction.
            trap_id = None if trap is None else trap.id
            existing = await self._find_duplicate(station_id, trap_id, captured, sha256, historical)
        if existing is not None:
            return await self._duplicate(existing[1].id)

        content_type, extension = _CONTENT_TYPES[validated.info.format]
        uploaded = _Uploaded()
        try:
            original_key = generate_object_key("trap-images", extension, now=received_at)
            uploaded.objects.append((self._originals, original_key))
            await self.storage.put_bytes(
                self._originals, original_key, data, content_type=content_type
            )
            result = await engine.predict(validated)
            info = engine.get_model_info()
            annotated_key = await self._store_annotated(validated, result, uploaded, received_at)
            processed_at = self._clock()
            try:
                detection_id = await self._persist(
                    user,
                    station_id=station_id,
                    trap_id=trap_id,
                    historical=historical,
                    captured=captured,
                    time_source=time_source,
                    received_at=received_at,
                    processed_at=processed_at,
                    source=source,
                    file_name=file_name,
                    original_key=original_key,
                    content_type=content_type,
                    validated=validated,
                    result=result,
                    info=info,
                    annotated_key=annotated_key,
                )
            except IntegrityError as exc:
                if constraint_name(exc) in (DUPLICATE_CONSTRAINT, DEMO_DUPLICATE_CONSTRAINT):
                    raise _DuplicateRace() from exc
                raise
        except _DuplicateRace:
            await self._compensate(uploaded.objects)
            async with self.session.begin():
                winner = await self._find_duplicate(
                    station_id, trap_id, captured, sha256, historical
                )
            if winner is None:  # the other request was rolled back meanwhile
                raise ConflictException(ErrorCode.TRAP_SESSION_CONFLICT) from None
            return await self._duplicate(winner[1].id)
        except BaseException:
            await self._compensate(uploaded.objects)
            raise
        item = await self._item(detection_id, with_station=False)
        return AnalyzeOutcome(
            AnalyzeImageResponse(
                image=item.image,
                detection=item.detection,
                trap_session=await self._session_response(item.image.trap_session_id),
            ),
            created=True,
        )

    async def _find_duplicate(
        self,
        station_id: int,
        trap_id: int | None,
        captured: datetime,
        sha256: str,
        historical: bool,
    ) -> tuple[TrapImage, Detection] | None:
        if historical:
            return await self.repo.find_demo_observation(station_id, captured, sha256)
        assert trap_id is not None  # normal mode always resolves an existing session
        return await self.repo.find_by_sha(trap_id, sha256)

    async def _demo_window(
        self, station_id: int, moment: datetime, now: datetime
    ) -> tuple[datetime, datetime] | None:
        previous_end, next_start = await self.repo.session_bounds(station_id, moment)
        window = demo_window(moment, previous_end=previous_end, next_start=next_start, now=now)
        return None if window is None else (window.started_at, window.ended_at)

    async def _create_demo_session(
        self, station: Station, moment: datetime, now: datetime
    ) -> TrapSession:
        """Historical DEMO session for ``moment`` (caller holds the station row lock,
        so the gap cannot change meanwhile; same transaction as the image)."""
        previous_end, next_start = await self.repo.session_bounds(station.id, moment)
        window = demo_window(moment, previous_end=previous_end, next_start=next_start, now=now)
        if window is None:
            raise ConflictException(ErrorCode.TRAP_SESSION_CONFLICT)
        base = demo_code_base(station.code, station.id, window)
        trap = TrapSession(
            code=next_code(base, await self.repo.session_codes_like(base)),
            station_id=station.id,
            started_at=window.started_at,
            ended_at=window.ended_at,
            status=TrapSessionStatus.CLOSED,
            origin=TrapSessionOrigin.DEMO_HISTORICAL,
            trap_type=DEMO_TRAP_TYPE,
            note=DEMO_SESSION_NOTE.format(day=window.local_day),
        )
        await self.repo.add(trap)
        return trap

    async def _session_response(self, trap_session_id: str) -> TrapSessionResponse | None:
        async with self.session.begin():
            trap = await self.repo.get_session(int(trap_session_id))
            return None if trap is None else TrapSessionResponse.from_model(trap)

    async def _duplicate(self, detection_id: int) -> AnalyzeOutcome:
        """Same photo in the same trap session: return the PENDING draft (idempotent
        retry); a confirmed (VERIFIED/ADJUSTED/REJECTED) one is a 409. The stored
        record is never changed (capture time, station)."""
        item = await self._item(detection_id, with_station=False)
        if item.detection.verification is not VerificationStatus.PENDING:
            raise ConflictException(
                ErrorCode.IMAGE_ALREADY_PROCESSED,
                details=[
                    {
                        "field": "file",
                        "location": "body",
                        "code": ErrorCode.IMAGE_ALREADY_PROCESSED.value,
                        "message": f"Kết quả đã có: {item.detection.id}",
                    }
                ],
            )
        return AnalyzeOutcome(
            AnalyzeImageResponse(
                image=item.image,
                detection=item.detection,
                duplicate=True,
                trap_session=await self._session_response(item.image.trap_session_id),
            ),
            created=False,
        )

    async def _store_annotated(
        self,
        validated: ValidatedImage,
        result: InferenceResult,
        uploaded: _Uploaded,
        now: datetime,
    ) -> str | None:
        """Render the model boxes and store the image; a failure only drops it."""
        try:
            rendered = await asyncio.to_thread(render_annotations, validated.image, result)
        except (ValueError, OSError) as exc:
            logger.warning("Annotated image not rendered ({})", type(exc).__name__)
            return None
        key = generate_object_key("annotated", "jpg", now=now)
        uploaded.objects.append((self._annotated, key))
        try:
            await self.storage.put_bytes(
                self._annotated, key, rendered.content, content_type=rendered.media_type
            )
        except StorageError as exc:
            logger.warning("Annotated image not stored ({}); continuing without it", exc.error_code)
            uploaded.objects.remove((self._annotated, key))
            await self._compensate([(self._annotated, key)])
            return None
        return key

    async def _persist(
        self,
        user: CurrentUser,
        *,
        station_id: int,
        trap_id: int | None,
        historical: bool,
        captured: datetime,
        time_source: CaptureTimeSource,
        received_at: datetime,
        processed_at: datetime,
        source: ImageSource,
        file_name: str,
        original_key: str,
        content_type: str,
        validated: ValidatedImage,
        result: InferenceResult,
        info: ModelInfo,
        annotated_key: str | None,
    ) -> int:
        async with self.session.begin():
            # Same lock as trap session start/close: the session cannot change
            # under us between this check and the commit.
            station = await self.repo.get_station(station_id, for_update=True)
            if station is None:
                raise NotFoundException(ErrorCode.STATION_NOT_FOUND)
            current = await self.repo.session_containing(station_id, captured)
            created_session: str | None = None
            if current is None:
                if not historical or trap_id is not None:
                    raise ConflictException(ErrorCode.TRAP_SESSION_CONFLICT)
                current = await self._create_demo_session(station, captured, received_at)
                created_session = current.code
            elif trap_id is not None and current.id != trap_id:
                raise ConflictException(ErrorCode.TRAP_SESSION_CONFLICT)
            # trap_id None + a session now holds the moment: created by a concurrent
            # historical request for the same day, shared (grouping rule A).
            image = TrapImage(
                station_id=station_id,
                trap_session_id=current.id,
                source=source,
                original_filename=file_name,
                bucket=self._originals,
                object_key=original_key,
                content_type=content_type,
                size_bytes=validated.info.size_bytes,
                sha256=validated.info.sha256,
                width=validated.width,
                height=validated.height,
                captured_at=captured,
                captured_at_source=time_source,
                uploaded_at=received_at,
                uploaded_by=user.id,
            )
            await self.repo.add(image)
            detection = Detection(
                trap_image_id=image.id,
                model_version=result.model_version,
                model_architecture=info.architecture or "unknown",
                model_sha256=info.sha256,
                inference_device=info.device,
                image_size=info.image_size,
                confidence_threshold=result.confidence_threshold,
                iou_threshold=info.iou_threshold,
                max_detections=info.max_detections,
                target_class_id=result.target_class_id,
                target_class_name=result.target_class_name,
                model_pest_count=result.pest_count,
                model_detection_count=result.detection_count,
                queue_ms=result.timing.queue_ms,
                inference_ms=result.timing.inference_ms,
                processed_at=processed_at,
                annotated_bucket=self._annotated if annotated_key else None,
                annotated_object_key=annotated_key,
                verification_status=VerificationStatus.PENDING,
                note="",
            )
            await self.repo.add(detection)
            await self.repo.add(
                *(
                    DetectionBox(
                        detection_id=detection.id,
                        source=BoxSource.MODEL,
                        class_id=item.class_id,
                        class_name=item.class_name,
                        confidence=item.confidence,
                        x1=item.bounding_box.x1,
                        y1=item.bounding_box.y1,
                        x2=item.bounding_box.x2,
                        y2=item.bounding_box.y2,
                        rejected=False,
                    )
                    for item in result.detections
                ),
                self._activity(
                    user,
                    station,
                    f"Phân tích ảnh AI — {station.code}",
                    f"Mô hình phát hiện {result.pest_count} rầy chổng cánh (chưa xác minh); "
                    f"nguồn ảnh: {'ảnh mẫu demo' if source is ImageSource.SAMPLE else 'tải lên'}."
                    + _historical_note(captured, created_session, historical),
                ),
            )
            return detection.id

    @staticmethod
    def _activity(user: CurrentUser, station: Station, title: str, description: str) -> Activity:
        return new_activity(
            user,
            ActivityKind.DETECTION,
            title,
            description,
            farm_id=station.farm_id,
            station_id=station.id,
            link=f"/stations/{station.id}?tab=detections",
        )

    async def _compensate(self, objects: Sequence[tuple[str, str]]) -> None:
        """Remove objects of a request that did not commit (best effort). Shielded so
        a cancelled request still finishes its cleanup; failures are logged with the
        object reference for manual cleanup (orphan, no database row)."""
        for bucket, key in objects:
            try:
                await asyncio.shield(self.storage.delete_object(bucket, key))
            except (StorageError, asyncio.CancelledError) as exc:
                logger.error(
                    "Orphan object requires cleanup: bucket={} key={} ({})",
                    bucket,
                    key,
                    type(exc).__name__,
                )

    # ================================================================== confirm
    async def confirm(
        self, user: CurrentUser, detection_id: int, payload: SaveDetectionRequest
    ) -> SaveDetectionResponse:
        if payload.detection_id != detection_id:
            raise field_invalid(ErrorCode.DETECTION_MISMATCH, "detectionId")
        unchanged = False
        alert_id: int | None = None
        async with self.session.begin():
            row = await self.repo.get(detection_id, for_update=True)
            if row is None:
                raise NotFoundException(ErrorCode.DETECTION_NOT_FOUND)
            detection, image = row
            if payload.image_id != image.id:
                raise field_invalid(ErrorCode.DETECTION_MISMATCH, "imageId")
            boxes = (await self.repo.boxes([detection.id]))[detection.id]
            plan = plan_confirmation(
                payload,
                [b for b in boxes if b.source is BoxSource.MODEL],
                width=image.width,
                height=image.height,
                target_class_id=detection.target_class_id,
            )
            if detection.verification_status is not VerificationStatus.PENDING:
                if not _same_plan(_stored_plan(detection, boxes), plan):
                    raise ConflictException(ErrorCode.DETECTION_ALREADY_CONFIRMED)
                unchanged = True  # identical retry: no change, no new activity or alert
                existing = await self.alert_engine.repo.alert_for_detection(detection.id)
                alert_id = None if existing is None else existing.id
            else:
                await self._apply(user, detection, image, boxes, plan)
                # Same transaction: verification + alert + history + notification.
                outcome = await self.alert_engine.evaluate(user, detection, image)
                alert_id = None if outcome is None else outcome.alert.id
        item = await self._item(detection_id, with_station=False)
        alert = None
        if alert_id is not None:
            async with self.session.begin():
                found = await self.alert_engine.repo.get(alert_id)
                alert = None if found is None else await self.alert_views.response(found)
        return SaveDetectionResponse(
            record=item.record, detection=item.detection, alert=alert, unchanged=unchanged
        )

    async def _apply(
        self,
        user: CurrentUser,
        detection: Detection,
        image: TrapImage,
        boxes: Sequence[DetectionBox],
        plan: ConfirmationPlan,
    ) -> None:
        for box in boxes:
            if box.source is BoxSource.MODEL:
                box.rejected = box.id in plan.rejected_model_ids
        detection.verification_status = plan.status
        detection.verified_count = plan.verified_count
        detection.verified_by = user.id
        detection.verified_at = self._clock()
        detection.note = plan.note
        station = await self.repo.get_station(image.station_id)
        assert station is not None  # FK RESTRICT: the station of an image exists
        titles = {
            VerificationStatus.VERIFIED: "Xác nhận kết quả AI",
            VerificationStatus.ADJUSTED: "Hiệu chỉnh kết quả AI",
            VerificationStatus.REJECTED: "Loại bỏ ảnh không hợp lệ",
        }
        description = (
            plan.note or "Ảnh không được dùng cho thống kê giám sát."
            if plan.status is VerificationStatus.REJECTED
            else f"{plan.verified_count} rầy chổng cánh trên tấm bẫy "
            f"(mô hình: {detection.model_pest_count}), xác minh bởi {user.full_name}."
        )
        await self.repo.add(
            *(
                DetectionBox(
                    detection_id=detection.id,
                    source=BoxSource.MANUAL,
                    class_id=detection.target_class_id,
                    class_name=detection.target_class_name,
                    confidence=None,
                    x1=x1,
                    y1=y1,
                    x2=x2,
                    y2=y2,
                    rejected=rejected,
                )
                for x1, y1, x2, y2, rejected in plan.manual_boxes
            ),
            self._activity(user, station, f"{titles[plan.status]} — {station.code}", description),
        )

    # ================================================================== discard
    async def discard(self, user: CurrentUser, detection_id: int) -> None:
        """Delete a PENDING draft (detection, boxes, image row) then its objects."""
        async with self.session.begin():
            row = await self.repo.get(detection_id, for_update=True)
            if row is None:
                raise NotFoundException(ErrorCode.DETECTION_NOT_FOUND)
            detection, image = row
            if detection.verification_status is not VerificationStatus.PENDING:
                raise ConflictException(ErrorCode.DETECTION_NOT_PENDING)
            objects = [(image.bucket, image.object_key)]
            if detection.annotated_bucket and detection.annotated_object_key:
                objects.append((detection.annotated_bucket, detection.annotated_object_key))
            station = await self.repo.get_station(image.station_id)
            assert station is not None
            await self.repo.delete_detection(detection, image)
            await self.repo.add(
                self._activity(
                    user,
                    station,
                    f"Bỏ kết quả AI chưa xác minh — {station.code}",
                    f"Ảnh {image.original_filename} và kết quả nháp đã được xóa.",
                )
            )
        # Committed: the rows are gone. Object removal failures are only logged.
        for bucket, key in objects:
            try:
                await self.storage.delete_object(bucket, key)
            except StorageError as exc:
                logger.error(
                    "Orphan object requires cleanup after discard: bucket={} key={} ({})",
                    bucket,
                    key,
                    exc.error_code,
                )

    # ================================================================== reads
    async def list_detections(self, query: DetectionQuery) -> list[DetectionItemResponse]:
        async with self.session.begin():
            rows = await self.repo.list_detections(query)
            boxes = await self.repo.boxes([d.id for d, _ in rows])
            stations = await self.repo.stations({image.station_id for _, image in rows})
        records = await self.monitoring.records_for_detections(
            [d.id for d, _ in rows if d.verification_status in OBSERVATION_STATUSES]
        )
        return [
            DetectionItemResponse(
                detection=self._detection(d, image, boxes[d.id]),
                image=self._image(image, d),
                station=_station(stations.get(image.station_id)),
                record=records.get(d.id),
            )
            for d, image in rows
        ]

    async def get(self, detection_id: int) -> DetectionItemResponse:
        return await self._item(detection_id, with_station=True)

    async def _item(self, detection_id: int, *, with_station: bool) -> DetectionItemResponse:
        async with self.session.begin():
            row = await self.repo.get(detection_id)
            if row is None:
                raise NotFoundException(ErrorCode.DETECTION_NOT_FOUND)
            detection, image = row
            boxes = (await self.repo.boxes([detection.id]))[detection.id]
            station = await self.repo.get_station(image.station_id) if with_station else None
        records = await self.monitoring.records_for_detections([detection.id])
        return DetectionItemResponse(
            detection=self._detection(detection, image, boxes),
            image=self._image(image, detection),
            station=_station(station),
            record=records.get(detection.id),
        )

    async def station_images(
        self,
        station_id: int,
        *,
        trap_session_id: int | None,
        start: datetime | None,
        end: datetime | None,
        limit: int,
    ) -> list[CaptureImageResponse]:
        async with self.session.begin():
            if await self.repo.get_station(station_id) is None:
                raise NotFoundException(ErrorCode.STATION_NOT_FOUND)
            rows = await self.repo.station_images(
                station_id, trap_session_id=trap_session_id, start=start, end=end, limit=limit
            )
        return [self._image(image, detection) for image, detection in rows]

    # ================================================================== mapping
    def _image(self, image: TrapImage, detection: Detection | None) -> CaptureImageResponse:
        return CaptureImageResponse.from_model(
            image, detection, self.images.url_for(image.bucket, image.object_key)
        )

    def _detection(
        self, detection: Detection, image: TrapImage, boxes: Sequence[DetectionBox]
    ) -> DetectionResponse:
        target = detection.target_class_id
        accepted = [b for b in boxes if b.class_id == target and not b.rejected]
        model_scores = [
            b.confidence
            for b in boxes
            if b.source is BoxSource.MODEL and not b.rejected and b.confidence is not None
        ]
        return DetectionResponse(
            id=to_api_id(detection.id),
            image_id=to_api_id(image.id),
            station_id=to_api_id(image.station_id),
            trap_session_id=to_api_id(image.trap_session_id),
            model_name=model_display_name(detection.model_architecture, detection.model_version),
            model_version=detection.model_version,
            model_sha256=detection.model_sha256,
            target_name=TARGET_DISPLAY_NAME,
            scientific_name=SCIENTIFIC_NAME,
            boxes=[_box(b, image, target) for b in boxes],
            count=len(accepted),
            raw_count=detection.model_pest_count,
            verified_count=detection.verified_count,
            avg_confidence=round(sum(model_scores) / len(model_scores), 4) if model_scores else 0.0,
            processing_ms=math.ceil(detection.inference_ms),
            confidence_threshold=detection.confidence_threshold,
            iou_threshold=detection.iou_threshold,
            image_size=detection.image_size,
            inference_device=detection.inference_device,
            verification=detection.verification_status,
            verified_by=detection.verified_by,
            verified_at=detection.verified_at,
            note=detection.note,
            annotated_image_ref=self.images.maybe_url(
                detection.annotated_bucket, detection.annotated_object_key
            ),
            processed_at=detection.processed_at,
            created_at=detection.created_at,
        )


def _box(box: DetectionBox, image: TrapImage, target_class_id: int) -> BoundingBoxResponse:
    return BoundingBoxResponse(
        id=to_api_id(box.id),
        x=round(box.x1 / image.width, 4),
        y=round(box.y1 / image.height, 4),
        w=round((box.x2 - box.x1) / image.width, 4),
        h=round((box.y2 - box.y1) / image.height, 4),
        label=TARGET_DISPLAY_NAME if box.class_id == target_class_id else box.class_name,
        class_id=box.class_id,
        confidence=box.confidence,
        source=box.source,
        rejected=box.rejected,
    )


def _station(station: Station | None) -> StationDetailResponse | None:
    return None if station is None else StationDetailResponse.from_model(station)
