"""Alert schemas (frontend ``Alert``, ``AlertHistoryEntry``, ``AlertRow``,
``AlertCounts``, ``AlertStatusPayload``).

Differences (ADAPT, docs/api/FRONTEND_BACKEND_MAPPING.md):

- ``attachments[]``: ``url``/``dataUrl`` are short-lived signed image URLs.
- ``thresholdMinCount`` (extra): threshold snapshot taken when the alert was
  raised (or last escalated); later threshold changes never rewrite it.
- ``acknowledgedAt`` (extra).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from src.core.schemas import ApiSchema
from src.db.models.enums import AlertAction, AlertStatus, RiskLevel
from src.modules.attachments.schemas import AttachmentResponse

NoteText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class AlertHistoryEntryResponse(ApiSchema):
    id: str
    at: datetime
    by_user_id: str | None = None
    action: AlertAction
    from_status: AlertStatus | None = None
    to_status: AlertStatus | None = None
    message: str


class AlertResponse(ApiSchema):
    id: str
    code: str
    level: RiskLevel
    title: str
    message: str
    station_id: str
    farm_id: str
    plot_id: str
    trap_session_id: str
    record_id: str
    detection_id: str
    pest_count: int
    threshold_label: str
    threshold_min_count: int
    status: AlertStatus
    assignee_id: str | None = None
    acknowledged_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None
    resolution_note: str | None = None
    attachments: list[AttachmentResponse]
    history: list[AlertHistoryEntryResponse]
    journal_ids: list[str]


class AlertRowResponse(AlertResponse):
    """Frontend ``AlertRow``."""

    station_code: str
    station_name: str
    farm_name: str
    plot_name: str
    assignee_name: str | None = None


class AlertCountsResponse(ApiSchema):
    total: int
    open: int
    by_status: dict[AlertStatus, int]
    by_level: dict[RiskLevel, int]


class AlertAssignRequest(ApiSchema):
    user_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class AlertStatusRequest(ApiSchema):
    status: AlertStatus
    note: NoteText | None = None


class AlertNoteRequest(ApiSchema):
    note: Annotated[NoteText, Field(min_length=1)]


AlertStatusFilter = AlertStatus | Literal["ALL", "OPEN"]
