"""Notification schemas (frontend ``Notification``). ``read`` is derived for the
calling demo account from ``notification_reads`` (OD-09, D05)."""

from __future__ import annotations

from datetime import datetime

from src.core.schemas import ApiSchema
from src.db.models.enums import NotificationKind, RiskLevel


class NotificationResponse(ApiSchema):
    id: str
    kind: NotificationKind
    level: RiskLevel | None = None
    title: str
    message: str
    link: str | None = None
    read: bool
    created_at: datetime


class UnreadCountResponse(ApiSchema):
    unread: int
