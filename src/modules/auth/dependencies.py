"""Dependencies of the auth module that other modules may use."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from src.modules.auth.service import DemoAuthService


def get_auth_service(request: Request) -> DemoAuthService:
    service: DemoAuthService = request.app.state.authenticator
    return service


AuthServiceDep = Annotated[DemoAuthService, Depends(get_auth_service)]
