"""UNIT: BE-07 pure logic — signed image tokens, confirmation rules, monitoring
formulas, sample manifest, settings and log redaction. No service is contacted."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from configs.exceptions import AppException
from src.core.middleware.request_id import loggable_path
from src.db.models import DetectionBox
from src.db.models.enums import BoxSource, CaptureTimeSource, VerificationStatus
from src.modules.detections.samples import (
    MANIFEST_KEY,
    SampleEntry,
    object_key_for,
    parse_manifest,
    render_manifest,
    sample_id_for,
)
from src.modules.detections.schemas import SaveDetectionRequest
from src.modules.detections.service import (
    model_display_name,
    plan_confirmation,
)
from src.modules.images.service import ImageUrlService
from src.modules.images.tokens import ImageScope, ImageTokenError, ImageTokenSigner
from src.modules.monitoring.repository import Observation
from src.modules.monitoring.service import (
    aggregate_by_period,
    date_bounds,
    enumerate_periods,
    period_key,
    period_label,
)
from src.utils.text import safe_file_name
from tests.support import UNIT_IMAGE_URL_SECRET, unit_settings

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 19, 5, 0, tzinfo=UTC)
SHA = "a" * 64
DEMO_ACCOUNTS: dict[str, Any] = {
    "DEMO_AUTH_ENABLED": True,
    "DEMO_ADMIN_PASSWORD": "admin-pass-1",
    "DEMO_FARMER_PASSWORD": "farmer-pass-1",
    "DEMO_TECHNICIAN_PASSWORD": "tech-pass-1",
}
SIGNER = ImageTokenSigner(UNIT_IMAGE_URL_SECRET.encode(), 900)
KEY = "trap-images/2026/12/" + "b" * 32 + ".jpg"


def detail_field(exc: AppException) -> str | None:
    detail = exc.details[0]
    return str(detail["field"]) if isinstance(detail, Mapping) else detail.field


def error_code(exc: BaseException) -> str:
    assert isinstance(exc, AppException)
    return exc.error_code.value


# ------------------------------------------------------------------ image tokens
def test_token_round_trip_and_expiry() -> None:
    token, expires = SIGNER.sign(ImageScope.ORIGINALS, KEY, now=NOW)
    assert expires == NOW + timedelta(seconds=900)
    ref = SIGNER.verify(token, now=NOW + timedelta(seconds=899))
    assert (ref.scope, ref.key, ref.content_type) == (ImageScope.ORIGINALS, KEY, "image/jpeg")
    with pytest.raises(ImageTokenError) as info:
        SIGNER.verify(token, now=NOW + timedelta(seconds=900))
    assert info.value.expired


def test_tampered_or_foreign_tokens_are_rejected() -> None:
    token, _ = SIGNER.sign(ImageScope.DETECTIONS, "annotated/2026/12/" + "c" * 32 + ".jpg", now=NOW)
    version, payload, signature = token.split(".")
    flipped = signature[:-1] + ("A" if signature[-1] != "A" else "B")
    other = ImageTokenSigner(b"x" * 40, 900).sign(ImageScope.ORIGINALS, KEY, now=NOW)[0]
    forged_payload = token.replace(payload, payload[:-2] + "AA")
    for bad in (
        f"{version}.{payload}.{flipped}",
        other,
        forged_payload,
        "",
        "v2." + token[3:],
        token + "x",
        "../../etc/passwd",
        "v1." + "A" * 800 + "." + signature,
    ):
        with pytest.raises(ImageTokenError) as info:
            SIGNER.verify(bad, now=NOW)
        assert not info.value.expired


def test_only_image_objects_of_allowed_prefixes_can_be_signed() -> None:
    for scope, key in (
        (ImageScope.ORIGINALS, MANIFEST_KEY),  # JSON catalog is not an image
        (ImageScope.ORIGINALS, "annotated/2026/12/x.jpg"),  # wrong bucket role
        (ImageScope.DETECTIONS, KEY),
        (ImageScope.ORIGINALS, "reports/2026/12/x.pdf"),
        (ImageScope.ORIGINALS, "trap-images/../secret.jpg"),
        (ImageScope.ORIGINALS, "trap-images/2026/12/x.gif"),
    ):
        with pytest.raises(ImageTokenError):
            SIGNER.sign(scope, key, now=NOW)


def test_image_url_service_uses_configured_base_url_and_bucket_roles() -> None:
    settings = unit_settings(
        **DEMO_ACCOUNTS,
        IMAGE_URL_SECRET=UNIT_IMAGE_URL_SECRET,
        PUBLIC_BASE_URL="https://api.example.test/",
    )
    service = ImageUrlService(settings, clock=lambda: NOW)
    url = service.url_for(settings.MINIO_BUCKET_ORIGINALS, KEY)
    assert url.startswith("https://api.example.test/api/v1/images/v1.")
    token = url.rsplit("/", 1)[1]
    resolved = service.resolve(token, now=NOW)
    assert (resolved.bucket, resolved.key, resolved.max_age) == (
        settings.MINIO_BUCKET_ORIGINALS,
        KEY,
        900,
    )
    assert service.maybe_url(None, None) is None
    with pytest.raises(ValueError):
        service.url_for(settings.MINIO_BUCKET_REPORTS, "reports/x.jpg")
    with pytest.raises(AppException) as expired:
        service.resolve(token, now=NOW + timedelta(hours=1))
    assert (expired.value.status_code, error_code(expired.value)) == (403, "IMAGE_TOKEN_EXPIRED")
    with pytest.raises(AppException) as invalid:
        service.resolve(token[:-3] + "abc", now=NOW)
    assert error_code(invalid.value) == "IMAGE_TOKEN_INVALID"


def test_access_log_redacts_image_tokens() -> None:
    assert loggable_path("/api/v1/images/v1.abc.def") == "/api/v1/images/<redacted>"
    assert loggable_path("/api/v1/stations/3/images") == "/api/v1/stations/3/images"


# ------------------------------------------------------------------ confirmation
def _model_boxes(count: int) -> list[DetectionBox]:
    return [
        DetectionBox(
            id=index + 1,
            source=BoxSource.MODEL,
            class_id=0,
            class_name="ray_chong_canh",
            confidence=0.9,
            x1=10.0 * index,
            y1=0.0,
            x2=10.0 * index + 5,
            y2=5.0,
            rejected=False,
        )
        for index in range(count)
    ]


def _payload(
    verification: str, boxes: list[dict[str, Any]], note: str = ""
) -> SaveDetectionRequest:
    return SaveDetectionRequest.model_validate(
        {
            "imageId": "1",
            "detectionId": "1",
            "verification": verification,
            "boxes": boxes,
            "note": note,
        }
    )


def _model_ref(box_id: int, rejected: bool = False) -> dict[str, Any]:
    # Same geometry as ``_model_boxes`` on a 100 x 50 image, as the API returns it.
    return {
        "id": str(box_id),
        "x": 0.1 * (box_id - 1),
        "y": 0,
        "w": 0.05,
        "h": 0.1,
        "source": "MODEL",
        "rejected": rejected,
        "confidence": 0.9,
    }


def _plan(payload: SaveDetectionRequest, boxes: list[DetectionBox]) -> Any:
    return plan_confirmation(payload, boxes, width=100, height=50, target_class_id=0)


def test_verified_keeps_model_count() -> None:
    boxes = _model_boxes(3)
    plan = _plan(_payload("VERIFIED", [_model_ref(1), _model_ref(2), _model_ref(3)]), boxes)
    assert (plan.status, plan.verified_count, plan.manual_boxes) == (
        VerificationStatus.VERIFIED,
        3,
        (),
    )
    # Absent model boxes stay accepted; the count is computed by the backend.
    assert _plan(_payload("VERIFIED", []), boxes).verified_count == 3


def test_adjusted_counts_accepted_model_and_manual_boxes() -> None:
    boxes = _model_boxes(3)
    manual = {"x": 0.5, "y": 0.5, "w": 0.1, "h": 0.2, "source": "MANUAL", "confidence": None}
    plan = _plan(_payload("ADJUSTED", [_model_ref(1, rejected=True), manual]), boxes)
    assert plan.status is VerificationStatus.ADJUSTED
    assert plan.rejected_model_ids == frozenset({1})
    assert plan.verified_count == 2 + 1
    assert plan.manual_boxes == ((50.0, 25.0, 60.0, 35.0, False),)
    # A rejected manual box is kept as an adjustment but not counted.
    rejected_manual = {**manual, "rejected": True}
    assert _plan(_payload("ADJUSTED", [rejected_manual]), boxes).verified_count == 3
    # Verified count can legitimately be zero (all boxes rejected): not REJECTED.
    zero = _plan(_payload("ADJUSTED", [_model_ref(i, True) for i in (1, 2, 3)]), boxes)
    assert (zero.status, zero.verified_count) == (VerificationStatus.ADJUSTED, 0)


def test_rejected_is_not_an_observation_and_ignores_boxes() -> None:
    plan = _plan(_payload("REJECTED", [_model_ref(1, True)], note="  mờ  "), _model_boxes(2))
    assert (plan.status, plan.verified_count, plan.rejected_model_ids, plan.note) == (
        VerificationStatus.REJECTED,
        None,
        frozenset(),
        "mờ",
    )


@pytest.mark.parametrize(
    ("verification", "boxes", "field"),
    [
        ("VERIFIED", [_model_ref(1, True)], "verification"),
        ("ADJUSTED", [], "verification"),
        ("VERIFIED", [_model_ref(99)], "boxes[0]"),
        ("VERIFIED", [_model_ref(1), _model_ref(1)], "boxes[1]"),
        (
            "ADJUSTED",
            [{"x": 0.9, "y": 0, "w": 0.2, "h": 0.1, "confidence": None, "source": "MANUAL"}],
            "boxes[0]",
        ),
        (
            "ADJUSTED",
            [{"x": -0.1, "y": 0, "w": 0.2, "h": 0.1, "confidence": None, "source": "MANUAL"}],
            "boxes[0]",
        ),
        (
            "ADJUSTED",
            [{"x": 0.1, "y": 0, "w": 0, "h": 0.1, "confidence": None, "source": "MANUAL"}],
            "boxes[0]",
        ),
        (
            "ADJUSTED",
            [{"x": 0.1, "y": 0, "w": 0.1, "h": 0.1, "confidence": 1, "source": "MANUAL"}],
            "boxes[0]",
        ),
        (
            "ADJUSTED",
            [{"x": 0.1, "y": 0, "w": 0.1, "h": 0.1, "label": "Ruồi", "source": "MANUAL"}],
            "boxes[0]",
        ),
        # BE-10A FIX-01: immutable MODEL output, no MANUAL box impersonating a model box.
        ("VERIFIED", [{**_model_ref(1), "x": 0.3}], "boxes[0]"),
        ("VERIFIED", [{**_model_ref(1), "w": 0.5}], "boxes[0]"),
        ("VERIFIED", [{**_model_ref(1), "confidence": 0.99}], "boxes[0]"),
        ("VERIFIED", [{**_model_ref(1), "label": "Ruồi"}], "boxes[0]"),
        ("ADJUSTED", [{**_model_ref(2), "source": "MANUAL", "confidence": None}], "boxes[0]"),
    ],
)
def test_invalid_confirmations_are_422(
    verification: str, boxes: list[dict[str, Any]], field: str
) -> None:
    with pytest.raises(AppException) as info:
        _plan(_payload(verification, boxes), _model_boxes(2))
    assert info.value.status_code == 422
    assert detail_field(info.value) == field


def test_non_finite_coordinates_are_rejected_by_the_schema() -> None:
    with pytest.raises(ValidationError):
        _payload("ADJUSTED", [{"x": float("nan"), "y": 0, "w": 0.1, "h": 0.1, "source": "MANUAL"}])


def test_file_name_and_model_name_helpers() -> None:
    assert safe_file_name("../../etc/passwd") == "passwd"
    assert safe_file_name("C:\\Users\\a\\bẫy 01.jpg") == "bẫy 01.jpg"
    assert safe_file_name("") == "image"
    assert len(safe_file_name("x" * 400)) == 255
    assert model_display_name("yolo26n", "v3") == "YOLO26n (v3)"


# ------------------------------------------------------------------ monitoring math
def _obs(
    station: int, session: int, captured: datetime, count: int, prev: int | None
) -> Observation:
    return Observation(
        detection_id=1,
        image_id=1,
        station_id=station,
        farm_id=1,
        plot_id=1,
        trap_session_id=session,
        captured_at=captured,
        captured_at_source=CaptureTimeSource.CLIENT,
        uploaded_at=captured,
        trap_count=count,
        previous_count=prev,
        verification=VerificationStatus.VERIFIED,
        verified_at=captured,
        created_at=captured,
        station_code="CP-01",
        station_name="Trạm",
        plot_name="Lô",
        session_code="TS",
        bucket="b",
        object_key="k",
    )


def test_new_count_semantics() -> None:
    assert _obs(1, 1, NOW, 4, None).new_count == 4  # first of the session: baseline
    assert _obs(1, 1, NOW, 6, 4).new_count == 2
    assert _obs(1, 1, NOW, 6, 6).new_count == 0
    assert _obs(1, 1, NOW, 3, 6).new_count is None  # decrease: unknown, never negative


def test_local_calendar_periods() -> None:
    late_utc = datetime(2026, 12, 18, 17, 30, tzinfo=UTC)  # 00:30 on 19/12 in Vietnam
    assert period_key(late_utc, "day") == "2026-12-19"
    assert period_key(late_utc, "week") == "2026-12-14"  # Monday
    assert period_key(late_utc, "month") == "2026-12"
    assert period_label("2026-12-14", "week") == "14/12–20/12"
    assert period_label("2026-12", "month") == "T12/2026"
    assert period_label("2026-12-19", "day") == "19/12"
    assert enumerate_periods(date(2026, 11, 29), date(2026, 12, 2), "month") == [
        "2026-11",
        "2026-12",
    ]
    start, end = date_bounds(date(2026, 12, 19), date(2026, 12, 19))
    assert start == datetime(2026, 12, 18, 17, 0, tzinfo=UTC)
    assert end == datetime(2026, 12, 19, 17, 0, tzinfo=UTC)
    with pytest.raises(AppException):
        date_bounds(date(2026, 12, 20), date(2026, 12, 19))


def test_trend_aggregation_never_adds_photos_of_one_trap() -> None:
    day = datetime(2026, 12, 19, 1, tzinfo=UTC)
    items = [
        _obs(1, 1, day, 5, None),
        _obs(1, 1, day + timedelta(hours=2), 7, 5),
        _obs(1, 1, day + timedelta(days=1), 3, 7),  # decrease: new count unknown
        _obs(2, 2, day, 0, None),  # zero is data, not missing
    ]
    trap = aggregate_by_period(items, "day", "trap")
    assert trap["2026-12-19"] == {1: 7, 2: 0}
    assert trap["2026-12-20"] == {1: 3}
    new = aggregate_by_period(items, "day", "new")
    assert new["2026-12-19"] == {1: 5 + 2, 2: 0}
    assert new["2026-12-20"] == {1: 0}
    assert "2026-12-21" not in trap  # missing period -> rendered as null


# ------------------------------------------------------------------ sample manifest
def _entry(sha: str = SHA) -> SampleEntry:
    return SampleEntry(
        id=sample_id_for(sha),
        sha256=sha,
        key=object_key_for(sha, "image/jpeg"),
        file_name="V1 B01 01.jpg",
        content_type="image/jpeg",
        size_bytes=10,
        width=4,
        height=3,
    )


def test_manifest_round_trip_and_strict_validation() -> None:
    entries = [_entry("b" * 64), _entry()]
    data = render_manifest(entries)
    assert render_manifest(list(reversed(entries))) == data  # deterministic
    assert parse_manifest(data) == sorted(entries, key=lambda e: (e.file_name, e.id))
    assert sample_id_for(SHA) == "smp-" + "a" * 16
    document: dict[str, Any] = json.loads(data)

    def clone() -> dict[str, Any]:
        copy: dict[str, Any] = json.loads(json.dumps(document))
        return copy

    variants = [clone()]
    variants[0]["version"] = 2
    for key, value in (
        ("key", "trap-images/x.jpg"),
        ("id", "smp-0000000000000000"),
        ("content_type", "image/gif"),
    ):
        variant = clone()
        variant["samples"][0][key] = value
        variants.append(variant)
    duplicate = clone()
    duplicate["samples"].append(dict(duplicate["samples"][1]))
    variants.append(duplicate)
    for broken in variants:
        with pytest.raises((ValueError, KeyError)):
            parse_manifest(json.dumps(broken).encode())


# ------------------------------------------------------------------ settings
def test_ai_can_be_enabled_and_image_secret_rules() -> None:
    assert unit_settings(AI_ENABLED=True).AI_ENABLED is True
    demo = DEMO_ACCOUNTS
    with pytest.raises(ValidationError, match="IMAGE_URL_SECRET is required"):
        unit_settings(**demo, IMAGE_URL_SECRET=None)
    with pytest.raises(ValidationError, match="32\\+ characters"):
        unit_settings(**demo, IMAGE_URL_SECRET="short")
    with pytest.raises(ValidationError, match="must differ"):
        unit_settings(
            **demo,
            IMAGE_URL_SECRET="unit-test-minio-secret" * 2,
            MINIO_SECRET_KEY="unit-test-minio-secret" * 2,
        )
    ok = unit_settings(**demo, IMAGE_URL_SECRET=UNIT_IMAGE_URL_SECRET)
    assert isinstance(ok.IMAGE_URL_SECRET, SecretStr)
    assert UNIT_IMAGE_URL_SECRET not in repr(ok)
    # Without demo authentication a placeholder is accepted but never used for signing.
    off = unit_settings(IMAGE_URL_SECRET="change_me_image_secret")
    with pytest.raises(AppException):
        ImageUrlService(off).url_for(off.MINIO_BUCKET_ORIGINALS, KEY)


def test_public_base_url_rules() -> None:
    assert (
        unit_settings(PUBLIC_BASE_URL="http://localhost:8000/").PUBLIC_BASE_URL
        == "http://localhost:8000"
    )
    for bad in ("ftp://x", "http://u:p@host", "http://host?x=1", "localhost:8000"):
        with pytest.raises(ValidationError):
            unit_settings(PUBLIC_BASE_URL=bad)
    with pytest.raises(ValidationError, match="https"):
        unit_settings(APP_ENV="production", DB_PASSWORD="x" * 16, MINIO_SECRET_KEY="y" * 16)
    assert unit_settings().database_target() == "127.0.0.1:1/unit_db"


@pytest.mark.parametrize("source", ["__missing__", None, "AI", "model", ""])
def test_box_source_is_required_and_strict(source: Any) -> None:
    """BE-10A FIX-01: never default a box to MANUAL (that double-counted model boxes)."""
    box: dict[str, Any] = {"id": "1", "x": 0, "y": 0, "w": 0.05, "h": 0.1, "rejected": False}
    if source != "__missing__":
        box["source"] = source
    with pytest.raises(ValidationError):
        _payload("VERIFIED", [box])


def test_returned_model_boxes_are_accepted_unchanged() -> None:
    """A box as the API returns it (rounded to 4 decimals, display label) is valid."""
    boxes = _model_boxes(2)
    returned = [
        {**_model_ref(i), "x": round(0.1 * (i - 1), 4) + 0.00004, "label": "Rầy chổng cánh"}
        for i in (1, 2)
    ]
    plan = _plan(_payload("VERIFIED", returned), boxes)
    assert (plan.status, plan.verified_count) == (VerificationStatus.VERIFIED, 2)
    assert _plan(_payload("VERIFIED", [{**_model_ref(1), "label": "ray_chong_canh"}]), boxes)
