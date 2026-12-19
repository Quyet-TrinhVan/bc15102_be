"""Unit tests of BE-08 business rules (no I/O)."""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from configs.exceptions import BusinessValidationException, ErrorCode
from src.db.models.enums import AlertStatus, ReportType, RiskLevel
from src.modules.alerts.engine import alert_message, alert_title
from src.modules.alerts.service import check_transition
from src.modules.images.service import ImageUrlService
from src.modules.images.tokens import ImageScope, ImageTokenError, ImageTokenSigner
from src.modules.journals.schemas import JournalRequest
from src.modules.reports.builder import format_number
from src.modules.reports.export import render_csv
from src.modules.reports.router import content_disposition
from src.modules.reports.schemas import (
    ReportColumn,
    ReportDataResponse,
    ReportKpi,
    ReportParamsResponse,
    ReportResponse,
    ReportTable,
)
from src.modules.settings.schemas import MonitoringScheduleSchema, NotificationSettingsSchema
from src.modules.settings.service import AlertConfig, Threshold, threshold_errors
from tests.support import UNIT_IMAGE_URL_SECRET, unit_settings

pytestmark = pytest.mark.unit

NORMAL, WATCH, WARNING, CRITICAL = (
    RiskLevel.NORMAL,
    RiskLevel.WATCH,
    RiskLevel.WARNING,
    RiskLevel.CRITICAL,
)
DEMO = [(NORMAL, 0), (WATCH, 3), (WARNING, 5), (CRITICAL, 7)]


# ------------------------------------------------------------------ thresholds
def test_demo_default_thresholds_are_valid() -> None:
    assert threshold_errors(DEMO) == []


@pytest.mark.parametrize(
    "items",
    [
        [(NORMAL, 0), (WATCH, 3), (WARNING, 5)],  # missing level
        [(NORMAL, 0), (WATCH, 3), (WATCH, 4), (CRITICAL, 7)],  # duplicate level
        [(NORMAL, 1), (WATCH, 3), (WARNING, 5), (CRITICAL, 7)],  # NORMAL must be 0
        [(NORMAL, 0), (WATCH, 5), (WARNING, 5), (CRITICAL, 7)],  # not strictly increasing
        [(NORMAL, 0), (WATCH, 6), (WARNING, 5), (CRITICAL, 7)],  # decreasing
        [(NORMAL, 0), (WATCH, -1), (WARNING, 5), (CRITICAL, 7)],  # negative
        [],
    ],
)
def test_invalid_threshold_sets_are_rejected(items: list[tuple[RiskLevel, int]]) -> None:
    assert threshold_errors(items)


def test_range_labels_follow_frontend_rule() -> None:
    config = AlertConfig(
        thresholds=tuple(Threshold(level, value, level.value) for level, value in DEMO),
        min_alert_level=WATCH,
        notify_in_app=True,
    )
    assert config.range_label(WATCH) == "3–4 con/bẫy"
    assert config.range_label(WARNING) == "5–6 con/bẫy"
    assert config.range_label(CRITICAL) == "≥ 7 con/bẫy"
    assert config.levels == DEMO


# ------------------------------------------------------------------ alert texts
@pytest.mark.parametrize("level", [WATCH, WARNING, CRITICAL])
def test_alert_texts_never_prescribe_pesticides(level: RiskLevel) -> None:
    title = alert_title(level, "CP-01", 8)
    message = alert_message(level, "Cảnh báo cao", "Trạm 1", "Lô A", 8, "≥ 7 con/bẫy")
    assert "CP-01" in title and "8 con/bẫy" in title
    text = (title + message).lower()
    for forbidden in ("phun", "liều", "lít", "ml/", "g/", "thuốc trừ sâu", "hoạt chất"):
        assert forbidden not in text


