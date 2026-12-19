"""Journal → API response mapping (attachments batch-loaded). Caller's transaction."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.ids import to_api_id
from src.db.models import Journal
from src.modules.attachments.service import attachment_response
from src.modules.images.service import ImageUrlService
from src.modules.journals.repository import JournalRepository
from src.modules.journals.schemas import JournalResponse


def _opt(value: int | None) -> str | None:
    return None if value is None else to_api_id(value)


class JournalViews:
    def __init__(self, session: AsyncSession, images: ImageUrlService) -> None:
        self.repo = JournalRepository(session)
        self.images = images

    async def responses(self, journals: Sequence[Journal]) -> list[JournalResponse]:
        attachments = await self.repo.attachments([j.id for j in journals])
        return [
            JournalResponse(
                id=to_api_id(j.id),
                code=j.code,
                title=j.title,
                type=j.type,
                farm_id=to_api_id(j.farm_id),
                plot_id=_opt(j.plot_id),
                station_id=_opt(j.station_id),
                performed_at=j.performed_at,
                performed_by=j.performed_by,
                created_by=j.created_by,
                content=j.content,
                attachments=[
                    attachment_response(a, self.images) for a in attachments.get(j.id, [])
                ],
                alert_id=_opt(j.alert_id),
                outcome=j.outcome,
                result_note=j.result_note,
                trap_session_id=_opt(j.trap_session_id),
                created_at=j.created_at,
                updated_at=j.updated_at,
            )
            for j in journals
        ]

    async def response(self, journal: Journal) -> JournalResponse:
        (result,) = await self.responses([journal])
        return result
