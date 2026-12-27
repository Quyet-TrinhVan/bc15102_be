"""Settings queries (no commits)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import AlertThreshold, AppSettings

SETTINGS_ROW_ID = 1


class SettingsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def thresholds(self, *, for_update: bool = False) -> list[AlertThreshold]:
        query = select(AlertThreshold).order_by(AlertThreshold.min_count, AlertThreshold.level)
        if for_update:
            query = query.with_for_update()
        return list((await self.session.scalars(query)).all())

    async def app_settings(self, *, for_update: bool = False) -> AppSettings | None:
        query = select(AppSettings).where(AppSettings.id == SETTINGS_ROW_ID)
        if for_update:
            query = query.with_for_update()
        return (await self.session.scalars(query)).one_or_none()

    def add(self, *rows: object) -> None:
        self.session.add_all(rows)

    async def delete(self, row: AlertThreshold) -> None:
        await self.session.delete(row)
        await self.session.flush()
