"""Auth, user and role schemas (frontend ``LoginPayload``, ``AuthSession``,
``User``, ``Role``). ``AuthSession.refreshToken`` is not part of the backend
contract (ADAPT, ADR-012)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from src.core.schemas import ApiSchema
from src.core.security import Permission, RoleCode


class LoginRequest(ApiSchema):
    identifier: str = Field(min_length=1, max_length=254, description="E-mail or username.")
    password: str = Field(min_length=1, max_length=256, repr=False)
    remember: bool = False


class UserResponse(ApiSchema):
    id: str
    email: str
    username: str
    full_name: str
    phone: str
    role_code: RoleCode
    organization: str
    title: str
    status: Literal["ACTIVE"]
    avatar_color: str
    farm_ids: list[str] = Field(description="Always empty: no per-farm scoping in the demo.")
    created_at: datetime
    last_login_at: datetime | None = Field(
        default=None, description="Last successful login since the backend started."
    )


class RoleResponse(ApiSchema):
    id: str
    code: RoleCode
    name: str
    description: str
    permissions: list[Permission]


class AuthSessionResponse(ApiSchema):
    access_token: str
    expires_at: datetime
    remember: bool
    user: UserResponse
    role: RoleResponse
