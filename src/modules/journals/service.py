"""Journal use cases (JRN-01..07, BE-08).

- References are checked against the journal's farm: plot and station must
  belong to it (composite foreign keys also enforce it), a linked alert must be
  about a station of the same farm. Cross-farm references are a 422.
- ``TRAP_REPLACEMENT`` reuses the trap session lifecycle of the stations module
  (station row lock, close the ACTIVE session at ``performedAt``, open a new one)
  in the same transaction: never two ACTIVE sessions. Its type, farm, station and
  time cannot be edited afterwards; deleting it is allowed only while the new
  session has no photo (the previous session becomes ACTIVE again).
- Attachments: real JPEG/PNG images in private MinIO (``attachments/``), metadata
  in ``attachments``; the object is removed again when the database write fails,
  and after a committed delete (best effort, orphans logged).
- Every change writes an activity; linking an alert writes ``JOURNAL_LINKED``.
"""

from __future__ import annotations

import uuid
from datetime import UTC

from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import ConflictException, ErrorCode, NotFoundException
from src.core.ids import to_api_id
from src.core.security import CurrentUser
from src.db.models import Activity, Journal
from src.db.models.enums import ActivityKind, JournalType
from src.modules.alerts.engine import AlertEngine
from src.modules.attachments.schemas import AttachmentResponse
from src.modules.attachments.service import MAX_ATTACHMENTS, AttachmentStore, attachment_row
from src.modules.common import field_invalid, new_activity
from src.modules.images.service import ImageUrlService
from src.modules.journals.repository import JournalQuery, JournalRepository
from src.modules.journals.schemas import JournalRequest, JournalResponse
from src.modules.journals.views import JournalViews
from src.modules.stations.service import StationService
from src.utils.clock import Clock, utc_now
from src.utils.text import matches_search

JOURNAL_LABELS: dict[JournalType, str] = {
    JournalType.FIELD_INSPECTION: "Kiểm tra vườn",
    JournalType.PEST_INSPECTION: "Kiểm tra dịch hại",
    JournalType.TRAP_REPLACEMENT: "Thay tấm bẫy",
    JournalType.DEVICE_INSTALLATION: "Lắp đặt thiết bị",
    JournalType.DEVICE_MAINTENANCE: "Bảo trì thiết bị",
    JournalType.PEST_CONTROL: "Biện pháp phòng trừ",
    JournalType.PESTICIDE_RECORD: "Ghi nhận sử dụng thuốc",
    JournalType.OTHER: "Khác",
}


def _not_found() -> NotFoundException:
    return NotFoundException(ErrorCode.JOURNAL_NOT_FOUND)


