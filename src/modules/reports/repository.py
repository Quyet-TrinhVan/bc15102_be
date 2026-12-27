"""Report queries (no commits): saved reports and the records a report reads."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    Alert,
    AlertThreshold,
    Farm,
    Journal,
    MaintenanceRecord,
    Plot,
    Report,
    Station,
)
from src.modules.common import THRESHOLD_LEVELS


class ReportRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------ saved reports
    def add(self, report: Report) -> None:
        self.session.add(report)

    async def flush(self) -> None:
        await self.session.flush()

    async def get(self, report_id: int, *, for_update: bool = False) -> Report | None:
        query = select(Report).where(Report.id == report_id)
        if for_update:
            query = query.with_for_update()
        return await self.session.scalar(query)

    async def all(self) -> list[Report]:
        query = select(Report).order_by(Report.created_at.desc(), Report.id.desc())
        return list((await self.session.scalars(query)).all())

    async def delete(self, report: Report) -> None:
        await self.session.delete(report)
        await self.session.flush()

    # ------------------------------------------------------------------ scope
    async def farm(self, farm_id: int) -> Farm | None:
        return await self.session.get(Farm, farm_id)

    async def plot(self, plot_id: int) -> Plot | None:
        return await self.session.get(Plot, plot_id)

    async def station(self, station_id: int) -> Station | None:
        return await self.session.get(Station, station_id)

    async def farms(self, farm_id: int | None) -> list[Farm]:
        query = select(Farm).order_by(Farm.code)
        if farm_id is not None:
            query = query.where(Farm.id == farm_id)
        return list((await self.session.scalars(query)).all())

    async def plots(self, farm_id: int | None, plot_id: int | None) -> list[Plot]:
        query = select(Plot).order_by(Plot.code, Plot.id)
        if farm_id is not None:
            query = query.where(Plot.farm_id == farm_id)
        if plot_id is not None:
            query = query.where(Plot.id == plot_id)
        return list((await self.session.scalars(query)).all())

    async def stations(
        self, farm_id: int | None, plot_id: int | None, station_id: int | None
    ) -> list[Station]:
        query = select(Station).order_by(Station.code, Station.id)
        if farm_id is not None:
            query = query.where(Station.farm_id == farm_id)
        if plot_id is not None:
            query = query.where(Station.plot_id == plot_id)
        if station_id is not None:
            query = query.where(Station.id == station_id)
        return list((await self.session.scalars(query)).all())

    # ------------------------------------------------------------------ business records
    async def alerts(self, station_ids: list[int], start: datetime, end: datetime) -> list[Alert]:
        if not station_ids:
            return []
        query = (
            select(Alert)
            .where(
                Alert.station_id.in_(station_ids),
                Alert.created_at >= start,
                Alert.created_at < end,
            )
            .order_by(Alert.created_at.desc(), Alert.id.desc())
        )
        return list((await self.session.scalars(query)).all())

    async def journals(
        self,
        farm_id: int | None,
        plot_id: int | None,
        station_id: int | None,
        start: datetime,
        end: datetime,
    ) -> list[Journal]:
        query = (
            select(Journal)
            .where(Journal.performed_at >= start, Journal.performed_at < end)
            .order_by(Journal.performed_at.desc(), Journal.id.desc())
        )
        if farm_id is not None:
            query = query.where(Journal.farm_id == farm_id)
        if plot_id is not None:
            query = query.where((Journal.plot_id.is_(None)) | (Journal.plot_id == plot_id))
        if station_id is not None:
            query = query.where(Journal.station_id == station_id)
        return list((await self.session.scalars(query)).all())

    async def maintenance(
        self, station_ids: list[int], start: datetime, end: datetime
    ) -> list[MaintenanceRecord]:
        if not station_ids:
            return []
        query = select(MaintenanceRecord).where(
            MaintenanceRecord.station_id.in_(station_ids),
            MaintenanceRecord.performed_at >= start,
            MaintenanceRecord.performed_at < end,
        )
        return list((await self.session.scalars(query)).all())

    async def thresholds(self) -> list[AlertThreshold]:
        query = (
            select(AlertThreshold)
            .where(AlertThreshold.level.in_(THRESHOLD_LEVELS))
            .order_by(AlertThreshold.min_count)
        )
        return list((await self.session.scalars(query)).all())
