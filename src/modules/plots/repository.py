"""SQLAlchemy queries for plots. Never commits (AGENTS §7)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Farm, Journal, Plot, Report, Station


class PlotRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_plots(self, farm_id: int | None) -> Sequence[Plot]:
        query = select(Plot).order_by(Plot.code, Plot.id)
        if farm_id is not None:
            query = query.where(Plot.farm_id == farm_id)
        return (await self.session.scalars(query)).all()

    async def get_plot(self, plot_id: int, *, for_update: bool = False) -> Plot | None:
        return await self.session.get(Plot, plot_id, with_for_update=for_update)

    async def farm_exists(self, farm_id: int) -> bool:
        return await self.session.get(Farm, farm_id) is not None

    async def count_in_farm(self, farm_id: int) -> int:
        count = await self.session.scalar(
            select(func.count()).select_from(Plot).where(Plot.farm_id == farm_id)
        )
        return int(count or 0)

    async def code_taken(self, farm_id: int, code: str, *, exclude_id: int | None) -> bool:
        condition = (Plot.farm_id == farm_id) & (Plot.code == code)
        if exclude_id is not None:
            condition = condition & (Plot.id != exclude_id)
        return bool(await self.session.scalar(select(exists().where(condition))))

    async def in_use(self, plot_id: int) -> bool:
        """Stations, journals or reports reference the plot."""
        for check in (
            exists().where(Station.plot_id == plot_id),
            exists().where(Journal.plot_id == plot_id),
            exists().where(Report.plot_id == plot_id),
        ):
            if await self.session.scalar(select(check)):
                return True
        return False

    async def add(self, plot: Plot) -> None:
        self.session.add(plot)
        await self.session.flush()

    async def delete(self, plot: Plot) -> None:
        await self.session.delete(plot)
        await self.session.flush()
