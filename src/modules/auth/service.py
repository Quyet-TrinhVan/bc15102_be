"""Demo authentication service (ADR-012, ADR-028, ADR-029).

Not production authentication: three configured accounts, plain environment
passwords compared in constant time, sessions in process memory. It refuses to
work when ``APP_ENV=production`` even if settings validation were bypassed.
"""

from __future__ import annotations

import hashlib
import hmac
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta

from loguru import logger

from configs.exceptions import (
    ErrorCode,
    NotFoundException,
    TooManyRequestsException,
    UnauthorizedException,
)
from configs.settings import Settings
from src.core.security import AuthDisabledException, CurrentUser, RoleCode
from src.modules.auth.accounts import (
    ACCOUNTS_DEFINED_AT,
    ROLES,
    DemoAccount,
    RoleDefinition,
    load_demo_accounts,
)
from src.modules.auth.schemas import AuthSessionResponse, RoleResponse, UserResponse
from src.modules.auth.sessions import DemoSession, LoginRateLimiter, SessionStore
from src.utils.clock import Clock, utc_now

# Compared against when the identifier matches no account, so that unknown and
# known identifiers take the same path (no account enumeration by timing).
_DUMMY_DIGEST = hashlib.sha256(b"agriguard-demo-no-account").digest()


def _normalize(identifier: str) -> str:
    return identifier.strip().lower()


def _password_matches(provided: str, account: DemoAccount | None) -> bool:
    provided_digest = hashlib.sha256(provided.encode("utf-8")).digest()
    if account is None or account.password is None:
        hmac.compare_digest(provided_digest, _DUMMY_DIGEST)
        return False
    expected = hashlib.sha256(account.password.get_secret_value().encode("utf-8")).digest()
    return hmac.compare_digest(provided_digest, expected)


@dataclass(frozen=True, slots=True)
class LoginResult:
    token: str
    session: DemoSession
    account: DemoAccount


class DemoAuthService:
    """Implements ``src.core.security.Authenticator`` for the demo accounts."""

    def __init__(self, settings: Settings, *, clock: Clock = utc_now) -> None:
        self._enabled = settings.DEMO_AUTH_ENABLED and not settings.is_production
        self._accounts = load_demo_accounts(settings)
        self._by_id = {account.id: account for account in self._accounts}
        self._session_ttl = timedelta(seconds=settings.DEMO_AUTH_SESSION_TTL_SECONDS)
        self._remember_ttl = timedelta(seconds=settings.DEMO_AUTH_REMEMBER_TTL_SECONDS)
        self._clock = clock
        self.sessions = SessionStore(max_sessions=settings.DEMO_AUTH_MAX_SESSIONS, clock=clock)
        self.limiter = LoginRateLimiter(
            max_failures=settings.DEMO_AUTH_LOGIN_MAX_FAILURES,
            window_seconds=settings.DEMO_AUTH_LOGIN_WINDOW_SECONDS,
        )
        self._last_login: dict[str, datetime] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ Authenticator
    @property
    def enabled(self) -> bool:
        return self._enabled

    def resolve(self, token: str) -> CurrentUser | None:
        if not self._enabled:
            return None
        session = self.sessions.get(token)
        if session is None:
            return None
        account = self._by_id.get(session.account_id)
        if account is None:
            return None
        return CurrentUser(
            id=account.id,
            role=account.profile.role,
            permissions=frozenset(account.role.permissions),
            full_name=account.profile.full_name,
        )

    # ------------------------------------------------------------------ Use cases
    def login(
        self, identifier: str, password: str, *, remember: bool, client: str
    ) -> AuthSessionResponse:
        self._require_enabled()
        normalized = _normalize(identifier)
        limiter_key = f"{client}|{normalized}"
        retry_after = self.limiter.retry_after(limiter_key)
        if retry_after is not None:
            logger.warning("Demo login throttled (too many failures)")
            raise TooManyRequestsException(headers={"Retry-After": str(retry_after)})

        account = self._find(normalized)
        if not _password_matches(password, account) or account is None:
            self.limiter.record_failure(limiter_key)
            logger.info("Demo login failed")
            raise UnauthorizedException(ErrorCode.INVALID_CREDENTIALS)

        self.limiter.reset(limiter_key)
        ttl = self._remember_ttl if remember else self._session_ttl
        token, session = self.sessions.create(account.id, ttl=ttl, remember=remember)
        with self._lock:
            self._last_login[account.id] = session.created_at
        logger.info("Demo login succeeded: account={} remember={}", account.id, remember)
        return self._session_response(token, session, account)

    def current_session(self, token: str) -> AuthSessionResponse:
        self._require_enabled()
        session = self.sessions.get(token)
        account = self._by_id.get(session.account_id) if session else None
        if session is None or account is None:
            raise UnauthorizedException(ErrorCode.SESSION_INVALID)
        return self._session_response(token, session, account)

    def logout(self, token: str) -> None:
        self._require_enabled()
        if self.sessions.revoke(token):
            logger.info("Demo session ended by logout")

    def list_users(self) -> list[UserResponse]:
        return [self._user_response(account) for account in self._accounts]

    def get_user(self, user_id: str) -> UserResponse:
        account = self._by_id.get(user_id)
        if account is None:
            raise NotFoundException(ErrorCode.USER_NOT_FOUND)
        return self._user_response(account)

    def account_name(self, user_id: str) -> str | None:
        account = self._by_id.get(user_id)
        return account.profile.full_name if account else None

    @staticmethod
    def list_roles() -> list[RoleResponse]:
        return [_role_response(ROLES[code]) for code in RoleCode]

    # ------------------------------------------------------------------ Helpers
    def _require_enabled(self) -> None:
        if not self._enabled:
            raise AuthDisabledException()

    def _find(self, normalized: str) -> DemoAccount | None:
        found: DemoAccount | None = None
        for account in self._accounts:
            if normalized in (account.email.lower(), account.profile.username):
                found = account
        return found

    def _user_response(self, account: DemoAccount) -> UserResponse:
        profile = account.profile
        with self._lock:
            last_login = self._last_login.get(account.id)
        return UserResponse(
            id=profile.id,
            email=account.email,
            username=profile.username,
            full_name=profile.full_name,
            phone="",
            role_code=profile.role,
            organization=profile.organization,
            title=profile.title,
            status="ACTIVE",
            avatar_color=profile.avatar_color,
            farm_ids=[],
            created_at=ACCOUNTS_DEFINED_AT,
            last_login_at=last_login,
        )

    def _session_response(
        self, token: str, session: DemoSession, account: DemoAccount
    ) -> AuthSessionResponse:
        return AuthSessionResponse(
            access_token=token,
            expires_at=session.expires_at,
            remember=session.remember,
            user=self._user_response(account),
            role=_role_response(account.role),
        )


def _role_response(role: RoleDefinition) -> RoleResponse:
    return RoleResponse(
        id=role.id,
        code=role.code,
        name=role.name,
        description=role.description,
        permissions=list(role.permissions),
    )
