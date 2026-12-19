"""Alert detail bundle (frontend ``AlertDetailBundle``): the alert with its
evidence (record, detection, image with fresh signed URLs), place, linked journals
and the station's observations around the alert (14 days before → 3 days after)."""

from __future__ import annotations

from src.core.schemas import ApiSchema
from src.modules.alerts.schemas import AlertResponse
from src.modules.detections.schemas import CaptureImageResponse, DetectionResponse
from src.modules.farms.schemas import FarmDetailResponse
from src.modules.journals.schemas import JournalResponse
from src.modules.monitoring.schemas import MonitoringRecordResponse
from src.modules.plots.schemas import PlotDetailResponse
from src.modules.stations.schemas import StationDetailResponse


class AlertDetailResponse(ApiSchema):
    alert: AlertResponse
    station: StationDetailResponse | None = None
    farm: FarmDetailResponse | None = None
    plot: PlotDetailResponse | None = None
    record: MonitoringRecordResponse | None = None
    detection: DetectionResponse | None = None
    image: CaptureImageResponse | None = None
    journals: list[JournalResponse]
    recent_records: list[MonitoringRecordResponse]
