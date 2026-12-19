"""Historical DEMO observations (BE-10A.1): trap session grouping policy.

Enabled only by ``DEMO_HISTORICAL_OBSERVATIONS_ENABLED`` (refused in production) and
only for an observation moment explicitly chosen by the user.

Resolution of the trap session for a moment ``t`` of station ``s``:

A. a session of ``s`` holds ``t`` (``[started_at, ended_at)``): that session, unchanged;
B. otherwise a CLOSED session marked ``DEMO_HISTORICAL`` is created for the gap that
   holds ``t``, limited to the local calendar day (Asia/Ho_Chi_Minh) of ``t``:
   ``[max(local 00:00, end of the previous session), min(next local 00:00, start of
   the next session))``. Later observations of that day fall into it (rule A), so
   one historical day of one station shares one session; two days never do (a day
   is the grouping unit, no inference that photos of different days share a trap
   sheet). The window never overlaps another session by construction;
C. the window must lie entirely in the past (``end <= now``): a moment after the
   last session that has not ended yet (no ACTIVE session, today) keeps the normal
   behaviour (``TRAP_SESSION_NOT_FOUND``); no ACTIVE session is ever created here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from src.modules.common import LOCAL_TZ

SESSION_CODE_MAX = 32
DEMO_CODE_SUFFIX = "DEMO"
DEMO_TRAP_TYPE = ""
DEMO_SESSION_NOTE = (
    "Phiên lịch sử DEMO tạo tự động khi nhập quan sát ngày {day} (chế độ quan sát lịch sử "
    "DEMO). Không phải phiên bẫy được ghi nhận tại vườn."
)


@dataclass(frozen=True, slots=True)
class DemoWindow:
    started_at: datetime
    ended_at: datetime

    @property
    def local_day(self) -> str:
        return self.started_at.astimezone(LOCAL_TZ).strftime("%d/%m/%Y")

    @property
    def code_day(self) -> str:
        return self.started_at.astimezone(LOCAL_TZ).strftime("%Y%m%d")


def demo_window(
    moment: datetime,
    *,
    previous_end: datetime | None,
    next_start: datetime | None,
    now: datetime,
) -> DemoWindow | None:
    """Interval of the historical DEMO session holding ``moment`` (rule B), or
    ``None`` when it would not lie entirely in the past (rule C).

    Precondition: no session of the station holds ``moment``; ``previous_end`` is
    the latest ``ended_at <= moment`` and ``next_start`` the first ``started_at >
    moment`` of the station's sessions."""
    day = moment.astimezone(LOCAL_TZ).date()
    day_start = datetime.combine(day, time(0), LOCAL_TZ)
    day_end = datetime.combine(day + timedelta(days=1), time(0), LOCAL_TZ)
    start = max(day_start, previous_end) if previous_end is not None else day_start
    end = min(day_end, next_start) if next_start is not None else day_end
    if end > now or not start <= moment < end:
        return None
    return DemoWindow(started_at=start, ended_at=end)


def demo_code_base(station_code: str, station_id: int, window: DemoWindow) -> str:
    """``TS-<station code>-<YYYYMMDD>-DEMO`` (station id when the code is too long;
    room is kept for a ``-<n>`` suffix)."""
    base = f"TS-{station_code}-{window.code_day}-{DEMO_CODE_SUFFIX}"
    if len(base) + 4 > SESSION_CODE_MAX:
        base = f"TS-{station_id}-{window.code_day}-{DEMO_CODE_SUFFIX}"
    return base


def next_code(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    suffix = 2
    while f"{base}-{suffix}" in taken:
        suffix += 1
    return f"{base}-{suffix}"
