"""Report use cases (RPT-01..06, BE-08 D07).

- Preview computes a report without saving anything.
- Generate saves the report definition (``reports`` row: type, scope, period,
  author) and a CSV snapshot of the computed data in the private reports bucket
  (``reports/<id>/<code>.csv``; the key is derived from the row, so no file
  column is needed). Opening a saved report (RPT-04) recomputes it from current
  data; the downloaded file is the snapshot taken at generation time.
- PostgreSQL and MinIO are not one atomic transaction: the CSV is uploaded inside
  the database transaction (before commit); a failed upload rolls the row back; if
  the commit fails after the upload, the object is removed again (best effort,
  orphan logged). Deleting a report removes its row, then its object.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import ErrorCode, NotFoundException
from configs.settings import Settings
from src.core.ids import to_api_id
from src.core.security import CurrentUser
from src.db.models import Report
from src.db.models.enums import ActivityKind
from src.infrastructure.storage.exceptions import StorageError, StorageObjectNotFoundError
from src.infrastructure.storage.minio_storage import MinioStorage
from src.modules.common import new_activity
from src.modules.images.service import ImageUrlService
from src.modules.reports.builder import (
    REPORT_TYPE_LABELS,
    ReportBuilder,
    ReportMeta,
    params_response,
)
from src.modules.reports.export import CONTENT_TYPE, render_csv
from src.modules.reports.repository import ReportRepository
from src.modules.reports.schemas import (
    ReportDataResponse,
    ReportFileResponse,
    ReportParams,
    ReportResponse,
)
from src.utils.clock import Clock, utc_now

PREVIEW_ID = "preview"
PREVIEW_CODE = "XEM-TRUOC"


@dataclass(frozen=True, slots=True)
class ReportDownload:
    file_name: str
    content_type: str
    size: int
    chunks: AsyncGenerator[bytes, None]


def object_key(report: Report) -> str:
    return f"reports/{report.id}/{report.code}.csv"


def _params(report: Report) -> ReportParams:
    return ReportParams(
        type=report.type,
        farm_id=report.farm_id,
        plot_id=report.plot_id,
        station_id=report.station_id,
        date_from=report.period_from,
        date_to=report.period_to,
    )


def _file_name(report: Report) -> str:
    return (
        f"{report.code}_{report.type.value.lower()}_"
        f"{report.period_from.isoformat()}_{report.period_to.isoformat()}.csv"
    )


class ReportService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings,
        storage: MinioStorage,
        images: ImageUrlService,
        directory: Mapping[str, str] | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self.session = session
        self.repo = ReportRepository(session)
        self.storage = storage
        self.bucket = settings.MINIO_BUCKET_REPORTS
        self.prefix = settings.API_V1_PREFIX
        self.directory: Mapping[str, str] = directory or {}
        self.builder = ReportBuilder(session, images, directory=self.directory, clock=clock)
        self._clock = clock

    # ------------------------------------------------------------------ mapping
    def _response(self, report: Report) -> ReportResponse:
        return ReportResponse(
            id=to_api_id(report.id),
            code=report.code,
            title=report.title,
            params=params_response(_params(report)),
            created_by=report.created_by,
            created_at=report.created_at,
            file=ReportFileResponse(
                file_name=_file_name(report),
                content_type=CONTENT_TYPE,
                download_path=f"{self.prefix}/reports/{report.id}/download",
            ),
        )

    def _meta(self, report: Report) -> ReportMeta:
        return ReportMeta(
            id=to_api_id(report.id),
            code=report.code,
            title=report.title,
            created_by=report.created_by,
            created_at=report.created_at,
            response=self._response(report),
        )

    # ------------------------------------------------------------------ RPT-01
    async def list_reports(self) -> list[ReportResponse]:
        async with self.session.begin():
            return [self._response(r) for r in await self.repo.all()]

    # ------------------------------------------------------------------ RPT-03
    async def preview(self, user: CurrentUser, params: ReportParams) -> ReportDataResponse:
        await self.builder.validate(params)
        now = self._clock()
        title = REPORT_TYPE_LABELS[params.type]
        draft = ReportResponse(
            id=PREVIEW_ID,
            code=PREVIEW_CODE,
            title=title,
            params=params_response(params),
            created_by=user.id,
            created_at=now,
        )
        meta = ReportMeta(PREVIEW_ID, PREVIEW_CODE, title, user.id, now, draft)
        return await self.builder.build(params, meta)

    # ------------------------------------------------------------------ RPT-02
    async def generate(self, user: CurrentUser, params: ReportParams) -> ReportDataResponse:
        draft = await self.preview(user, params)  # validates the parameters
        uploaded: tuple[str, str] | None = None
        committed = False
        try:
            async with self.session.begin():
                report = Report(
                    code=f"TMP-{uuid.uuid4().hex[:24].upper()}",
                    title=REPORT_TYPE_LABELS[params.type],
                    type=params.type,
                    farm_id=params.farm_id,
                    plot_id=params.plot_id,
                    station_id=params.station_id,
                    period_from=params.date_from,
                    period_to=params.date_to,
                    created_by=user.id,
                )
                self.repo.add(report)
                await self.repo.flush()
                report.code = f"BC-{report.id:04d}"
                await self.repo.flush()
                await self.session.refresh(report)
                data = draft.model_copy(update={"report": self._response(report)})
                content = render_csv(
                    data, created_by_name=self.directory.get(user.id, user.full_name)
                )
                key = object_key(report)
                await self.storage.put_bytes(self.bucket, key, content, content_type=CONTENT_TYPE)
                uploaded = (self.bucket, key)
                self.session.add(
                    new_activity(
                        user,
                        ActivityKind.SYSTEM,
                        f"Tạo báo cáo {report.code}",
                        f"{report.title} · {data.scope_label} · "
                        f"{params.date_from:%d/%m/%Y} – {params.date_to:%d/%m/%Y}",
                        farm_id=params.farm_id,
                        station_id=params.station_id,
                        link="/reports",
                    )
                )
            committed = True
        finally:
            if uploaded is not None and not committed:
                await self._remove(*uploaded, reason="report not saved")
        return data

    # ------------------------------------------------------------------ RPT-04
    async def get_data(self, report_id: int) -> ReportDataResponse:
        async with self.session.begin():
            report = await self.repo.get(report_id)
            if report is None:
                raise NotFoundException(ErrorCode.REPORT_NOT_FOUND)
            meta = self._meta(report)
            params = _params(report)
        return await self.builder.build(params, meta)

    # ------------------------------------------------------------------ RPT-05
    async def delete(self, user: CurrentUser, report_id: int) -> None:
        async with self.session.begin():
            report = await self.repo.get(report_id, for_update=True)
            if report is None:
                raise NotFoundException(ErrorCode.REPORT_NOT_FOUND)
            key = object_key(report)
            self.session.add(
                new_activity(
                    user,
                    ActivityKind.SYSTEM,
                    f"Xóa báo cáo {report.code}",
                    report.title,
                    link="/reports",
                )
            )
            await self.repo.delete(report)
        await self._remove(self.bucket, key, reason="report deleted")

    # ------------------------------------------------------------------ RPT-06
    async def download(self, report_id: int) -> ReportDownload:
        async with self.session.begin():
            report = await self.repo.get(report_id)
            if report is None:
                raise NotFoundException(ErrorCode.REPORT_NOT_FOUND)
            key = object_key(report)
            name = _file_name(report)
        try:
            info = await self.storage.stat_object(self.bucket, key)
        except StorageObjectNotFoundError as exc:
            raise NotFoundException(ErrorCode.REPORT_FILE_NOT_FOUND) from exc
        return ReportDownload(
            file_name=name,
            content_type=CONTENT_TYPE,
            size=info.size,
            chunks=self.storage.stream_object(self.bucket, key),
        )

    async def _remove(self, bucket: str, key: str, *, reason: str) -> None:
        try:
            await self.storage.delete_object(bucket, key)
        except StorageError as exc:
            logger.error(
                "Orphan object requires cleanup ({}): bucket={} key={} ({})",
                reason,
                bucket,
                key,
                exc.error_code,
            )
