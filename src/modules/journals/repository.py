"""Journal queries (no commits)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Alert, Attachment, Farm, Journal, Plot, Station
from src.db.models.enums import JournalType


@dataclass(frozen=True, slots=True)
class JournalQuery:
    farm_id: int | None = None
    plot_id: int | None = None
    station_id: int | None = None
    type: JournalType | None = None
    alert_id: int | None = None
    start: datetime | None = None  # performed_at, inclusive
    end: datetime | None = None  # performed_at, exclusive


class JournalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add(self, *rows: object) -> None:
        self.session.add_all(rows)

    async def flush(self) -> None:
        await self.session.flush()

    async def get(self, journal_id: int, *, for_update: bool = False) -> Journal | None:
        query = select(Journal).where(Journal.id == journal_id)
        if for_update:
            query = query.with_for_update()
        return await self.session.scalar(query)

    async def find(self, query: JournalQuery) -> list[Journal]:
        stmt = select(Journal).order_by(Journal.performed_at.desc(), Journal.id.desc())
        if query.farm_id is not None:
            stmt = stmt.where(Journal.farm_id == query.farm_id)
        if query.plot_id is not None:
            stmt = stmt.where(Journal.plot_id == query.plot_id)
        if query.station_id is not None:
            stmt = stmt.where(Journal.station_id == query.station_id)
        if query.type is not None:
            stmt = stmt.where(Journal.type == query.type)
        if query.alert_id is not None:
            stmt = stmt.where(Journal.alert_id == query.alert_id)
        if query.start is not None:
            stmt = stmt.where(Journal.performed_at >= query.start)
        if query.end is not None:
            stmt = stmt.where(Journal.performed_at < query.end)
        return list((await self.session.scalars(stmt)).all())

    async def delete(self, journal: Journal) -> None:
        await self.session.delete(journal)
        await self.session.flush()

    async def attachments(self, journal_ids: Sequence[int]) -> dict[int, list[Attachment]]:
        result: dict[int, list[Attachment]] = defaultdict(list)
        if journal_ids:
            rows = await self.session.scalars(
                select(Attachment)
                .where(Attachment.journal_id.in_(journal_ids))
                .order_by(Attachment.created_at, Attachment.id)
            )
            for row in rows:
                if row.journal_id is not None:
                    result[row.journal_id].append(row)
        return result

    async def attachment_count(self, journal_id: int) -> int:
        query = select(func.count(Attachment.id)).where(Attachment.journal_id == journal_id)
        return int(await self.session.scalar(query) or 0)

    async def get_attachment(self, journal_id: int, attachment_id: int) -> Attachment | None:
        query = select(Attachment).where(
            Attachment.id == attachment_id, Attachment.journal_id == journal_id
        )
        return await self.session.scalar(query)

    async def delete_attachment(self, attachment: Attachment) -> None:
        await self.session.delete(attachment)
        await self.session.flush()

    # ------------------------------------------------------------------ references
    async def farm(self, farm_id: int) -> Farm | None:
        return await self.session.get(Farm, farm_id)

    async def plot(self, plot_id: int) -> Plot | None:
        return await self.session.get(Plot, plot_id)

    async def station(self, station_id: int) -> Station | None:
        return await self.session.get(Station, station_id)

    async def alert_farm(self, alert_id: int) -> tuple[Alert, int] | None:
        row = (
            await self.session.execute(
                select(Alert, Station.farm_id)
                .join(Station, Station.id == Alert.station_id)
                .where(Alert.id == alert_id)
            )
        ).first()
        return None if row is None else (row[0], int(row[1]))
