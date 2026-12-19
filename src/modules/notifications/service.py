"""Notification use cases (NTF-01..04) and publishing from business events.

Notifications are generated only from real business events (alert raised,
escalated, assigned, resolved) by the alert workflow, inside its transaction, so
a retried request that changes nothing publishes nothing. Every demo account sees
every notification; read state is per account (``notification_reads``, D05). The
actor always comes from the authenticated session, never from the client.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import ErrorCode, NotFoundException
from src.core.ids import to_api_id
from src.core.security import CurrentUser
from src.db.models import Notification
from src.db.models.enums import NotificationKind, RiskLevel
from src.modules.notifications.repository import NotificationRepository
from src.modules.notifications.schemas import NotificationResponse, UnreadCountResponse

LIST_LIMIT = 50


class NotificationService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = NotificationRepository(session)

    # ------------------------------------------------------------------ in-transaction API
    def publish(
        self,
        kind: NotificationKind,
        title: str,
        message: str,
        *,
        level: RiskLevel | None = None,
        link: str | None = None,
    ) -> Notification:
        """Add a notification to the caller's transaction (committed with it)."""
        notification = Notification(
            kind=kind, level=level, title=title[:300], message=message, link=link
        )
        self.repo.add(notification)
        return notification

    async def mark_link_read(self, user: CurrentUser, link: str) -> None:
        """Mark the notifications about one resource read for ``user`` (caller's
        transaction), e.g. when that account handles the alert."""
        await self.repo.mark_read(await self.repo.ids_with_link(link), user.id)

    # ------------------------------------------------------------------ NTF-01
    async def list_for(self, user: CurrentUser) -> list[NotificationResponse]:
        async with self.session.begin():
            rows = await self.repo.latest(user.id, LIST_LIMIT)
        return [
            NotificationResponse(
                id=to_api_id(n.id),
                kind=n.kind,
                level=n.level,
                title=n.title,
                message=n.message,
                link=n.link,
                read=read,
                created_at=n.created_at,
            )
            for n, read in rows
        ]

    async def unread_count(self, user: CurrentUser) -> UnreadCountResponse:
        async with self.session.begin():
            return UnreadCountResponse(unread=await self.repo.unread_count(user.id))

    # ------------------------------------------------------------------ NTF-02/03
    async def mark_read(self, user: CurrentUser, notification_id: int) -> None:
        async with self.session.begin():
            if not await self.repo.exists(notification_id):
                raise NotFoundException(ErrorCode.NOTIFICATION_NOT_FOUND)
            await self.repo.mark_read([notification_id], user.id)

    async def mark_all_read(self, user: CurrentUser) -> None:
        async with self.session.begin():
            await self.repo.mark_all_read(user.id)
