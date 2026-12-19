"""Journal schemas (frontend ``FarmJournal``, ``JournalInput``).

Differences (ADAPT, docs/api/FRONTEND_BACKEND_MAPPING.md):

- ``JournalInput.attachments`` must be empty (or omitted): images are uploaded
  with ``POST /journals/{id}/attachments`` (multipart), never as ``data:`` URLs.
- ``attachments[].url``/``dataUrl`` are short-lived signed image URLs.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import AwareDatetime, Field, StringConstraints, field_validator

from src.core.ids import EntityId
from src.core.schemas import ApiSchema
from src.db.models.enums import JournalOutcome, JournalType
from src.modules.attachments.schemas import AttachmentResponse

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Person = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
LongText = Annotated[str, StringConstraints(max_length=10_000)]


class JournalRequest(ApiSchema):
    """Frontend ``JournalInput`` (create and full update)."""

    title: Title
    type: JournalType
    farm_id: EntityId
    plot_id: EntityId | None = None
    station_id: EntityId | None = None
    performed_at: AwareDatetime
    performed_by: Person
    content: LongText = ""
    alert_id: EntityId | None = None
    outcome: JournalOutcome
    result_note: LongText = ""
    attachments: list[Any] = Field(
        default_factory=list,
        description="Phải rỗng: ảnh gửi qua POST /journals/{id}/attachments (multipart).",
    )

    @field_validator("attachments")
    @classmethod
    def _no_inline_files(cls, value: list[Any]) -> list[Any]:
        if value:
            raise ValueError(
                "upload images with POST /journals/{id}/attachments (multipart/form-data)"
            )
        return value


class JournalResponse(ApiSchema):
    id: str
    code: str
    title: str
    type: JournalType
    farm_id: str
    plot_id: str | None = None
    station_id: str | None = None
    performed_at: datetime
    performed_by: str
    created_by: str
    content: str
    attachments: list[AttachmentResponse]
    alert_id: str | None = None
    outcome: JournalOutcome
    result_note: str
    trap_session_id: str | None = None
    created_at: datetime
    updated_at: datetime
