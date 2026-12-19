"""Dependency giving business routers the image URL service (created by ``create_app``)."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from src.modules.images.service import ImageUrlService


def get_image_urls(request: Request) -> ImageUrlService:
    service: ImageUrlService = request.app.state.image_urls
    return service


ImageUrlDep = Annotated[ImageUrlService, Depends(get_image_urls)]
