"""Monitoring responses (frontend ``MonitoringRecord``, ``MonitoringRow``,
``DashboardMetrics``, ``TrendData``, ``MonitoringStats``, ``PlotComparisonItem``,
``Activity``). Formulas: docs/api/DETECTION_WORKFLOW.md §8."""

from __future__ import annotations

from datetime import datetime

from src.core.schemas import ApiSchema
from src.db.models.enums import ActivityKind, CaptureTimeSource, RiskLevel, VerificationStatus
from src.modules.stations.schemas import StationDetailResponse, TrapSessionResponse


class MonitoringRecordResponse(ApiSchema):
    """One observation = one VERIFIED or ADJUSTED detection (``id`` = detection id).

    ``trapCount``: pests on the trap at capture time (verified count).
    ``newCount``: estimated new pests since the previous observation of the same
    trap session (first observation: its whole count = baseline; ``null`` when the
    count went down). An estimate, not object tracking.
    ``riskLevel``: from the thresholds configured *now* (alert_thresholds).
    ``syncedAt``: always ``null`` for manual uploads (no device synchronisation).
    ``capturedAtSource``: ``DEMO_OBSERVATION`` marks a historical DEMO observation
    whose ``capturedAt`` is the moment chosen by the user (BE-10A.1)."""

    id: str
    station_id: str
    farm_id: str
    plot_id: str
    trap_session_id: str
    image_id: str
    detection_id: str
    captured_at: datetime
    captured_at_source: CaptureTimeSource
    synced_at: datetime | None = None
    uploaded_at: datetime
    trap_count: int
    new_count: int | None
    risk_level: RiskLevel
    verification: VerificationStatus
    verified_at: datetime | None
    created_at: datetime


class MonitoringRowResponse(MonitoringRecordResponse):
    """Frontend ``MonitoringRow``. ``imageRef`` is a short-lived signed URL."""

    station_code: str
    station_name: str
    plot_name: str
    session_code: str
    image_ref: str
    avg_confidence: float


class DashboardMetricsResponse(ApiSchema):
    region_count: int
    farm_count: int
    plot_count: int
    station_count: int
    synced_recently_count: int
    latest_total_count: int
    stations_with_data: int
    stations_with_alert: int
    open_alerts: int
    new_alerts: int
    generated_at: datetime


class TrendSeriesResponse(ApiSchema):
    id: str
    code: str
    name: str


class TrendThresholdResponse(ApiSchema):
    level: RiskLevel
    min_count: int
    label: str


class TrendDataResponse(ApiSchema):
    """Frontend ``TrendData``: ``points[i][stationId]`` is a number or ``null``
    (``null`` = no observation in that period, never zero-filled)."""

    points: list[dict[str, str | int | None]]
    series: list[TrendSeriesResponse]
    thresholds: list[TrendThresholdResponse]
    thresholds_demo_default: bool
    note: str


class TrapSessionSummaryItem(ApiSchema):
    session: TrapSessionResponse
    station: StationDetailResponse | None = None
    record_count: int
    final_count: int
    peak_level: RiskLevel
    days: int


class MonitoringStatsResponse(ApiSchema):
    """Frontend ``MonitoringStats``. ``pendingRecords`` counts unverified AI drafts
    in the scope separately; they are never part of the other figures."""

    total_records: int
    verified_records: int
    pending_records: int
    current_trap_total: int
    new_in_range: int
    session_total: int
    sessions: list[TrapSessionSummaryItem]


class PlotComparisonResponse(ApiSchema):
    """Frontend ``PlotComparisonItem`` plus ``observationCount`` and
    ``hasCurrentData`` so "no data" is not mistaken for "0 pests"."""

    plot_id: str
    plot_code: str
    plot_name: str
    station_count: int
    current_count: int
    new_in_range: int
    peak_count: int
    risk_level: RiskLevel
    observation_count: int
    has_current_data: bool


class ActivityResponse(ApiSchema):
    id: str
    kind: ActivityKind
    title: str
    description: str
    station_id: str | None = None
    farm_id: str | None = None
    link: str | None = None
    actor_name: str
    created_at: datetime
