"""Demo authentication endpoints: login, current session, logout (AUTH-01..03)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials

from configs.exceptions import UnauthorizedException
from configs.responses import error_responses
from src.core.security import CurrentUserDep, bearer_scheme, bearer_token
from src.modules.auth.dependencies import AuthServiceDep
from src.modules.auth.schemas import AuthSessionResponse, LoginRequest

router = APIRouter(prefix="/auth", tags=["auth"])


def get_session_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> str:
    token = bearer_token(credentials)
    if token is None:
        raise UnauthorizedException()
    return token


SessionTokenDep = Annotated[str, Depends(get_session_token)]


@router.post(
    "/login",
    response_model=AuthSessionResponse,
    summary="Đăng nhập bằng tài khoản demo",
    responses=error_responses(401, 422, 429, 503),
)
async def login(
    payload: LoginRequest, request: Request, service: AuthServiceDep
) -> AuthSessionResponse:
    client = request.client.host if request.client else "unknown"
    return service.login(
        payload.identifier, payload.password, remember=payload.remember, client=client
    )


@router.get(
    "/me",
    response_model=AuthSessionResponse,
    summary="Phiên đăng nhập hiện tại",
    responses=error_responses(401, 503),
)
async def me(
    _user: CurrentUserDep, token: SessionTokenDep, service: AuthServiceDep
) -> AuthSessionResponse:
    return service.current_session(token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Đăng xuất (hủy phiên)",
    responses=error_responses(401, 503),
)
async def logout(_user: CurrentUserDep, token: SessionTokenDep, service: AuthServiceDep) -> None:
    service.logout(token)
