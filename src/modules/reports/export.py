"""CSV export of a report (the format the frontend already exports: UTF-8 with
BOM so spreadsheet programs show Vietnamese text correctly; comma separated).

The file is a real CSV produced by the ``csv`` module (no new dependency), with
the report metadata, KPIs, the table, insights and the counting/threshold notes.
Cells that a spreadsheet would evaluate as a formula (``= + - @``, tab, CR) are
prefixed with an apostrophe (CSV injection protection).
"""

from __future__ import annotations

import csv
import io

from src.modules.reports.builder import REPORT_TYPE_LABELS, format_date, format_datetime
from src.modules.reports.schemas import ReportDataResponse

CONTENT_TYPE = "text/csv; charset=utf-8"
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    if text.startswith(_FORMULA_PREFIXES) and not _is_number(text):
        return "'" + text
    return text


def _is_number(text: str) -> bool:
    try:
        float(text.replace(",", "."))
    except ValueError:
        return False
    return True


def render_csv(data: ReportDataResponse, *, created_by_name: str) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")

    def row(*values: object) -> None:
        writer.writerow([_cell(v) for v in values])

    params = data.params
    row("Báo cáo", data.title)
    row("Mã báo cáo", data.report.code)
    row("Loại báo cáo", REPORT_TYPE_LABELS[params.type])
    row("Phạm vi", data.scope_label)
    row("Kỳ báo cáo", f"{format_date(params.date_from)} – {format_date(params.date_to)}")
    row("Thời điểm tạo (giờ Việt Nam)", format_datetime(data.generated_at))
    row("Người tạo", created_by_name)
    row()
    row("Chỉ số", "Giá trị", "Ghi chú")
    for kpi in data.kpis:
        row(kpi.label, kpi.value, kpi.hint or "")
    row()
    columns = data.table.columns
    if columns:
        row(*(c.label for c in columns))
        for item in data.table.rows:
            row(*(item.get(c.key, "") for c in columns))
        if not data.table.rows:
            row("Không có dữ liệu trong kỳ báo cáo.")
        row()
    row("Nhận xét")
    for text in data.insights:
        row(text)
    row()
    row("Cách tính và lưu ý")
    for text in data.disclaimer:
        row(text)
    return buffer.getvalue().encode("utf-8-sig")
