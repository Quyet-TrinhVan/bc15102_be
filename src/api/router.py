"""Top-level router: health probes at the root, versioned API under the prefix."""

from __future__ import annotations

from fastapi import APIRouter

from configs.settings import Settings
from src.api.routes import health, info
from src.modules.alerts import router as alerts
from src.modules.auth import router as auth
from src.modules.detections import router as detections
from src.modules.farms import router as farms
from src.modules.images import router as images
from src.modules.journals import router as journals
from src.modules.maintenance import router as maintenance
from src.modules.monitoring import router as monitoring
from src.modules.notifications import router as notifications
from src.modules.plots import router as plots
from src.modules.reports import router as reports
from src.modules.settings import router as app_settings
from src.modules.stations import router as stations
from src.modules.users import router as users


def build_api_router(settings: Settings) -> APIRouter:
    router = APIRouter()
    router.include_router(health.router)

    v1 = APIRouter(prefix=settings.API_V1_PREFIX)
    v1.include_router(info.router)
    v1.include_router(auth.router)
    v1.include_router(users.router)
    v1.include_router(farms.router)
    v1.include_router(plots.router)
    v1.include_router(stations.router)
    v1.include_router(detections.router)
    v1.include_router(monitoring.router)
    v1.include_router(images.router)
    v1.include_router(maintenance.router)
    v1.include_router(alerts.router)
    v1.include_router(journals.router)
    v1.include_router(reports.router)
    v1.include_router(app_settings.router)
    v1.include_router(notifications.router)
    router.include_router(v1)
    return router
