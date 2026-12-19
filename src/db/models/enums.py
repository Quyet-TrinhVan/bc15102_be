"""Business enumerations shared by ORM models and (later) API schemas.

Values are UPPER_CASE strings that match the frontend TypeScript unions
(``bc15102_fe/src/types/entities.ts``) unless the BE-05 contract says otherwise.
They are stored as ``VARCHAR`` + ``CHECK`` (non-native enums) so that adding a
value later is a plain constraint change instead of ``ALTER TYPE``.
"""

from __future__ import annotations

from enum import StrEnum


class FarmStatus(StrEnum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    ARCHIVED = "ARCHIVED"


class DeviceStatus(StrEnum):
    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"
    MAINTENANCE = "MAINTENANCE"
    ERROR = "ERROR"


class SyncStatus(StrEnum):
    SYNCED = "SYNCED"
    PENDING = "PENDING"
    FAILED = "FAILED"
    NEVER = "NEVER"


class CaptureFrequency(StrEnum):
    DAILY = "DAILY"
    TWICE_DAILY = "TWICE_DAILY"
    EVERY_6H = "EVERY_6H"
    EVERY_12H = "EVERY_12H"


class TrapSessionStatus(StrEnum):
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"


class TrapSessionOrigin(StrEnum):
    """Provenance of a trap session (BE-10A.1).

    ``FIELD``: a trap sheet recorded through the normal lifecycle (seed, trap
    replacement, start/close).
    ``DEMO_HISTORICAL``: created automatically to hold a historical DEMO
    observation (``DEMO_HISTORICAL_OBSERVATIONS_ENABLED``); always CLOSED, it is
    not evidence that a physical trap sheet existed in that interval.
    """

    FIELD = "FIELD"
    DEMO_HISTORICAL = "DEMO_HISTORICAL"


class MaintenanceType(StrEnum):
    INSTALLATION = "INSTALLATION"
    CAMERA_CLEANING = "CAMERA_CLEANING"
    BATTERY = "BATTERY"
    FIRMWARE = "FIRMWARE"
    REPAIR = "REPAIR"
    INSPECTION = "INSPECTION"


class MaintenanceResult(StrEnum):
    OK = "OK"
    NEEDS_FOLLOW_UP = "NEEDS_FOLLOW_UP"


class ImageSource(StrEnum):
    """Where a trap image came from (frontend ``ImageSource``)."""

    UPLOAD = "UPLOAD"
    SAMPLE = "SAMPLE"
    STATION = "STATION"


class CaptureTimeSource(StrEnum):
    """Provenance of ``trap_images.captured_at``.

    ``CLIENT``: the uploader supplied the capture time.
    ``UPLOAD_TIME``: none was supplied; the server receive time was used and is
    flagged so it is never mistaken for a real capture time.
    ``DEMO_OBSERVATION``: an observation moment chosen by the user in historical
    demo mode (BE-10A.1); a simulated observation time, not the real capture time
    of the photo. Duplicate identity: (station, captured_at, sha256).
    """

    CLIENT = "CLIENT"
    UPLOAD_TIME = "UPLOAD_TIME"
    DEMO_OBSERVATION = "DEMO_OBSERVATION"


class VerificationStatus(StrEnum):
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    ADJUSTED = "ADJUSTED"
    REJECTED = "REJECTED"


class BoxSource(StrEnum):
    MODEL = "MODEL"
    MANUAL = "MANUAL"


class RiskLevel(StrEnum):
    NORMAL = "NORMAL"
    WATCH = "WATCH"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class AlertStatus(StrEnum):
    NEW = "NEW"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED = "RESOLVED"


class AlertAction(StrEnum):
    CREATED = "CREATED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    ASSIGNED = "ASSIGNED"
    STATUS_CHANGED = "STATUS_CHANGED"
    NOTE = "NOTE"
    ATTACHMENT = "ATTACHMENT"
    JOURNAL_LINKED = "JOURNAL_LINKED"
    UPDATED = "UPDATED"


class JournalType(StrEnum):
    FIELD_INSPECTION = "FIELD_INSPECTION"
    PEST_INSPECTION = "PEST_INSPECTION"
    TRAP_REPLACEMENT = "TRAP_REPLACEMENT"
    DEVICE_INSTALLATION = "DEVICE_INSTALLATION"
    DEVICE_MAINTENANCE = "DEVICE_MAINTENANCE"
    PEST_CONTROL = "PEST_CONTROL"
    PESTICIDE_RECORD = "PESTICIDE_RECORD"
    OTHER = "OTHER"


class JournalOutcome(StrEnum):
    COMPLETED = "COMPLETED"
    FOLLOW_UP = "FOLLOW_UP"
    NOT_COMPLETED = "NOT_COMPLETED"


class ReportType(StrEnum):
    OVERVIEW = "OVERVIEW"
    PEST_MONITORING = "PEST_MONITORING"
    STATION_ACTIVITY = "STATION_ACTIVITY"
    ALERTS = "ALERTS"
    JOURNALS = "JOURNALS"


class NotificationKind(StrEnum):
    ALERT = "ALERT"
    SYNC = "SYNC"
    DETECTION = "DETECTION"
    JOURNAL = "JOURNAL"
    SYSTEM = "SYSTEM"


class ActivityKind(StrEnum):
    SYNC = "SYNC"
    DETECTION = "DETECTION"
    ALERT = "ALERT"
    TRAP_REPLACEMENT = "TRAP_REPLACEMENT"
    JOURNAL = "JOURNAL"
    MAINTENANCE = "MAINTENANCE"
    SYSTEM = "SYSTEM"
