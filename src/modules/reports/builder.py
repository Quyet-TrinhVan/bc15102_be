"""Report aggregation (frontend ``ReportData``, 5 report types) from persisted
records only — the same semantics as monitoring (DETECTION_WORKFLOW §8):

- observations = VERIFIED/ADJUSTED detections; PENDING drafts are counted apart;
  REJECTED photos never count;
- photos of one trap sheet are never added up: the trap count is per photo, the
  "new" count is the difference between consecutive photos of one trap session,
  session totals use the highest count of each session;
- stations without data show "—" (no data is not zero); device telemetry that
  never arrived (battery, last sync) is "—";
- dates are Asia/Ho_Chi_Minh calendar days; ``from``/``to`` inclusive.

Insights are descriptive sentences computed from the numbers; they never name a
pesticide, a dose or a spraying instruction. Thresholds are the configured
DEMO_DEFAULT values, not validated by an agronomist (stated in every report).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import ErrorCode
from src.core.ids import to_api_id
from src.db.models import Station
from src.db.models.enums import (
    AlertStatus,
    CaptureTimeSource,
    DeviceStatus,
    JournalOutcome,
    JournalType,
    ReportType,
    RiskLevel,
    VerificationStatus,
)
from src.modules.common import (
    DEMO_DEFAULT_MARKER,
    LOCAL_TZ,
    RISK_ORDER,
    THRESHOLD_LEVELS,
    field_invalid,
    level_for_count,
)
from src.modules.images.service import ImageUrlService
from src.modules.monitoring.service import (
    MAX_RANGE_DAYS,
    MonitoringFilter,
    MonitoringService,
    date_bounds,
)
from src.modules.reports.repository import ReportRepository
from src.modules.reports.schemas import (
    ReportChart,
    ReportColumn,
    ReportDataResponse,
    ReportKpi,
    ReportParams,
    ReportParamsResponse,
    ReportReferenceLine,
    ReportResponse,
    ReportSeries,
    ReportTable,
)
from src.utils.clock import Clock, utc_now

REPORT_TYPE_LABELS: dict[ReportType, str] = {
    ReportType.OVERVIEW: "Báo cáo tổng quan vùng trồng",
    ReportType.PEST_MONITORING: "Báo cáo giám sát dịch hại",
    ReportType.STATION_ACTIVITY: "Báo cáo hoạt động trạm",
    ReportType.ALERTS: "Báo cáo cảnh báo",
    ReportType.JOURNALS: "Báo cáo nhật ký canh tác",
}
RISK_LABELS: dict[RiskLevel, str] = {
    RiskLevel.NORMAL: "Bình thường",
    RiskLevel.WATCH: "Cần theo dõi",
    RiskLevel.WARNING: "Cảnh báo",
    RiskLevel.CRITICAL: "Cảnh báo cao",
}
ALERT_STATUS_LABELS: dict[AlertStatus, str] = {
    AlertStatus.NEW: "Mới",
    AlertStatus.ACKNOWLEDGED: "Đã tiếp nhận",
    AlertStatus.IN_PROGRESS: "Đang xử lý",
    AlertStatus.RESOLVED: "Đã xử lý",
}
VERIFICATION_LABELS: dict[VerificationStatus, str] = {
    VerificationStatus.PENDING: "Chờ xác minh",
    VerificationStatus.VERIFIED: "Đã xác minh",
    VerificationStatus.ADJUSTED: "Đã hiệu chỉnh",
    VerificationStatus.REJECTED: "Không hợp lệ",
}
DEVICE_LABELS: dict[DeviceStatus, str] = {
    DeviceStatus.ONLINE: "Hoạt động",
    DeviceStatus.OFFLINE: "Mất kết nối",
    DeviceStatus.MAINTENANCE: "Đang bảo trì",
    DeviceStatus.ERROR: "Lỗi thiết bị",
}
JOURNAL_TYPE_LABELS: dict[JournalType, str] = {
    JournalType.FIELD_INSPECTION: "Kiểm tra vườn",
    JournalType.PEST_INSPECTION: "Kiểm tra dịch hại",
    JournalType.TRAP_REPLACEMENT: "Thay bẫy dính",
    JournalType.DEVICE_INSTALLATION: "Lắp đặt thiết bị",
    JournalType.DEVICE_MAINTENANCE: "Bảo trì thiết bị",
    JournalType.PEST_CONTROL: "Hoạt động phòng trừ",
    JournalType.PESTICIDE_RECORD: "Ghi nhận sử dụng thuốc BVTV",
    JournalType.OTHER: "Ghi chú khác",
}
JOURNAL_OUTCOME_LABELS: dict[JournalOutcome, str] = {
    JournalOutcome.COMPLETED: "Hoàn thành",
    JournalOutcome.FOLLOW_UP: "Cần theo dõi tiếp",
    JournalOutcome.NOT_COMPLETED: "Chưa hoàn thành",
}
NO_DATA = "—"
COUNTING_NOTES = (
    "Chỉ tính ảnh đã được người dùng xác minh (VERIFIED/ADJUSTED); ảnh chờ xác minh tính "
    "riêng, ảnh bị loại (REJECTED) không được tính.",
    "Số rầy trên ảnh là số đang bám trên tấm bẫy tại thời điểm chụp; các ảnh của cùng một "
    "tấm bẫy không được cộng dồn. Rầy mới = chênh lệch giữa các ảnh liên tiếp của cùng phiên "
    "bẫy (ước lượng, không theo dõi từng cá thể).",
    "Trạm chưa có ảnh đã xác minh được ghi là không có dữ liệu (—), không phải 0.",
)
DEMO_OBSERVATION_NOTE = (
    "Kỳ báo cáo có {n} quan sát lịch sử DEMO: thời điểm quan sát do người dùng chọn khi nhập "
    "dữ liệu demo (không phải thời điểm chụp thực tế của ảnh); phiên bẫy có hậu tố DEMO được "
    "hệ thống tạo tự động, không phải phiên bẫy được ghi nhận tại vườn. Số rầy là kết quả "
    "mô hình đã được người dùng xác minh."
)
DEMO_THRESHOLD_NOTE = (
    "Ngưỡng cảnh báo là giá trị demo (DEMO_DEFAULT), chưa được chuyên gia nông học xác nhận; "
    "không dùng làm căn cứ khoa học. Quyết định xử lý cần dựa trên kiểm tra thực địa và "
    "khuyến cáo của cơ quan bảo vệ thực vật."
)


def format_number(value: int | float | None) -> str:
    """vi-VN grouping (``1.234``; decimals with a comma)."""
    if value is None:
        return NO_DATA
    if isinstance(value, float) and not value.is_integer():
        text = f"{value:,.2f}".rstrip("0").rstrip(".")
    else:
        text = f"{int(value):,}"
    return text.replace(",", "\0").replace(".", ",").replace("\0", ".")


def format_date(day: date) -> str:
    return f"{day:%d/%m/%Y}"


def format_datetime(moment: datetime | None) -> str:
    if moment is None:
        return NO_DATA
    return f"{moment.astimezone(LOCAL_TZ):%H:%M %d/%m/%Y}"


@dataclass(frozen=True, slots=True)
class ReportMeta:
    """What the builder needs of a report (saved, or a preview draft)."""

    id: str
    code: str
    title: str
    created_by: str
    created_at: datetime
    response: ReportResponse


def params_response(params: ReportParams) -> ReportParamsResponse:
    return ReportParamsResponse(
        type=params.type,
        farm_id=None if params.farm_id is None else to_api_id(params.farm_id),
        plot_id=None if params.plot_id is None else to_api_id(params.plot_id),
        station_id=None if params.station_id is None else to_api_id(params.station_id),
        date_from=params.date_from,
        date_to=params.date_to,
    )


class ReportBuilder:
    def __init__(
        self,
        session: AsyncSession,
        images: ImageUrlService,
        *,
        directory: Mapping[str, str] | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self.session = session
        self.repo = ReportRepository(session)
        self.monitoring = MonitoringService(session, images, clock=clock)
        self.directory: Mapping[str, str] = directory or {}
        self._clock = clock

    async def validate(self, params: ReportParams) -> None:
        """422 for an invalid period or a scope whose parts do not belong together."""
        date_bounds(params.date_from, params.date_to)
        if (params.date_to - params.date_from).days > MAX_RANGE_DAYS:
            raise field_invalid(
                ErrorCode.VALIDATION_ERROR, "from", "Khoảng thời gian tối đa là 2 năm."
            )
        async with self.session.begin():
            if params.farm_id is not None and await self.repo.farm(params.farm_id) is None:
                raise field_invalid(ErrorCode.FARM_NOT_FOUND, "farmId")
            if params.plot_id is not None:
                plot = await self.repo.plot(params.plot_id)
                if plot is None:
                    raise field_invalid(ErrorCode.PLOT_NOT_FOUND, "plotId")
                if params.farm_id is not None and plot.farm_id != params.farm_id:
                    raise field_invalid(ErrorCode.PLOT_NOT_IN_FARM, "plotId")
            if params.station_id is not None:
                station = await self.repo.station(params.station_id)
                if station is None:
                    raise field_invalid(ErrorCode.STATION_NOT_FOUND, "stationId")
                if (params.farm_id is not None and station.farm_id != params.farm_id) or (
                    params.plot_id is not None and station.plot_id != params.plot_id
                ):
                    raise field_invalid(
                        ErrorCode.BUSINESS_RULE_VIOLATION,
                        "stationId",
                        "Trạm giám sát không thuộc phạm vi vườn/lô đã chọn.",
                    )

    async def build(self, params: ReportParams, meta: ReportMeta) -> ReportDataResponse:
        start, end = date_bounds(params.date_from, params.date_to)
        assert start is not None and end is not None
        async with self.session.begin():
            farm = await self.repo.farm(params.farm_id) if params.farm_id else None
            plot = await self.repo.plot(params.plot_id) if params.plot_id else None
            stations = await self.repo.stations(params.farm_id, params.plot_id, params.station_id)
            station_ids = [s.id for s in stations]
            farms = await self.repo.farms(params.farm_id)
            plots = await self.repo.plots(params.farm_id, params.plot_id)
            alerts = await self.repo.alerts(station_ids, start, end)
            journals = await self.repo.journals(
                params.farm_id, params.plot_id, params.station_id, start, end
            )
            maintenance = await self.repo.maintenance(station_ids, start, end)
            thresholds = await self.repo.thresholds()
        flt = MonitoringFilter(
            farm_id=params.farm_id,
            plot_id=params.plot_id,
            station_id=params.station_id,
            date_from=params.date_from,
            date_to=params.date_to,
        )
        records = await self.monitoring.records(flt) if stations else []
        stats = await self.monitoring.stats(flt)
        current = await self.monitoring.current_counts(station_ids)
        levels = [(RiskLevel(t.level), int(t.min_count)) for t in thresholds]
        threshold_text = ", ".join(f"{t.label} ≥ {t.min_count}" for t in thresholds) or NO_DATA
        demo_default = any(DEMO_DEFAULT_MARKER in t.description for t in thresholds)
        station = next((s for s in stations if s.id == params.station_id), None)
        scope_parts = [
            farm.name if farm else "Tất cả vườn",
            plot.name if plot else None,
            f"{station.code} — {station.name}" if station else None,
        ]
        period = f"{format_date(params.date_from)} – {format_date(params.date_to)}"
        plot_names = {p.id: p.name for p in plots}
        by_station = {s.id: s for s in stations}
        peak_record = max(records, key=lambda r: r.trap_count, default=None)
        peak = peak_record.trap_count if peak_record else 0
        disclaimer = [*COUNTING_NOTES]
        demo_observations = sum(
            1 for r in records if r.captured_at_source is CaptureTimeSource.DEMO_OBSERVATION
        )
        if demo_observations:
            disclaimer.append(DEMO_OBSERVATION_NOTE.format(n=demo_observations))
        disclaimer.append(
            DEMO_THRESHOLD_NOTE
            if demo_default
            else "Ngưỡng cảnh báo do quản trị viên cấu hình; không phải khuyến cáo khoa học."
        )
        chart: ReportChart | None
        if params.type is ReportType.OVERVIEW:
            open_alerts = sum(1 for a in alerts if a.status is not AlertStatus.RESOLVED)
            kpis = [
                ReportKpi(
                    label="Vườn / lô / trạm",
                    value=f"{len(farms)} / {len(plots)} / {len(stations)}",
                ),
                ReportKpi(
                    label="Diện tích giám sát",
                    value=f"{format_number(sum(p.area_ha for p in plots))} ha",
                ),
                ReportKpi(
                    label="Rầy trên bẫy hiện tại",
                    value=format_number(stats.current_trap_total) if current else NO_DATA,
                    hint="Tổng ảnh đã xác minh mới nhất của phiên bẫy hiện tại mỗi trạm",
                ),
                ReportKpi(
                    label="Rầy mới ghi nhận trong kỳ", value=format_number(stats.new_in_range)
                ),
                ReportKpi(
                    label="Cảnh báo phát sinh",
                    value=format_number(len(alerts)),
                    hint=f"{open_alerts} chưa xử lý",
                ),
                ReportKpi(label="Nhật ký canh tác", value=format_number(len(journals))),
            ]
            chart = await self._trend_chart(params, stations)
            columns = [
                ReportColumn(key="code", label="Trạm"),
                ReportColumn(key="plot", label="Lô"),
                ReportColumn(key="records", label="Số ảnh đã xác minh", align="right"),
                ReportColumn(key="current", label="Rầy hiện tại", align="right"),
                ReportColumn(key="peak", label="Cao nhất trong kỳ", align="right"),
                ReportColumn(key="alerts", label="Cảnh báo", align="right"),
                ReportColumn(key="level", label="Mức hiện tại"),
            ]
            rows: list[dict[str, str | int]] = []
            for s in stations:
                own = [r for r in records if r.station_id == to_api_id(s.id)]
                count = current.get(s.id)
                rows.append(
                    {
                        "code": s.code,
                        "plot": plot_names.get(s.plot_id, NO_DATA),
                        "records": len(own),
                        "current": NO_DATA if count is None else count,
                        "peak": max((r.trap_count for r in own), default=0) if own else NO_DATA,
                        "alerts": sum(1 for a in alerts if a.station_id == s.id),
                        "level": NO_DATA
                        if count is None
                        else RISK_LABELS[level_for_count(count, levels)],
                    }
                )
            insights = [
                f"Trong kỳ có {len(records)} ảnh bẫy đã xác minh từ {len(stations)} trạm; "
                f"{stats.pending_records} ảnh đang chờ xác minh (không tính vào thống kê).",
                (
                    f"Mật độ cao nhất: {peak} con/bẫy tại "
                    f"{by_station[int(peak_record.station_id)].code} lúc "
                    f"{format_datetime(peak_record.captured_at)}."
                    if peak_record
                    else "Chưa có ảnh đã xác minh trong kỳ."
                ),
                f"Phát sinh {len(alerts)} cảnh báo ({open_alerts} chưa xử lý). "
                f"Ngưỡng đang áp dụng: {threshold_text}.",
            ]
        elif params.type is ReportType.PEST_MONITORING:
            kpis = [
                ReportKpi(label="Ảnh bẫy đã xác minh", value=format_number(len(records))),
                ReportKpi(
                    label="Rầy mới ghi nhận",
                    value=format_number(stats.new_in_range),
                    hint="Cộng chênh lệch giữa các ảnh liên tiếp",
                ),
                ReportKpi(
                    label="Tổng theo phiên bẫy",
                    value=format_number(stats.session_total),
                    hint="Số lớn nhất của mỗi phiên trong kỳ",
                ),
                ReportKpi(label="Mật độ cao nhất", value=f"{peak} con/bẫy" if records else NO_DATA),
                ReportKpi(label="Phiên bẫy trong kỳ", value=format_number(len(stats.sessions))),
                ReportKpi(label="Chờ xác minh", value=format_number(stats.pending_records)),
            ]
            chart = await self._trend_chart(params, stations)
            columns = [
                ReportColumn(key="date", label="Thời gian chụp"),
                ReportColumn(key="station", label="Trạm"),
                ReportColumn(key="session", label="Phiên bẫy"),
                ReportColumn(key="trap", label="Rầy trên bẫy", align="right"),
                ReportColumn(key="new", label="Rầy mới", align="right"),
                ReportColumn(key="level", label="Mức"),
                ReportColumn(key="verify", label="Xác minh"),
            ]
            rows = [
                {
                    "date": format_datetime(r.captured_at),
                    "station": r.station_code,
                    "session": r.session_code,
                    "trap": r.trap_count,
                    "new": NO_DATA if r.new_count is None else r.new_count,
                    "level": RISK_LABELS[r.risk_level],
                    "verify": VERIFICATION_LABELS[r.verification],
                }
                for r in records
            ]
            insights = [
                "Số rầy trên ảnh là số đang bám trên tấm bẫy; báo cáo không cộng trực tiếp các ảnh "
                "của cùng một tấm bẫy để tránh đếm trùng.",
                f"Tổng số rầy mới ghi nhận trong kỳ: {stats.new_in_range} con, qua "
                f"{len(stats.sessions)} phiên sử dụng bẫy.",
                *(
                    f"Phiên {x.session.code} ({x.station.code if x.station else ''}): "
                    f"{x.record_count} ảnh, cao nhất {x.final_count} con/bẫy — "
                    f"{RISK_LABELS[x.peak_level]}."
                    for x in stats.sessions[:4]
                ),
            ]
        elif params.type is ReportType.STATION_ACTIVITY:
            traps = [j for j in journals if j.type is JournalType.TRAP_REPLACEMENT]
            days = (params.date_to - params.date_from).days + 1
            ratio = round(len(records) / max(1, days * len(stations)) * 100) if stations else 0
            kpis = [
                ReportKpi(label="Số trạm", value=format_number(len(stations))),
                ReportKpi(label="Ảnh bẫy đã xác minh", value=format_number(len(records))),
                ReportKpi(
                    label="Tỷ lệ ảnh/ngày dự kiến",
                    value=f"{ratio}%",
                    hint="So với lịch chụp 1 ảnh/ngày/trạm",
                ),
                ReportKpi(label="Lần thay bẫy", value=format_number(len(traps))),
                ReportKpi(label="Lần bảo trì", value=format_number(len(maintenance))),
            ]
            chart = ReportChart(
                kind="bar",
                x_key="code",
                series=[
                    ReportSeries(key="images", name="Ảnh đã xác minh"),
                    ReportSeries(key="traps", name="Thay bẫy"),
                    ReportSeries(key="maintenance", name="Bảo trì"),
                ],
                data=[
                    {
                        "code": s.code,
                        "images": sum(1 for r in records if r.station_id == to_api_id(s.id)),
                        "traps": sum(1 for j in traps if j.station_id == s.id),
                        "maintenance": sum(1 for m in maintenance if m.station_id == s.id),
                    }
                    for s in stations
                ],
            )
            columns = [
                ReportColumn(key="code", label="Trạm"),
                ReportColumn(key="status", label="Thiết bị"),
                ReportColumn(key="images", label="Ảnh", align="right"),
                ReportColumn(key="lastCapture", label="Chụp gần nhất"),
                ReportColumn(key="lastSync", label="Đồng bộ gần nhất"),
                ReportColumn(key="battery", label="Pin", align="right"),
                ReportColumn(key="traps", label="Thay bẫy", align="right"),
                ReportColumn(key="maintenance", label="Bảo trì", align="right"),
            ]
            rows = [
                {
                    "code": s.code,
                    "status": DEVICE_LABELS[s.device_status],
                    "images": sum(1 for r in records if r.station_id == to_api_id(s.id)),
                    "lastCapture": format_datetime(
                        max(
                            (r.captured_at for r in records if r.station_id == to_api_id(s.id)),
                            default=None,
                        )
                    ),
                    "lastSync": format_datetime(s.last_sync_at),
                    "battery": NO_DATA if s.battery_percent is None else f"{s.battery_percent}%",
                    "traps": sum(1 for j in traps if j.station_id == s.id),
                    "maintenance": sum(1 for m in maintenance if m.station_id == s.id),
                }
                for s in stations
            ]
            insights = [
                "Chưa có đồng bộ thiết bị thật: ảnh được tải lên thủ công; pin và thời điểm đồng "
                "bộ chỉ hiển thị khi thiết bị đã báo về (— = chưa có dữ liệu).",
                f"Trong kỳ có {len(traps)} lần thay bẫy (mỗi lần tạo một phiên bẫy mới) và "
                f"{len(maintenance)} lần bảo trì thiết bị.",
            ]
        elif params.type is ReportType.ALERTS:
            resolved = [a for a in alerts if a.status is AlertStatus.RESOLVED and a.resolved_at]
            avg_hours = (
                sum(
                    (a.resolved_at - a.created_at).total_seconds()
                    for a in resolved
                    if a.resolved_at
                )
                / len(resolved)
                / 3600
                if resolved
                else None
            )
            kpis = [
                ReportKpi(label="Tổng cảnh báo", value=format_number(len(alerts))),
                ReportKpi(
                    label="Cảnh báo cao",
                    value=format_number(sum(1 for a in alerts if a.level is RiskLevel.CRITICAL)),
                ),
                ReportKpi(
                    label="Chưa xử lý",
                    value=format_number(
                        sum(1 for a in alerts if a.status is not AlertStatus.RESOLVED)
                    ),
                ),
                ReportKpi(
                    label="Thời gian xử lý TB",
                    value=NO_DATA
                    if avg_hours is None
                    else f"{format_number(round(avg_hours, 1))} giờ",
                ),
            ]
            chart = ReportChart(
                kind="bar",
                x_key="level",
                series=[
                    ReportSeries(key="open", name="Chưa xử lý"),
                    ReportSeries(key="resolved", name="Đã xử lý"),
                ],
                data=[
                    {
                        "level": RISK_LABELS[level],
                        "open": sum(
                            1
                            for a in alerts
                            if a.level is level and a.status is not AlertStatus.RESOLVED
                        ),
                        "resolved": sum(
                            1
                            for a in alerts
                            if a.level is level and a.status is AlertStatus.RESOLVED
                        ),
                    }
                    for level in RISK_ORDER
                    if level is not RiskLevel.NORMAL
                    and (level in THRESHOLD_LEVELS or any(a.level is level for a in alerts))
                ],
            )
            columns = [
                ReportColumn(key="code", label="Mã"),
                ReportColumn(key="date", label="Thời gian"),
                ReportColumn(key="station", label="Trạm"),
                ReportColumn(key="level", label="Mức độ"),
                ReportColumn(key="count", label="Số rầy", align="right"),
                ReportColumn(key="assignee", label="Phụ trách"),
                ReportColumn(key="status", label="Trạng thái"),
            ]
            rows = [
                {
                    "code": a.code,
                    "date": format_datetime(a.created_at),
                    "station": by_station[a.station_id].code
                    if a.station_id in by_station
                    else NO_DATA,
                    "level": RISK_LABELS[a.level],
                    "count": a.pest_count,
                    "assignee": self.directory.get(a.assignee_id or "", NO_DATA),
                    "status": ALERT_STATUS_LABELS[a.status],
                }
                for a in alerts
            ]
            insights = [
                f"Trong kỳ phát sinh {len(alerts)} cảnh báo; {len(resolved)} đã xử lý"
                + (
                    f", thời gian xử lý trung bình {format_number(round(avg_hours, 1))} giờ."
                    if avg_hours is not None
                    else "."
                ),
                "Cảnh báo được tạo từ ảnh đã xác minh của phiên bẫy hiện tại khi mật độ trên một "
                f"tấm bẫy đạt ngưỡng (ngưỡng đang áp dụng: {threshold_text}); mỗi trạm có tối đa "
                "một cảnh báo đang mở, mức tăng thì cảnh báo được nâng mức.",
                "Hệ thống chỉ đưa ra khuyến nghị kiểm tra và xác minh thực địa, không chỉ định "
                "thuốc hay liều lượng.",
            ]
        else:
            kpis = [
                ReportKpi(label="Tổng nhật ký", value=format_number(len(journals))),
                ReportKpi(
                    label="Kiểm tra vườn / dịch hại",
                    value=format_number(
                        sum(
                            1
                            for j in journals
                            if j.type in (JournalType.FIELD_INSPECTION, JournalType.PEST_INSPECTION)
                        )
                    ),
                ),
                ReportKpi(
                    label="Thay bẫy",
                    value=format_number(
                        sum(1 for j in journals if j.type is JournalType.TRAP_REPLACEMENT)
                    ),
                ),
                ReportKpi(
                    label="Phòng trừ / ghi nhận thuốc",
                    value=format_number(
                        sum(
                            1
                            for j in journals
                            if j.type in (JournalType.PEST_CONTROL, JournalType.PESTICIDE_RECORD)
                        )
                    ),
                ),
            ]
            by_type = [
                (label, sum(1 for j in journals if j.type is kind))
                for kind, label in JOURNAL_TYPE_LABELS.items()
            ]
            chart = ReportChart(
                kind="bar",
                x_key="type",
                series=[ReportSeries(key="count", name="Số nhật ký")],
                data=[{"type": label, "count": n} for label, n in by_type if n],
            )
            columns = [
                ReportColumn(key="code", label="Mã"),
                ReportColumn(key="date", label="Ngày thực hiện"),
                ReportColumn(key="type", label="Loại hoạt động"),
                ReportColumn(key="title", label="Tiêu đề"),
                ReportColumn(key="by", label="Người thực hiện"),
                ReportColumn(key="outcome", label="Kết quả"),
            ]
            rows = [
                {
                    "code": j.code,
                    "date": format_datetime(j.performed_at),
                    "type": JOURNAL_TYPE_LABELS[j.type],
                    "title": j.title,
                    "by": j.performed_by,
                    "outcome": JOURNAL_OUTCOME_LABELS[j.outcome],
                }
                for j in journals
            ]
            insights = [
                f"Ghi nhận {len(journals)} hoạt động canh tác trong kỳ, trong đó "
                f"{sum(1 for j in journals if j.alert_id)} nhật ký liên kết với cảnh báo.",
                f"{sum(1 for j in journals if j.outcome is JournalOutcome.FOLLOW_UP)} hoạt động "
                "cần theo dõi tiếp.",
            ]
        return ReportDataResponse(
            report=meta.response,
            title=meta.title,
            subtitle=f"{REPORT_TYPE_LABELS[params.type]} · Kỳ báo cáo {period}",
            params=params_response(params),
            scope_label=" · ".join(part for part in scope_parts if part),
            kpis=kpis,
            chart=chart,
            table=ReportTable(columns=columns, rows=rows),
            insights=insights,
            disclaimer=disclaimer,
            generated_at=self._clock(),
        )

    async def _trend_chart(
        self, params: ReportParams, stations: list[Station]
    ) -> ReportChart | None:
        if not stations:
            return None
        days = (params.date_to - params.date_from).days + 1
        trend = await self.monitoring.trend(
            MonitoringFilter(
                farm_id=params.farm_id,
                plot_id=params.plot_id,
                date_from=params.date_from,
                date_to=params.date_to,
            ),
            granularity="week" if days > 62 else "day",
            metric="trap",
            station_ids=[s.id for s in stations],
        )
        return ReportChart(
            kind="line",
            x_key="label",
            series=[ReportSeries(key=s.id, name=s.code) for s in trend.series],
            data=[{k: v for k, v in point.items() if k != "key"} for point in trend.points],
            reference_lines=[
                ReportReferenceLine(value=t.min_count, label=t.label, level=t.level)
                for t in trend.thresholds
            ],
        )