# ------------------------------------------------------------------ lifecycle
@pytest.mark.parametrize(
    ("current", "target", "note"),
    [
        (AlertStatus.NEW, AlertStatus.ACKNOWLEDGED, None),
        (AlertStatus.NEW, AlertStatus.IN_PROGRESS, None),
        (AlertStatus.ACKNOWLEDGED, AlertStatus.IN_PROGRESS, None),
        (AlertStatus.IN_PROGRESS, AlertStatus.RESOLVED, "Đã kiểm tra thực địa"),
        (AlertStatus.NEW, AlertStatus.RESOLVED, "Nhận diện nhầm"),
        (AlertStatus.RESOLVED, AlertStatus.IN_PROGRESS, None),  # reopen
    ],
)
def test_allowed_transitions(current: AlertStatus, target: AlertStatus, note: str | None) -> None:
    check_transition(current, target, note)


@pytest.mark.parametrize(
    ("current", "target", "note", "code"),
    [
        (AlertStatus.NEW, AlertStatus.NEW, None, ErrorCode.INVALID_STATUS_TRANSITION),
        (
            AlertStatus.IN_PROGRESS,
            AlertStatus.ACKNOWLEDGED,
            None,
            ErrorCode.INVALID_STATUS_TRANSITION,
        ),
        (AlertStatus.ACKNOWLEDGED, AlertStatus.NEW, None, ErrorCode.INVALID_STATUS_TRANSITION),
        (AlertStatus.RESOLVED, AlertStatus.ACKNOWLEDGED, None, ErrorCode.INVALID_STATUS_TRANSITION),
        (AlertStatus.IN_PROGRESS, AlertStatus.RESOLVED, None, ErrorCode.RESOLUTION_NOTE_REQUIRED),
        (AlertStatus.IN_PROGRESS, AlertStatus.RESOLVED, "   ", ErrorCode.RESOLUTION_NOTE_REQUIRED),
    ],
)
def test_refused_transitions(
    current: AlertStatus, target: AlertStatus, note: str | None, code: ErrorCode
) -> None:
    with pytest.raises(BusinessValidationException) as raised:
        check_transition(current, target, note)
    assert raised.value.error_code is code


# ------------------------------------------------------------------ attachments / tokens
def test_attachment_scope_is_limited_to_attachment_images() -> None:
    signer = ImageTokenSigner(UNIT_IMAGE_URL_SECRET.encode(), 60)
    now = datetime(2026, 12, 19, tzinfo=UTC)
    token, _ = signer.sign(ImageScope.ATTACHMENTS, "attachments/2026/12/abc.png", now=now)
    assert signer.verify(token, now=now).key == "attachments/2026/12/abc.png"
    for key in ("reports/1/BC-0001.csv", "attachments/2026/12/a.html", "trap-images/x.jpg"):
        with pytest.raises(ImageTokenError):
            signer.sign(ImageScope.ATTACHMENTS, key, now=now)


def test_image_urls_never_cover_reports_or_other_prefixes() -> None:
    settings = unit_settings(
        DEMO_AUTH_ENABLED=True,
        DEMO_ADMIN_PASSWORD="unit-admin-1",
        DEMO_FARMER_PASSWORD="unit-farmer-1",
        DEMO_TECHNICIAN_PASSWORD="unit-tech-1",
        IMAGE_URL_SECRET=UNIT_IMAGE_URL_SECRET,
    )
    service = ImageUrlService(settings)
    assert "/images/" in service.url_for(settings.MINIO_BUCKET_ORIGINALS, "attachments/a/b.jpg")
    for bucket, key in (
        (settings.MINIO_BUCKET_REPORTS, "reports/1/BC-0001.csv"),
        (settings.MINIO_BUCKET_ORIGINALS, "other/a.jpg"),
        (settings.MINIO_BUCKET_DETECTIONS, "attachments/a.jpg"),
    ):
        with pytest.raises(ValueError):
            service.url_for(bucket, key)


def test_journal_request_refuses_inline_data_urls() -> None:
    payload = {
        "title": "Kiểm tra",
        "type": "FIELD_INSPECTION",
        "farmId": "1",
        "performedAt": "2026-12-19T08:00:00+07:00",
        "performedBy": "Kỹ thuật viên",
        "outcome": "COMPLETED",
    }
    assert JournalRequest.model_validate(payload).attachments == []
    with pytest.raises(ValidationError):
        JournalRequest.model_validate(
            {**payload, "attachments": [{"name": "a.jpg", "dataUrl": "data:image/png;base64,AA"}]}
        )


