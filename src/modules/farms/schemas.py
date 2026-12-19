"""Region and farm schemas (frontend ``Region``, ``Farm``, ``FarmInput``,
``FarmSummary``, ``FarmFilter``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Self

from pydantic import AfterValidator, Field, StringConstraints

from src.core.ids import EntityId, to_api_id
from src.core.schemas import ApiSchema
from src.db.models import Farm, Region
from src.db.models.enums import FarmStatus, RiskLevel

CODE_REGEX = r"^[A-Z0-9][A-Z0-9._-]*$"
ILLUSTRATION_REGEX = r"^illustration:[a-z0-9-]+$"


def _upper(value: str) -> str:
    return value.upper()


# Codes are trimmed and upper-cased like the frontend mock, then checked.
EntityCode = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=32),
    AfterValidator(_upper),
    StringConstraints(pattern=CODE_REGEX),
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Text100 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
Text200 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Text500 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)]
LongText = Annotated[str, StringConstraints(max_length=5000)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]
# Frontend form rule: positive, at most 10 000 ha.
AreaHa = Annotated[float, Field(gt=0, le=10_000)]


class GeoPoint(ApiSchema):
    lat: Latitude
    lng: Longitude


class RegionResponse(ApiSchema):
    id: str
    code: str
    name: str
    province: str
    center: GeoPoint

    @classmethod
    def from_model(cls, region: Region) -> Self:
        return cls(
            id=to_api_id(region.id),
            code=region.code,
            name=region.name,
            province=region.province,
            center=GeoPoint(lat=region.center_lat, lng=region.center_lng),
        )


class FarmCreateRequest(ApiSchema):
    """Frontend ``FarmInput``. ``regionId`` is optional: when omitted the only
    region in the database is used (OD-08)."""

    code: EntityCode
    name: Name
    address: Text500 = ""
    province: Text100 = ""
    area_ha: AreaHa
    crop: Text100 = ""
    varieties: list[Text100] = Field(default_factory=list, max_length=20)
    owner_name: Text200 = ""
    owner_phone: Phone = ""
    status: FarmStatus = FarmStatus.ACTIVE
    description: LongText = ""
    lat: Latitude
    lng: Longitude
    region_id: EntityId | None = None


class FarmUpdateRequest(FarmCreateRequest):
    """Same fields as create; ``regionId`` omitted keeps the current region."""


class FarmImageUpdateRequest(ApiSchema):
    """Only built-in illustrations; uploaded farm images are DEFERRED (OD-07)."""

    image_ref: str = Field(max_length=64, pattern=ILLUSTRATION_REGEX)


class FarmDetailResponse(ApiSchema):
    """Frontend ``Farm``."""

    id: str
    region_id: str
    code: str
    name: str
    address: str
    province: str
    area_ha: float
    crop: str
    varieties: list[str]
    owner_name: str
    owner_phone: str
    status: FarmStatus
    location: GeoPoint
    image_ref: str
    description: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, farm: Farm) -> Self:
        return cls(
            id=to_api_id(farm.id),
            region_id=to_api_id(farm.region_id),
            code=farm.code,
            name=farm.name,
            address=farm.address,
            province=farm.province,
            area_ha=farm.area_ha,
            crop=farm.crop,
            varieties=list(farm.varieties),
            owner_name=farm.owner_name,
            owner_phone=farm.owner_phone,
            status=farm.status,
            location=GeoPoint(lat=farm.latitude, lng=farm.longitude),
            image_ref=farm.image_ref,
            description=farm.description,
            created_at=farm.created_at,
            updated_at=farm.updated_at,
        )


class FarmSummaryResponse(ApiSchema):
    """Frontend ``FarmSummary``: counts and risk derived from records."""

    farm: FarmDetailResponse
    plot_count: int
    station_count: int
    risk_level: RiskLevel
    open_alerts: int
    latest_total_count: int
