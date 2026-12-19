"""ORM model registry used by Alembic autogenerate.

Every model module is imported here so that ``metadata`` contains all tables
when Alembic (or a test) loads it. Importing models has no side effects: no
database connection is opened.

Design: docs/architecture/DATABASE_DESIGN.md; columns:
docs/architecture/DATA_DICTIONARY.md.
"""

from src.db.base import Base
from src.db.models.alerts import Alert, AlertEvent
from src.db.models.detections import Detection, DetectionBox, TrapImage
from src.db.models.farms import Farm, Plot, Region
from src.db.models.journals import Attachment, Journal
from src.db.models.operations import (
    Activity,
    AlertThreshold,
    AppSettings,
    Notification,
    NotificationRead,
    Report,
)
from src.db.models.stations import MaintenanceRecord, Station, StationConfig, TrapSession

metadata = Base.metadata

__all__ = [
    "Activity",
    "Alert",
    "AlertEvent",
    "AlertThreshold",
    "AppSettings",
    "Attachment",
    "Base",
    "Detection",
    "DetectionBox",
    "Farm",
    "Journal",
    "MaintenanceRecord",
    "Notification",
    "NotificationRead",
    "Plot",
    "Region",
    "Report",
    "Station",
    "StationConfig",
    "TrapImage",
    "TrapSession",
    "metadata",
]