def test_settings_schemas_validate_times() -> None:
    with pytest.raises(ValidationError):
        NotificationSettingsSchema.model_validate(
            {
                "inApp": True,
                "emailSimulated": False,
                "smsSimulated": False,
                "minAlertLevel": "WATCH",
                "dailyDigest": True,
                "digestTime": "25:00",
            }
        )
    with pytest.raises(ValidationError):
        MonitoringScheduleSchema.model_validate(
            {
                "defaultCaptureTimes": [],
                "defaultFrequency": "DAILY",
                "trapReplacementDays": 14,
                "syncReminderHours": 24,
            }
        )


# ------------------------------------------------------------------ reports
def _report_data(rows: list[dict[str, str | int]]) -> ReportDataResponse:
    params = ReportParamsResponse(
        type=ReportType.ALERTS, date_from=date(2026, 12, 1), date_to=date(2026, 12, 19)
    )
    report = ReportResponse(
        id="1",
        code="BC-0001",
        title="Báo cáo cảnh báo",
        params=params,
        created_by="usr_admin",
        created_at=datetime(2026, 12, 19, tzinfo=UTC),
    )
    return ReportDataResponse(
        report=report,
        title="Báo cáo cảnh báo",
        subtitle="Báo cáo cảnh báo · Kỳ báo cáo 01/12/2026 – 19/12/2026",
        params=params,
        scope_label="Vườn bưởi Đồng Tháp",
        kpis=[ReportKpi(label="Tổng cảnh báo", value="2")],
        table=ReportTable(
            columns=[
                ReportColumn(key="code", label="Mã"),
                ReportColumn(key="note", label="Ghi chú"),
            ],
            rows=rows,
        ),
        insights=["Mật độ rầy chổng cánh tăng."],
        disclaimer=["Ngưỡng DEMO_DEFAULT chưa được chuyên gia xác nhận."],
        generated_at=datetime(2026, 12, 19, 1, 30, tzinfo=UTC),
    )


def test_csv_is_utf8_with_bom_and_vietnamese_text() -> None:
    content = render_csv(
        _report_data([{"code": "CB-2026-0001", "note": "Lộc non"}]), created_by_name="Quản trị"
    )
    assert content.startswith(b"\xef\xbb\xbf")
    text = content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["Báo cáo", "Báo cáo cảnh báo"]
    assert ["Mã báo cáo", "BC-0001"] in rows
    assert ["Thời điểm tạo (giờ Việt Nam)", "08:30 19/12/2026"] in rows
    assert ["CB-2026-0001", "Lộc non"] in rows
    assert any("DEMO_DEFAULT" in row[0] for row in rows if row)


def test_csv_neutralizes_formula_cells_but_keeps_numbers() -> None:
    content = render_csv(
        _report_data(
            [{"code": '=HYPERLINK("x")', "note": "-3"}, {"code": "@SUM(A1)", "note": "+x"}]
        ),
        created_by_name="A",
    )
    rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    assert ['\'=HYPERLINK("x")', "-3"] in rows
    assert ["'@SUM(A1)", "'+x"] in rows


def test_empty_report_table_is_explicit() -> None:
    text = render_csv(_report_data([]), created_by_name="A").decode("utf-8-sig")
    assert "Không có dữ liệu trong kỳ báo cáo." in text


def test_content_disposition_has_ascii_fallback_and_utf8_name() -> None:
    header = content_disposition("BC-0001_bao_cao_đặc_biệt.csv")
    assert header.startswith('attachment; filename="BC-0001_bao_cao___c_bi_t.csv"')
    assert "filename*=UTF-8''BC-0001_bao_cao_%C4%91%E1%BA%B7c_bi%E1%BB%87t.csv" in header


def test_vietnamese_number_format() -> None:
    assert format_number(1234567) == "1.234.567"
    assert format_number(2.5) == "2,5"
    assert format_number(None) == "—"
