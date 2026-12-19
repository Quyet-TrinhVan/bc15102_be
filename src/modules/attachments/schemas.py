"""Attachment schema (frontend ``AlertAttachment``).

**ADAPT**: ``url`` is a short-lived signed image URL (``GET /images/{token}``),
never a ``data:`` URL and never stored; ``dataUrl`` carries the same value so the
frontend ``<img src={dataUrl}>`` keeps working without change.
"""

from __future__ import annotations

from datetime import datetime

from src.core.schemas import ApiSchema


class AttachmentResponse(ApiSchema):
    id: str
    name: str
    url: str
    data_url: str
    content_type: str
    size_bytes: int
    uploaded_by: str
    uploaded_at: datetime
