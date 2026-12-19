"""Demo accounts and the static role → permission matrix (OD-02, ADR-014).

Profiles (display data) are fixed here so that actor ids stay stable across
restarts: business records store ``usr_admin`` / ``usr_farmer`` /
``usr_technician`` as actor ids. Login e-mails and passwords come from settings
(environment); no password exists in source code.

Role matrix: derived from the frontend ``DEFAULT_ROLES`` and narrowed to the
Project Owner matrix of BE-06 (never wider than the frontend):

- ``users:manage`` and ``demo:reset`` are granted to nobody (not offered).
- FARMER: no ``farm:write`` / ``station:sync`` (Owner: farmers view farms, plots
  and stations).
- TECHNICIAN: no ``settings:*`` (Owner: settings and thresholds are ADMIN).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import SecretStr

from configs.settings import Settings
from src.core.security import Permission, RoleCode

P = Permission

# Fixed reference date of the demo account definitions (BE-06), exposed as the
# frontend ``User.createdAt``. Accounts are configuration, not database rows.
ACCOUNTS_DEFINED_AT = datetime(2026, 12, 19, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class RoleDefinition:
    id: str
    code: RoleCode
    name: str
    description: str
    permissions: tuple[Permission, ...]


ROLES: dict[RoleCode, RoleDefinition] = {
    RoleCode.ADMIN: RoleDefinition(
        id="role_admin",
        code=RoleCode.ADMIN,
        name="Quản trị viên",
        description="Toàn quyền các chức năng nghiệp vụ demo: vườn, lô, trạm, cài đặt.",
        permissions=tuple(Permission),
    ),
    RoleCode.FARMER: RoleDefinition(
        id="role_farmer",
        code=RoleCode.FARMER,
        name="Chủ vườn",
        description=(
            "Theo dõi vườn, lô và trạm; tải ảnh và xác nhận kết quả nhận diện; "
            "xử lý cảnh báo, ghi nhật ký canh tác và báo cáo."
        ),
        permissions=(
            P.DETECTION_RUN,
            P.DETECTION_VERIFY,
            P.ALERT_MANAGE,
            P.JOURNAL_WRITE,
            P.JOURNAL_DELETE,
            P.REPORT_EXPORT,
        ),
    ),
    RoleCode.TECHNICIAN: RoleDefinition(
        id="role_technician",
        code=RoleCode.TECHNICIAN,
        name="Cán bộ kỹ thuật",
        description=(
            "Vận hành trạm, cấu hình và phiên bẫy; bảo trì; xác minh kết quả AI; "
            "xử lý cảnh báo, nhật ký và báo cáo."
        ),
        permissions=(
            P.STATION_WRITE,
            P.STATION_SYNC,
            P.MAINTENANCE_WRITE,
            P.DETECTION_RUN,
            P.DETECTION_VERIFY,
            P.ALERT_MANAGE,
            P.ALERT_ASSIGN,
            P.JOURNAL_WRITE,
            P.REPORT_EXPORT,
        ),
    ),
}


@dataclass(frozen=True, slots=True)
class DemoProfile:
    id: str
    role: RoleCode
    username: str
    full_name: str
    organization: str
    title: str
    avatar_color: str


# Display profiles of the frontend demo personas (fictional people; no phone).
PROFILES: dict[RoleCode, DemoProfile] = {
    RoleCode.ADMIN: DemoProfile(
        id="usr_admin",
        role=RoleCode.ADMIN,
        username="admin",
        full_name="Trần Minh Quân",
        organization="AgriGuard AI (demo)",
        title="Quản trị hệ thống",
        avatar_color="#1D633D",
    ),
    RoleCode.FARMER: DemoProfile(
        id="usr_farmer",
        role=RoleCode.FARMER,
        username="farmer",
        full_name="Nguyễn Văn Hùng",
        organization="Vườn cam Cao Phong",
        title="Chủ vườn",
        avatar_color="#C2410C",
    ),
    RoleCode.TECHNICIAN: DemoProfile(
        id="usr_technician",
        role=RoleCode.TECHNICIAN,
        username="technician",
        full_name="Lê Thị Mai",
        organization="Tổ kỹ thuật BVTV (demo)",
        title="Cán bộ kỹ thuật",
        avatar_color="#0E7490",
    ),
}


@dataclass(frozen=True, slots=True)
class DemoAccount:
    profile: DemoProfile
    email: str
    # ``None`` when demo authentication is disabled and no password is configured.
    password: SecretStr | None

    @property
    def id(self) -> str:
        return self.profile.id

    @property
    def role(self) -> RoleDefinition:
        return ROLES[self.profile.role]


def load_demo_accounts(settings: Settings) -> tuple[DemoAccount, ...]:
    """The three demo accounts, in role order ADMIN, FARMER, TECHNICIAN."""
    emails = settings.demo_account_emails()
    passwords = settings.demo_account_passwords()
    return tuple(
        DemoAccount(
            profile=PROFILES[role],
            email=emails[role.value].strip(),
            password=passwords[role.value],
        )
        for role in RoleCode
    )
