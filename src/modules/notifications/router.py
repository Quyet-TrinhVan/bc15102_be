"""Notification endpoints (NTF-01..04). Read state belongs to the logged-in demo
account; no request field can name another account."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from configs.exceptions import ErrorCode, NotFoundException
from configs.responses import error_responses
from src.core.dependencies import DbSessionDep
from src.core.ids import parse_path_id
from src.core.security import CurrentUserDep
from src.modules.notifications.schemas import NotificationResponse, UnreadCountResponse
from src.modules.notifications.service import NotificationService

router = APIRouter(tags=["notifications"])


def get_notification_service(session: DbSessionDep) -> NotificationService:
    return NotificationService(session)


ServiceDep = Annotated[NotificationService, Depends(get_notification_service)]


@router.get(
    "/notifications",
    response_model=list[NotificationResponse],
    summary="50 thông báo mới nhất (read theo tài khoản đang đăng nhập)",
    responses=error_responses(401, 503),
)
async def list_notifications(
    user: CurrentUserDep, service: ServiceDep
) -> list[NotificationResponse]:
    return await service.list_for(user)


@router.get(
    "/notifications/unread-count",
    response_model=UnreadCountResponse,
    summary="Số thông báo chưa đọc của tài khoản đang đăng nhập",
    responses=error_responses(401, 503),
)
async def unread_count(user: CurrentUserDep, service: ServiceDep) -> UnreadCountResponse:
    return await service.unread_count(user)


@router.post(
    "/notifications/read-all",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Đánh dấu tất cả đã đọc (chỉ cho tài khoản hiện tại)",
    responses=error_responses(401, 503),
)
async def mark_all_read(user: CurrentUserDep, service: ServiceDep) -> Response:
    await service.mark_all_read(user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/notifications/{notification_id}/read",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Đánh dấu một thông báo đã đọc (idempotent)",
    responses=error_responses(401, 404, 503),
)
async def mark_read(notification_id: str, user: CurrentUserDep, service: ServiceDep) -> Response:
    parsed = parse_path_id(notification_id)
    if parsed is None:
        raise NotFoundException(ErrorCode.NOTIFICATION_NOT_FOUND)
    await service.mark_read(user, parsed)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
