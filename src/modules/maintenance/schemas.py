"""Maintenance schemas (frontend ``MaintenanceRecord``, ``MaintenanceInput``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Self

from pydantic import AwareDatetime, StringConstraints

from src.core.ids import EntityId, to_api_id
from src.core.schemas import ApiSchema
from src.db.models import MaintenanceRecord
from src.db.models.enums import MaintenanceResult, MaintenanceType


class MaintenanceRequest(ApiSchema):
    """``stationId`` is optional (the path decides); when sent it must match."""

    station_id: EntityId | None = None
    type: MaintenanceType
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    description: Annotated[str, StringConstraints(max_length=5000)] = ""
    performed_at: AwareDatetime
    performed_by: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    result: MaintenanceResult


class MaintenanceResponse(ApiSchema):
    id: str
    station_id: str
    type: MaintenanceType
    title: str
    description: str
    performed_at: datetime
    performed_by: str
    result: MaintenanceResult
    created_at: datetime

    @classmethod
    def from_model(cls, row: MaintenanceRecord) -> Self:
        return cls(
            id=to_api_id(row.id),
            station_id=to_api_id(row.station_id),
            type=row.type,
            title=row.title,
            description=row.description,
            performed_at=row.performed_at,
            performed_by=row.performed_by,
            result=row.result,
            created_at=row.created_at,
        )