class JournalService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        images: ImageUrlService,
        attachments: AttachmentStore | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self.session = session
        self.repo = JournalRepository(session)
        self.views = JournalViews(session, images)
        self.store = attachments
        self.stations = StationService(session, clock=clock)
        self.alerts = AlertEngine(session, clock=clock)
        self._clock = clock

    # ================================================================== reads
    async def list_journals(self, query: JournalQuery, search: str | None) -> list[JournalResponse]:
        async with self.session.begin():
            journals = await self.repo.find(query)
            journals = [
                j
                for j in journals
                if matches_search(search, j.code, j.title, j.content, j.performed_by, j.result_note)
            ]
            return await self.views.responses(journals)

    async def get(self, journal_id: int) -> JournalResponse:
        async with self.session.begin():
            journal = await self.repo.get(journal_id)
            if journal is None:
                raise _not_found()
            return await self.views.response(journal)

    # ================================================================== writes
    async def create(self, user: CurrentUser, payload: JournalRequest) -> JournalResponse:
        async with self.session.begin():
            await self._check_references(payload)
            journal = Journal(
                code=f"TMP-{uuid.uuid4().hex[:24].upper()}",
                title=payload.title,
                type=payload.type,
                farm_id=payload.farm_id,
                plot_id=payload.plot_id,
                station_id=payload.station_id,
                performed_at=payload.performed_at.astimezone(UTC),
                performed_by=payload.performed_by,
                created_by=user.id,
                content=payload.content,
                alert_id=payload.alert_id,
                outcome=payload.outcome,
                result_note=payload.result_note,
            )
            if payload.type is JournalType.TRAP_REPLACEMENT:
                assert payload.station_id is not None  # checked in _check_references
                trap = await self.stations.open_trap_session_in_transaction(
                    user,
                    payload.station_id,
                    journal.performed_at,
                    "",
                    f"Tạo từ nhật ký: {payload.title}",
                    field="performedAt",
                )
                journal.trap_session_id = trap.id
            self.repo.add(journal)
            await self.repo.flush()
            journal.code = f"NK-{journal.id:04d}"
            if trap_id := journal.trap_session_id:
                trap_note = f" Phiên bẫy mới #{to_api_id(trap_id)}."
            else:
                trap_note = ""
            self.repo.add(self._activity(user, journal, f"Ghi nhật ký {journal.code}", trap_note))
            if journal.alert_id is not None:
                await self.alerts.link_journal(user, journal.alert_id, journal)
            await self.repo.flush()
            await self.session.refresh(journal)
            return await self.views.response(journal)

    async def update(
        self, user: CurrentUser, journal_id: int, payload: JournalRequest
    ) -> JournalResponse:
        async with self.session.begin():
            journal = await self.repo.get(journal_id, for_update=True)
            if journal is None:
                raise _not_found()
            if (journal.type is JournalType.TRAP_REPLACEMENT) != (
                payload.type is JournalType.TRAP_REPLACEMENT
            ) or (
                journal.type is JournalType.TRAP_REPLACEMENT
                and (
                    payload.farm_id != journal.farm_id
                    or payload.station_id != journal.station_id
                    or payload.performed_at != journal.performed_at
                )
            ):
                raise field_invalid(ErrorCode.JOURNAL_TYPE_LOCKED, "type")
            await self._check_references(payload, trap_session_exists=True)
            previous_alert = journal.alert_id
            journal.title = payload.title
            journal.type = payload.type
            journal.farm_id = payload.farm_id
            journal.plot_id = payload.plot_id
            journal.station_id = payload.station_id
            journal.performed_at = payload.performed_at.astimezone(UTC)
            journal.performed_by = payload.performed_by
            journal.content = payload.content
            journal.alert_id = payload.alert_id
            journal.outcome = payload.outcome
            journal.result_note = payload.result_note
            journal.updated_at = self._clock()
            self.repo.add(self._activity(user, journal, f"Cập nhật nhật ký {journal.code}"))
            if journal.alert_id is not None and journal.alert_id != previous_alert:
                await self.alerts.link_journal(user, journal.alert_id, journal)
            await self.repo.flush()
            await self.session.refresh(journal)
            return await self.views.response(journal)

    async def delete(self, user: CurrentUser, journal_id: int) -> None:
        async with self.session.begin():
            journal = await self.repo.get(journal_id, for_update=True)
            if journal is None:
                raise _not_found()
            objects = [
                (a.bucket, a.object_key)
                for a in (await self.repo.attachments([journal.id])).get(journal.id, [])
            ]
            trap_session_id = journal.trap_session_id
            self.repo.add(
                self._activity(user, journal, f"Xóa nhật ký {journal.code}", " " + journal.title)
            )
            await self.repo.delete(journal)  # attachment rows: ON DELETE CASCADE
            if trap_session_id is not None:
                await self.stations.revert_trap_session_in_transaction(trap_session_id)
        if objects and self.store is not None:
            await self.store.remove(objects, reason="journal deleted")

    # ================================================================== attachments
    async def add_attachment(
        self, user: CurrentUser, journal_id: int, data: bytes, file_name: str | None
    ) -> AttachmentResponse:
        store = self._require_store()
        async with self.session.begin():
            if await self.repo.get(journal_id) is None:
                raise _not_found()
        stored = await store.store(data, file_name)
        committed = False
        try:
            async with self.session.begin():
                journal = await self.repo.get(journal_id, for_update=True)
                if journal is None:
                    raise _not_found()
                if await self.repo.attachment_count(journal_id) >= MAX_ATTACHMENTS:
                    raise ConflictException(
                        ErrorCode.ATTACHMENT_LIMIT_REACHED,
                        f"Tối đa {MAX_ATTACHMENTS} ảnh đính kèm cho mỗi nhật ký.",
                    )
                row = attachment_row(stored, user.id, journal_id=journal_id)
                journal.updated_at = self._clock()
                self.repo.add(
                    row,
                    self._activity(
                        user, journal, f"Đính kèm ảnh vào nhật ký {journal.code}", " " + stored.name
                    ),
                )
                await self.repo.flush()
                result = store.response(row)
            committed = True
        finally:
            if not committed:
                await store.remove([(stored.bucket, stored.key)], reason="attachment not saved")
        return result

    async def delete_attachment(
        self, user: CurrentUser, journal_id: int, attachment_id: int
    ) -> None:
        store = self._require_store()
        async with self.session.begin():
            journal = await self.repo.get(journal_id, for_update=True)
            if journal is None:
                raise _not_found()
            attachment = await self.repo.get_attachment(journal_id, attachment_id)
            if attachment is None:
                raise NotFoundException(ErrorCode.ATTACHMENT_NOT_FOUND)
            objects = [(attachment.bucket, attachment.object_key)]
            name = attachment.original_filename
            await self.repo.delete_attachment(attachment)
            journal.updated_at = self._clock()
            self.repo.add(
                self._activity(user, journal, f"Xóa ảnh của nhật ký {journal.code}", " " + name)
            )
        await store.remove(objects, reason="attachment deleted")

    # ================================================================== helpers
    def _require_store(self) -> AttachmentStore:
        if self.store is None:
            raise RuntimeError("attachment store not configured")
        return self.store

    async def _check_references(
        self, payload: JournalRequest, *, trap_session_exists: bool = False
    ) -> None:
        if await self.repo.farm(payload.farm_id) is None:
            raise field_invalid(ErrorCode.FARM_NOT_FOUND, "farmId")
        if payload.plot_id is not None:
            plot = await self.repo.plot(payload.plot_id)
            if plot is None:
                raise field_invalid(ErrorCode.PLOT_NOT_FOUND, "plotId")
            if plot.farm_id != payload.farm_id:
                raise field_invalid(ErrorCode.PLOT_NOT_IN_FARM, "plotId")
        if payload.station_id is not None:
            station = await self.repo.station(payload.station_id)
            if station is None:
                raise field_invalid(ErrorCode.STATION_NOT_FOUND, "stationId")
            if station.farm_id != payload.farm_id:
                raise field_invalid(
                    ErrorCode.BUSINESS_RULE_VIOLATION,
                    "stationId",
                    "Trạm giám sát không thuộc vườn đã chọn.",
                )
            if payload.plot_id is not None and station.plot_id != payload.plot_id:
                raise field_invalid(
                    ErrorCode.BUSINESS_RULE_VIOLATION,
                    "stationId",
                    "Trạm giám sát không thuộc lô đã chọn.",
                )
        elif payload.type is JournalType.TRAP_REPLACEMENT and not trap_session_exists:
            raise field_invalid(
                ErrorCode.BUSINESS_RULE_VIOLATION,
                "stationId",
                "Nhật ký thay tấm bẫy cần chọn trạm giám sát.",
            )
        if payload.alert_id is not None:
            found = await self.repo.alert_farm(payload.alert_id)
            if found is None:
                raise field_invalid(ErrorCode.ALERT_NOT_FOUND, "alertId")
            if found[1] != payload.farm_id:
                raise field_invalid(
                    ErrorCode.BUSINESS_RULE_VIOLATION,
                    "alertId",
                    "Cảnh báo thuộc vườn khác với nhật ký.",
                )

    def _activity(
        self, user: CurrentUser, journal: Journal, title: str, extra: str = ""
    ) -> Activity:
        detail = journal.result_note or journal.content or journal.title
        description = f"{JOURNAL_LABELS[journal.type]} — {detail}"[:180] + extra
        return new_activity(
            user,
            ActivityKind.JOURNAL,
            title,
            description,
            farm_id=journal.farm_id,
            station_id=journal.station_id,
            link=f"/journals?id={journal.id}",
        )
