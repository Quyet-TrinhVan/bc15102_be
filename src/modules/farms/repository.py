"""SQLAlchemy queries for regions and farms. Never commits (AGENTS §7)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Alert, Farm, Journal, Plot, Region, Report, Station
from src.db.models.enums import AlertStatus, FarmStatus


class FarmRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------ regions
    async def list_regions(self) -> Sequence[Region]:
        return (await self.session.scalars(select(Region).order_by(Region.code, Region.id))).all()

    async def region_exists(self, region_id: int) -> bool:
        return await self.session.get(Region, region_id) is not None

    async def region_ids(self, limit: int) -> list[int]:
        return [int(i) for i in await self.session.scalars(select(Region.id).limit(limit))]

    # ------------------------------------------------------------------ farms
    async def list_farms(self, status: FarmStatus | None) -> Sequence[Farm]:
        query = select(Farm).order_by(Farm.code, Farm.id)
        if status is not None:
            query = query.where(Farm.status == status)
        return (await self.session.scalars(query)).all()

    async def get_farm(self, farm_id: int, *, for_update: bool = False) -> Farm | None:
        return await self.session.get(Farm, farm_id, with_for_update=for_update)

    async def count_farms(self) -> int:
        return int(await self.session.scalar(select(func.count()).select_from(Farm)) or 0)

    async def code_taken(self, code: str, *, exclude_id: int | None) -> bool:
        condition = Farm.code == code
        if exclude_id is not None:
            condition = condition & (Farm.id != exclude_id)
        return bool(await self.session.scalar(select(exists().where(condition))))

    async def in_use(self, farm_id: int) -> bool:
        """Stations, journals or reports reference the farm or one of its plots."""
        for check in (
            exists().where(Station.farm_id == farm_id),
            exists().where(Journal.farm_id == farm_id),
            exists().where(Report.farm_id == farm_id),
            exists().where(Report.plot_id.in_(select(Plot.id).where(Plot.farm_id == farm_id))),
        ):
            if await self.session.scalar(select(check)):
                return True
        return False

    async def plot_counts(self, farm_ids: Sequence[int]) -> dict[int, int]:
        rows = await self.session.execute(
            select(Plot.farm_id, func.count())
            .where(Plot.farm_id.in_(farm_ids))
            .group_by(Plot.farm_id)
        )
        return {int(farm_id): int(count) for farm_id, count in rows.all()}

    async def open_alert_counts(self, farm_ids: Sequence[int]) -> dict[int, int]:
        rows = await self.session.execute(
            select(Station.farm_id, func.count())
            .join(Alert, Alert.station_id == Station.id)
            .where(Station.farm_id.in_(farm_ids), Alert.status != AlertStatus.RESOLVED)
            .group_by(Station.farm_id)
        )
        return {int(farm_id): int(count) for farm_id, count in rows.all()}

    async def add(self, *rows: object) -> None:
        self.session.add_all(rows)
        await self.session.flush()

    async def delete_farm_with_plots(self, farm: Farm) -> None:
        await self.session.execute(delete(Plot).where(Plot.farm_id == farm.id))
        await self.session.delete(farm)
        await self.session.flush()
