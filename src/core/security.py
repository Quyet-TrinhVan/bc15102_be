"""Authentication and authorization primitives shared by every business module.

Business modules depend only on ``CurrentUser`` and ``require_permission`` from
here (ADR-029); they never touch the session store. The concrete authenticator
(demo authentication, ``src.modules.auth``) is created by the application
factory and stored on ``app.state.authenticator``.

Rules:
- The identity always comes from the server-side session behind the Bearer
  token; a role or actor id sent by the client is never trusted.
- 401 = missing, invalid or expired token; 403 = authenticated but the role
  lacks the permission; 503 = demo authentication is disabled on the server.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus
from typing import Annotated, Protocol

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from configs.exceptions import (
    AppException,
    ErrorCode,
    ForbiddenException,
    UnauthorizedException,
)


class RoleCode(StrEnum):
    ADMIN = "ADMIN"
    FARMER = "FARMER"
    TECHNICIAN = "TECHNICIAN"


class Permission(StrEnum):
    """Permission codes of the frontend (``Permission`` in ``types/entities.ts``).

    ``users:manage`` and ``demo:reset`` are deliberately absent: user management
    and demo reset are not offered by the backend (REMOVED_FROM_DEMO).
    """

    FARM_WRITE = "farm:write"
    FARM_DELETE = "farm:delete"
    STATION_WRITE = "station:write"
    STATION_SYNC = "station:sync"
    MAINTENANCE_WRITE = "maintenance:write"
    DETECTION_RUN = "detection:run"
    DETECTION_VERIFY = "detection:verify"
    ALERT_MANAGE = "alert:manage"
    ALERT_ASSIGN = "alert:assign"
    JOURNAL_WRITE = "journal:write"
    JOURNAL_DELETE = "journal:delete"
    REPORT_EXPORT = "report:export"
    SETTINGS_THRESHOLDS = "settings:thresholds"
    SETTINGS_SCHEDULE = "settings:schedule"


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """The authenticated demo account of the current request."""

    id: str
    role: RoleCode
    permissions: frozenset[Permission]
    full_name: str

    def has(self, permission: Permission) -> bool:
        return permission in self.permissions


class Authenticator(Protocol):
    """What the API layer needs from an authentication implementation."""

    @property
    def enabled(self) -> bool: ...

    def resolve(self, token: str) -> CurrentUser | None:
        """Return the user of a valid, unexpired token, else ``None``."""
        ...


class AuthDisabledException(AppException):
    """Demo authentication is switched off (or the environment forbids it)."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    default_error_code = ErrorCode.AUTH_DISABLED


bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="DemoBearer",
    description="Access token returned by POST /api/v1/auth/login (demo authentication).",
)


def get_authenticator(request: Request) -> Authenticator:
    authenticator: Authenticator = request.app.state.authenticator
    return authenticator


def bearer_token(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    """The raw Bearer token, or ``None`` when absent or another scheme."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        return None
    token = credentials.credentials.strip()
    return token or None


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    authenticator: Annotated[Authenticator, Depends(get_authenticator)],
) -> CurrentUser:
    if not authenticator.enabled:
        raise AuthDisabledException()
    token = bearer_token(credentials)
    if token is None:
        raise UnauthorizedException()
    user = authenticator.resolve(token)
    if user is None:
        raise UnauthorizedException(ErrorCode.SESSION_INVALID)
    return user


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def require_permission(permission: Permission) -> Callable[..., Awaitable[CurrentUser]]:
    """Dependency factory: the current user, or 403 without ``permission``."""

    async def dependency(user: CurrentUserDep) -> CurrentUser:
        if not user.has(permission):
            raise ForbiddenException()
        return user

    dependency.__name__ = f"require_{permission.value.replace(':', '_')}"
    return dependency
