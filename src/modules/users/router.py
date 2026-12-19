"""Read-only demo users and roles (USR-01, USR-02, ROLE-01).

The data is the configured demo accounts and the static role matrix (OD-02);
there are no users/roles tables. Create/update/delete users and permission
editing are not offered (REMOVED_FROM_DEMO).
"""

from __future__ import annotations

from fastapi import APIRouter

from configs.responses import error_responses
from src.core.security import CurrentUserDep
from src.modules.auth.dependencies import AuthServiceDep
from src.modules.auth.schemas import RoleResponse, UserResponse

router = APIRouter(tags=["users"])


@router.get(
    "/users",
    response_model=list[UserResponse],
    summary="Danh sách tài khoản demo",
    responses=error_responses(401, 503),
)
async def list_users(_user: CurrentUserDep, service: AuthServiceDep) -> list[UserResponse]:
    return service.list_users()


@router.get(
    "/users/{user_id}",
    response_model=UserResponse,
    summary="Một tài khoản demo",
    responses=error_responses(401, 404, 503),
)
async def get_user(user_id: str, _user: CurrentUserDep, service: AuthServiceDep) -> UserResponse:
    return service.get_user(user_id)


@router.get(
    "/roles",
    response_model=list[RoleResponse],
    summary="Vai trò và quyền (tĩnh)",
    responses=error_responses(401, 503),
)
async def list_roles(_user: CurrentUserDep, service: AuthServiceDep) -> list[RoleResponse]:
    return service.list_roles()
