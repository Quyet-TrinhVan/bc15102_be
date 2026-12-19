"""Master data: regions → farms → plots.

Delete behavior: every foreign key is ``RESTRICT``. A farm or plot that still has
children (plots, stations, journals, reports) cannot be deleted; the service
returns 409 instead of silently removing monitoring history.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Double,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base
from src.db.models.common import CODE, CODE_PATTERN, NAME, IdentityPk, Timestamps, enum_type
from src.db.models.enums import FarmStatus

if TYPE_CHECKING:
    from src.db.models.stations import Station

ILLUSTRATION_PATTERN = "^illustration:[a-z0-9-]+$"


class Region(IdentityPk, Timestamps, Base):
    """Growing region (frontend ``Region``); reference data for farms."""

    __tablename__ = "regions"
    __table_args__ = (
        UniqueConstraint("code"),
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        CheckConstraint("center_lat BETWEEN -90 AND 90", name="center_lat_range"),
        CheckConstraint("center_lng BETWEEN -180 AND 180", name="center_lng_range"),
    )

    code: Mapped[str] = mapped_column(CODE)
    name: Mapped[str] = mapped_column(NAME)
    province: Mapped[str] = mapped_column(String(100))
    center_lat: Mapped[float] = mapped_column(Double)
    center_lng: Mapped[float] = mapped_column(Double)

    farms: Mapped[list[Farm]] = relationship(back_populates="region", lazy="raise")


class Farm(IdentityPk, Timestamps, Base):
    """Orchard (frontend ``Farm``)."""

    __tablename__ = "farms"
    __table_args__ = (
        UniqueConstraint("code"),
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        CheckConstraint("area_ha >= 0", name="area_non_negative"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
        # Only built-in illustrations: never a data URL or binary image (AC-21).
        CheckConstraint(f"image_ref ~ '{ILLUSTRATION_PATTERN}'", name="image_ref_format"),
    )

    region_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("regions.id", ondelete="RESTRICT"), index=True
    )
    code: Mapped[str] = mapped_column(CODE)
    name: Mapped[str] = mapped_column(NAME)
    address: Mapped[str] = mapped_column(String(500), server_default="")
    province: Mapped[str] = mapped_column(String(100), server_default="")
    area_ha: Mapped[float] = mapped_column(Double)
    crop: Mapped[str] = mapped_column(String(100), server_default="")
    varieties: Mapped[list[str]] = mapped_column(
        ARRAY(String(100)), server_default=text("'{}'::varchar[]")
    )
    owner_name: Mapped[str] = mapped_column(String(200), server_default="")
    owner_phone: Mapped[str] = mapped_column(String(32), server_default="")
    status: Mapped[FarmStatus] = mapped_column(enum_type(FarmStatus, "status"))
    latitude: Mapped[float] = mapped_column(Double)
    longitude: Mapped[float] = mapped_column(Double)
    image_ref: Mapped[str] = mapped_column(String(64), server_default="illustration:orchard-1")
    description: Mapped[str] = mapped_column(Text, server_default="")

    region: Mapped[Region] = relationship(back_populates="farms", lazy="raise")
    plots: Mapped[list[Plot]] = relationship(back_populates="farm", lazy="raise")


class Plot(IdentityPk, Timestamps, Base):
    """Production plot inside a farm (frontend ``Plot``)."""

    __tablename__ = "plots"
    __table_args__ = (
        UniqueConstraint("farm_id", "code"),
        # Target of composite foreign keys that guarantee "plot belongs to farm".
        UniqueConstraint("id", "farm_id"),
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        CheckConstraint("area_ha >= 0", name="area_non_negative"),
        CheckConstraint("planting_year BETWEEN 1900 AND 2100", name="planting_year_range"),
        CheckConstraint("tree_count >= 0", name="tree_count_non_negative"),
        CheckConstraint("jsonb_typeof(boundary) = 'array'", name="boundary_is_array"),
    )

    farm_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("farms.id", ondelete="RESTRICT"))
    code: Mapped[str] = mapped_column(CODE)
    name: Mapped[str] = mapped_column(NAME)
    area_ha: Mapped[float] = mapped_column(Double)
    variety: Mapped[str] = mapped_column(String(100), server_default="")
    planting_year: Mapped[int] = mapped_column(SmallInteger)
    tree_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Display-only layout hints for the orchard schematic: {x, y, w, h} in 0..1.
    schematic: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Display-only polygon: [{lat, lng}, ...].
    boundary: Mapped[list[dict[str, float]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    note: Mapped[str] = mapped_column(Text, server_default="")

    farm: Mapped[Farm] = relationship(back_populates="plots", lazy="raise")
    stations: Mapped[list[Station]] = relationship(back_populates="plot", lazy="raise")
