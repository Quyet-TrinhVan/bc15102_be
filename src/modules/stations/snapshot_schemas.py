"""Station snapshot schema (frontend ``StationSnapshot``, computed, not stored).

- ``latestRecord``: the station's latest observation (VERIFIED/ADJUSTED, any trap
  session; REJECTED and PENDING never), ``null`` without one (BE-08).
- ``latestImage``: the photo of that observation with a fresh short-lived signed
  URL, ``null`` without one.
- ``latestCount``/``riskLevel``: latest observation of the *current* (ACTIVE)
  trap session; ``hasCurrentData`` (extra) says whether such an observation
  exists (``latestCount = 0`` without data is "no data", not zero pests).
"""

from __future__ import annotations

from src.core.schemas import ApiSchema
from src.db.models.enums import RiskLevel
from src.modules.detections.schemas import CaptureImageResponse
from src.modules.farms.schemas import FarmDetailResponse
from src.modules.monitoring.schemas import MonitoringRecordResponse
from src.modules.plots.schemas import PlotDetailResponse
from src.modules.stations.schemas import StationDetailResponse, TrapSessionResponse


class StationSnapshotResponse(ApiSchema):
    station: StationDetailResponse
    farm: FarmDetailResponse | None = None
    plot: PlotDetailResponse | None = None
    current_session: TrapSessionResponse | None = None
    latest_record: MonitoringRecordResponse | None = None
    latest_image: CaptureImageResponse | None = None
    latest_count: int
    has_current_data: bool
    risk_level: RiskLevel
    synced_recently: bool
