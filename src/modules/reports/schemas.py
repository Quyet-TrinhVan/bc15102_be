"""Report schemas (frontend ``ReportParams``, ``Report``, ``ReportData``).

Extras (documented in docs/api/FRONTEND_BACKEND_MAPPING.md): ``Report.file``
describes the CSV stored in MinIO when the report was generated (download with
``GET /reports/{id}/download``); ``ReportData.disclaimer`` repeats the counting
rules and the DEMO_DEFAULT threshold notice that the file also contains.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from src.core.ids import EntityId
from src.core.schemas import ApiSchema
from src.db.models.enums import ReportType, RiskLevel


class ReportParams(ApiSchema):
    type: ReportType
    farm_id: EntityId | None = None
    plot_id: EntityId | None = None
    station_id: EntityId | None = None
    date_from: date = Field(alias="from")
    date_to: date = Field(alias="to")


class ReportParamsResponse(ApiSchema):
    type: ReportType
    farm_id: str | None = None
    plot_id: str | None = None
    station_id: str | None = None
    date_from: date = Field(serialization_alias="from")
    date_to: date = Field(serialization_alias="to")


class ReportFileResponse(ApiSchema):
    file_name: str
    content_type: str
    download_path: str


class ReportResponse(ApiSchema):
    id: str
    code: str
    title: str
    params: ReportParamsResponse
    created_by: str
    created_at: datetime
    file: ReportFileResponse | None = None


class ReportKpi(ApiSchema):
    label: str
    value: str
    hint: str | None = None


class ReportSeries(ApiSchema):
    key: str
    name: str


class ReportReferenceLine(ApiSchema):
    value: int
    label: str
    level: RiskLevel


class ReportChart(ApiSchema):
    kind: Literal["line", "bar"]
    x_key: str
    series: list[ReportSeries]
    data: list[dict[str, str | int | None]]
    reference_lines: list[ReportReferenceLine] | None = None


class ReportColumn(ApiSchema):
    key: str
    label: str
    align: Literal["left", "right", "center"] | None = None


class ReportTable(ApiSchema):
    columns: list[ReportColumn]
    rows: list[dict[str, str | int]]


class ReportDataResponse(ApiSchema):
    report: ReportResponse
    title: str
    subtitle: str
    params: ReportParamsResponse
    scope_label: str
    kpis: list[ReportKpi]
    chart: ReportChart | None = None
    table: ReportTable
    insights: list[str]
    disclaimer: list[str]
    generated_at: datetime
