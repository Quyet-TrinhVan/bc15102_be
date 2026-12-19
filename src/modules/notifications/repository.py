"""Notification queries (no commits)."""

from __future__ import annotations

from sqlalchemy import Exists, exists, func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Notification, NotificationRead


def _read_by(actor_id: str) -> Exists:
    return exists().where(
        NotificationRead.notification_id == Notification.id,
        NotificationRead.actor_id == actor_id,
    )


class NotificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add(self, notification: Notification) -> None:
        self.session.add(notification)

    async def latest(self, actor_id: str, limit: int) -> list[tuple[Notification, bool]]:
        rows = await self.session.execute(
            select(Notification, _read_by(actor_id).label("read"))
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit)
        )
        return [(notification, bool(read)) for notification, read in rows.all()]

    async def unread_count(self, actor_id: str) -> int:
        query = select(func.count(Notification.id)).where(~_read_by(actor_id))
        return int(await self.session.scalar(query) or 0)

    async def exists(self, notification_id: int) -> bool:
        query = select(Notification.id).where(Notification.id == notification_id)
        return (await self.session.scalar(query)) is not None

    async def mark_read(self, notification_ids: list[int], actor_id: str) -> None:
        """Idempotent: an existing read row is kept (first read time wins)."""
        if not notification_ids:
            return
        await self.session.execute(
            insert(NotificationRead)
            .values([{"notification_id": nid, "actor_id": actor_id} for nid in notification_ids])
            .on_conflict_do_nothing()
        )

    async def mark_all_read(self, actor_id: str) -> None:
        source = select(Notification.id, literal(actor_id)).where(~_read_by(actor_id))
        await self.session.execute(
            insert(NotificationRead)
            .from_select(["notification_id", "actor_id"], source)
            .on_conflict_do_nothing()
        )

    async def ids_with_link(self, link: str) -> list[int]:
        rows = await self.session.scalars(select(Notification.id).where(Notification.link == link))
        return [int(value) for value in rows]
