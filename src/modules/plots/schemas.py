"""Plot schemas (frontend ``Plot``, ``PlotInput``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Self

from pydantic import Field

from src.core.ids import EntityId, to_api_id
from src.core.schemas import ApiSchema
from src.db.models import Plot
from src.modules.farms.schemas import EntityCode, GeoPoint, LongText, Name, Text100

# Frontend ``PlotFormDialog`` rules.
PlotAreaHa = Annotated[float, Field(gt=0, le=1_000)]


class PlotCreateRequest(ApiSchema):
    """Frontend ``PlotInput``."""

    farm_id: EntityId
    code: EntityCode
    name: Name
    area_ha: PlotAreaHa
    variety: Text100 = ""
    # Upper bound (current year, Asia/Ho_Chi_Minh) checked by the service.
    planting_year: Annotated[int, Field(ge=1980, le=2100)]
    tree_count: Annotated[int, Field(ge=0, le=100_000)] = 0
    note: LongText = ""


class PlotUpdateRequest(PlotCreateRequest):
    """Same fields as create. Moving a plot that has stations or records to another
    farm is refused (409 ``PLOT_IN_USE``)."""


class PlotSchematic(ApiSchema):
    x: float
    y: float
    w: float
    h: float


class PlotDetailResponse(ApiSchema):
    """Frontend ``Plot``."""

    id: str
    farm_id: str
    code: str
    name: str
    area_ha: float
    variety: str
    planting_year: int
    tree_count: int
    schematic: PlotSchematic | None
    boundary: list[GeoPoint]
    note: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, plot: Plot) -> Self:
        schematic = plot.schematic
        return cls(
            id=to_api_id(plot.id),
            farm_id=to_api_id(plot.farm_id),
            code=plot.code,
            name=plot.name,
            area_ha=plot.area_ha,
            variety=plot.variety,
            planting_year=plot.planting_year,
            tree_count=plot.tree_count,
            schematic=PlotSchematic.model_validate(schematic) if schematic else None,
            boundary=[GeoPoint.model_validate(point) for point in plot.boundary],
            note=plot.note,
            created_at=plot.created_at,
            updated_at=plot.updated_at,
        )
