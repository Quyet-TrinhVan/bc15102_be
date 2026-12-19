"""UNIT: demo authentication (BE-06) — sessions, limiter, service, settings, roles.

Passwords are generated per test run (``secrets``); none is written in source.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from loguru import logger
from pydantic import SecretStr, ValidationError

from configs.exceptions import (
    AppException,
    ErrorCode,
    NotFoundException,
    TooManyRequestsException,
    UnauthorizedException,
)
from configs.settings import Settings
from src.core.security import AuthDisabledException, Permission, RoleCode
from src.modules.auth.accounts import ROLES
from src.modules.auth.service import DemoAuthService
from src.modules.auth.sessions import LoginRateLimiter, SessionStore
from tests.support import unit_settings

pytestmark = pytest.mark.unit

T0 = datetime(2026, 12, 19, 1, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


def demo_passwords() -> dict[str, str]:
    return {role: f"Pw-{secrets.token_urlsafe(16)}" for role in ("ADMIN", "FARMER", "TECHNICIAN")}


def demo_settings(passwords: dict[str, str] | None = None, **overrides: Any) -> Settings:
    values = passwords or demo_passwords()
    return unit_settings(
        DEMO_AUTH_ENABLED=True,
        DEMO_ADMIN_PASSWORD=values["ADMIN"],
        DEMO_FARMER_PASSWORD=values["FARMER"],
        DEMO_TECHNICIAN_PASSWORD=values["TECHNICIAN"],
        **overrides,
    )


@pytest.fixture
def passwords() -> dict[str, str]:
    return demo_passwords()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def service(passwords: dict[str, str], clock: FakeClock) -> DemoAuthService:
    return DemoAuthService(demo_settings(passwords), clock=clock)


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    yield lines
    logger.remove(sink)


# --------------------------------------------------------------------------- sessions
def test_session_store_issues_random_tokens_and_keeps_only_digests(clock: FakeClock) -> None:
    store = SessionStore(max_sessions=10, clock=clock)
    token_a, session = store.create("usr_admin", ttl=timedelta(hours=1), remember=False)
    token_b, _ = store.create("usr_admin", ttl=timedelta(hours=1), remember=False)
    assert token_a != token_b and len(token_a) >= 43
    assert store.get(token_a) == session
    assert token_a not in repr(store.__dict__)  # tokens are not stored in clear
    assert store.get("not-a-token") is None


def test_session_expires_at_an_absolute_time(clock: FakeClock) -> None:
    store = SessionStore(max_sessions=10, clock=clock)
    token, session = store.create("usr_admin", ttl=timedelta(minutes=5), remember=False)
    assert session.expires_at == T0 + timedelta(minutes=5)
    clock.advance(minutes=4)
    assert store.get(token) is not None  # access does not extend the session
    clock.advance(minutes=1)
    assert store.get(token) is None
    assert len(store) == 0


def test_session_store_is_bounded(clock: FakeClock) -> None:
    store = SessionStore(max_sessions=2, clock=clock)
    first, _ = store.create("a", ttl=timedelta(hours=1), remember=False)
    second, _ = store.create("b", ttl=timedelta(hours=1), remember=False)
    third, _ = store.create("c", ttl=timedelta(hours=1), remember=False)
    assert len(store) == 2
    assert store.get(first) is None  # oldest evicted
    assert store.get(second) is not None and store.get(third) is not None


def test_session_store_drops_expired_sessions_before_live_ones(clock: FakeClock) -> None:
    store = SessionStore(max_sessions=2, clock=clock)
    store.create("short", ttl=timedelta(minutes=1), remember=False)
    live, _ = store.create("long", ttl=timedelta(hours=1), remember=False)
    clock.advance(minutes=2)
    store.create("new", ttl=timedelta(hours=1), remember=False)
    assert store.get(live) is not None
    assert len(store) == 2


def test_revoke_and_purge(clock: FakeClock) -> None:
    store = SessionStore(max_sessions=5, clock=clock)
    token, _ = store.create("a", ttl=timedelta(minutes=1), remember=False)
    assert store.revoke(token) is True
    assert store.revoke(token) is False
    store.create("b", ttl=timedelta(minutes=1), remember=False)
    clock.advance(minutes=2)
    assert store.purge_expired() == 1


# --------------------------------------------------------------------------- limiter
def test_limiter_blocks_after_max_failures_within_window() -> None:
    now = [100.0]
    limiter = LoginRateLimiter(max_failures=3, window_seconds=60, monotonic=lambda: now[0])
    for _ in range(2):
        limiter.record_failure("k")
    assert limiter.retry_after("k") is None
    limiter.record_failure("k")
    retry = limiter.retry_after("k")
    assert retry is not None and 1 <= retry <= 61
    assert limiter.retry_after("other") is None
    now[0] += 61
    assert limiter.retry_after("k") is None


def test_limiter_reset_and_memory_bound() -> None:
    limiter = LoginRateLimiter(max_failures=1, window_seconds=60, max_keys=3)
    limiter.record_failure("k")
    assert limiter.retry_after("k") is not None
    limiter.reset("k")
    assert limiter.retry_after("k") is None
    for index in range(10):
        limiter.record_failure(f"key-{index}")
    assert len(limiter) == 3


# --------------------------------------------------------------------------- service
@pytest.mark.parametrize(
    ("role", "identifier"),
    [
        ("ADMIN", "admin"),
        ("FARMER", "  FARMER  "),
        ("TECHNICIAN", "technician"),
    ],
)
def test_login_with_username(
    service: DemoAuthService, passwords: dict[str, str], role: str, identifier: str
) -> None:
    result = service.login(identifier, passwords[role], remember=False, client="1.2.3.4")
    assert result.user.role_code == role
    assert result.role.code == role
    assert result.user.farm_ids == []
    user = service.resolve(result.access_token)
    assert user is not None and user.role == role
    assert user.permissions == frozenset(ROLES[RoleCode(role)].permissions)


def test_login_with_configured_email_is_case_insensitive(
    service: DemoAuthService, passwords: dict[str, str]
) -> None:
    email = demo_settings(passwords).DEMO_ADMIN_EMAIL
    result = service.login(email.upper(), passwords["ADMIN"], remember=False, client="c")
    assert result.user.email == email


def test_session_ttl_and_remember_ttl(
    service: DemoAuthService, passwords: dict[str, str], clock: FakeClock
) -> None:
    settings = demo_settings(passwords)
    short = service.login("admin", passwords["ADMIN"], remember=False, client="c")
    long = service.login("admin", passwords["ADMIN"], remember=True, client="c")
    assert short.expires_at == T0 + timedelta(seconds=settings.DEMO_AUTH_SESSION_TTL_SECONDS)
    assert long.expires_at == T0 + timedelta(seconds=settings.DEMO_AUTH_REMEMBER_TTL_SECONDS)
    assert long.remember is True
    clock.advance(seconds=settings.DEMO_AUTH_SESSION_TTL_SECONDS)
    assert service.resolve(short.access_token) is None
    assert service.resolve(long.access_token) is not None
    with pytest.raises(UnauthorizedException) as info:
        service.current_session(short.access_token)
    assert info.value.error_code == ErrorCode.SESSION_INVALID


@pytest.mark.parametrize(
    ("identifier", "password_of"),
    [("admin", "FARMER"), ("nobody", "ADMIN"), ("", "ADMIN"), ("admin", None)],
)
def test_wrong_credentials_give_one_generic_error(
    service: DemoAuthService,
    passwords: dict[str, str],
    identifier: str,
    password_of: str | None,
) -> None:
    password = passwords[password_of] if password_of else "x"
    with pytest.raises(UnauthorizedException) as info:
        service.login(identifier, password, remember=False, client="c")
    assert info.value.error_code == ErrorCode.INVALID_CREDENTIALS
    assert info.value.status_code == 401


def test_repeated_failures_are_throttled_then_reset_on_success(
    passwords: dict[str, str], clock: FakeClock
) -> None:
    service = DemoAuthService(demo_settings(passwords, DEMO_AUTH_LOGIN_MAX_FAILURES=2), clock=clock)
    for _ in range(2):
        with pytest.raises(UnauthorizedException):
            service.login("admin", "wrong-password", remember=False, client="ip1")
    with pytest.raises(TooManyRequestsException) as info:
        service.login("admin", passwords["ADMIN"], remember=False, client="ip1")
    assert info.value.status_code == 429
    assert info.value.headers is not None
    assert int(info.value.headers["Retry-After"]) >= 1
    # Another client (or another identifier) is not blocked.
    service.login("admin", passwords["ADMIN"], remember=False, client="ip2")
    service.login("farmer", passwords["FARMER"], remember=False, client="ip1")


def test_logout_ends_only_that_session(service: DemoAuthService, passwords: dict[str, str]) -> None:
    first = service.login("admin", passwords["ADMIN"], remember=False, client="c")
    second = service.login("admin", passwords["ADMIN"], remember=False, client="c")
    service.logout(first.access_token)
    assert service.resolve(first.access_token) is None
    assert service.resolve(second.access_token) is not None
    service.logout(first.access_token)  # idempotent


def test_users_and_roles_are_read_only_views(
    service: DemoAuthService, passwords: dict[str, str]
) -> None:
    users = service.list_users()
    assert [u.id for u in users] == ["usr_admin", "usr_farmer", "usr_technician"]
    assert all(u.last_login_at is None and u.phone == "" for u in users)
    service.login("farmer", passwords["FARMER"], remember=False, client="c")
    assert service.get_user("usr_farmer").last_login_at == T0
    with pytest.raises(NotFoundException):
        service.get_user("usr_missing")
    assert [r.code for r in service.list_roles()] == ["ADMIN", "FARMER", "TECHNICIAN"]


def test_responses_and_logs_never_contain_passwords(
    service: DemoAuthService, passwords: dict[str, str], log_lines: list[str]
) -> None:
    result = service.login("admin", passwords["ADMIN"], remember=False, client="c")
    with pytest.raises(UnauthorizedException):
        service.login("admin", passwords["FARMER"], remember=False, client="c")
    dumped = result.model_dump_json(by_alias=True)
    logs = "\n".join(log_lines)
    for password in passwords.values():
        assert password not in dumped
        assert password not in logs
    assert result.access_token not in logs
    assert "refreshToken" not in dumped


def test_disabled_service_refuses_and_resolves_nothing(passwords: dict[str, str]) -> None:
    service = DemoAuthService(unit_settings(DEMO_AUTH_ENABLED=False))
    assert service.enabled is False
    with pytest.raises(AuthDisabledException) as info:
        service.login("admin", passwords["ADMIN"], remember=False, client="c")
    assert info.value.status_code == 503
    assert service.resolve("anything") is None


def test_service_is_disabled_in_production_even_if_validation_was_bypassed(
    passwords: dict[str, str],
) -> None:
    settings = demo_settings(passwords).model_copy(update={"APP_ENV": "production"})
    service = DemoAuthService(settings)
    assert service.enabled is False
    with pytest.raises(AppException):
        service.login("admin", passwords["ADMIN"], remember=False, client="c")


# --------------------------------------------------------------------------- settings
def _errors(**overrides: Any) -> str:
    with pytest.raises(ValidationError) as info:
        unit_settings(**overrides)
    return str(info.value)


def test_settings_require_every_demo_password_when_enabled() -> None:
    message = _errors(DEMO_AUTH_ENABLED=True)
    for role in ("ADMIN", "FARMER", "TECHNICIAN"):
        assert f"DEMO_{role}_PASSWORD is required" in message


def test_settings_reject_placeholder_short_and_shared_passwords() -> None:
    values = demo_passwords()
    message = _errors(
        DEMO_AUTH_ENABLED=True,
        DEMO_ADMIN_PASSWORD="change_me_demo_admin",
        DEMO_FARMER_PASSWORD="short",
        DEMO_TECHNICIAN_PASSWORD=values["TECHNICIAN"],
    )
    assert "DEMO_ADMIN_PASSWORD must be a non-placeholder" in message
    assert "DEMO_FARMER_PASSWORD must be a non-placeholder" in message
    shared = _errors(
        DEMO_AUTH_ENABLED=True,
        DEMO_ADMIN_PASSWORD=values["ADMIN"],
        DEMO_FARMER_PASSWORD=values["ADMIN"],
        DEMO_TECHNICIAN_PASSWORD=values["TECHNICIAN"],
    )
    assert "must be distinct" in shared
    assert values["ADMIN"] not in shared  # messages never echo the secret


def test_settings_require_longer_passwords_in_demo_environment() -> None:
    nine = {role: f"{role[:2]}-{secrets.token_hex(3)}" for role in ("A", "F", "T")}
    message = _errors(
        APP_ENV="demo",
        DEMO_AUTH_ENABLED=True,
        DEMO_ADMIN_PASSWORD=nine["A"],
        DEMO_FARMER_PASSWORD=nine["F"],
        DEMO_TECHNICIAN_PASSWORD=nine["T"],
    )
    assert "12+ characters" in message


def test_settings_reject_demo_auth_in_production() -> None:
    values = demo_passwords()
    message = _errors(
        APP_ENV="production",
        DEMO_AUTH_ENABLED=True,
        DEMO_ADMIN_PASSWORD=values["ADMIN"],
        DEMO_FARMER_PASSWORD=values["FARMER"],
        DEMO_TECHNICIAN_PASSWORD=values["TECHNICIAN"],
    )
    assert "must not be enabled when APP_ENV=production" in message


def test_settings_reject_duplicate_emails_and_short_remember_ttl() -> None:
    values = demo_passwords()
    message = _errors(
        DEMO_AUTH_ENABLED=True,
        DEMO_ADMIN_PASSWORD=values["ADMIN"],
        DEMO_FARMER_PASSWORD=values["FARMER"],
        DEMO_TECHNICIAN_PASSWORD=values["TECHNICIAN"],
        DEMO_FARMER_EMAIL="Same@Example.test",
        DEMO_TECHNICIAN_EMAIL="same@example.test",
        DEMO_AUTH_SESSION_TTL_SECONDS=7200,
        DEMO_AUTH_REMEMBER_TTL_SECONDS=3600,
    )
    assert "DEMO_*_EMAIL values must be distinct" in message
    assert "DEMO_AUTH_REMEMBER_TTL_SECONDS must be >=" in message


def test_passwords_are_secret_strings() -> None:
    settings = demo_settings()
    assert isinstance(settings.DEMO_ADMIN_PASSWORD, SecretStr)
    assert "**********" in repr(settings.DEMO_ADMIN_PASSWORD)


def test_empty_password_values_mean_not_configured() -> None:
    settings = unit_settings(DEMO_ADMIN_PASSWORD="")
    assert settings.DEMO_ADMIN_PASSWORD is None


# --------------------------------------------------------------------------- roles
def test_role_matrix_follows_owner_decisions() -> None:
    admin, farmer, technician = (
        set(ROLES[RoleCode.ADMIN].permissions),
        set(ROLES[RoleCode.FARMER].permissions),
        set(ROLES[RoleCode.TECHNICIAN].permissions),
    )
    assert admin == set(Permission)
    assert farmer == {
        Permission.DETECTION_RUN,
        Permission.DETECTION_VERIFY,
        Permission.ALERT_MANAGE,
        Permission.JOURNAL_WRITE,
        Permission.JOURNAL_DELETE,
        Permission.REPORT_EXPORT,
    }
    assert technician == {
        Permission.STATION_WRITE,
        Permission.STATION_SYNC,
        Permission.MAINTENANCE_WRITE,
        Permission.DETECTION_RUN,
        Permission.DETECTION_VERIFY,
        Permission.ALERT_MANAGE,
        Permission.ALERT_ASSIGN,
        Permission.JOURNAL_WRITE,
        Permission.REPORT_EXPORT,
    }
    every = {p.value for p in Permission}
    assert "users:manage" not in every and "demo:reset" not in every
