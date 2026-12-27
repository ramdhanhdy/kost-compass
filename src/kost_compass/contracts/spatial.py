"""Spatial search, location confidence, and surrounding amenity contracts.

Stdlib-only validated domain records inheriting from ``Record``.
"""

from __future__ import annotations

from enum import StrEnum
from dataclasses import dataclass
from typing import Annotated

from .base import Count, Positive, Record, _NonEmpty, _Range
from .enums import TravelMode

__all__ = [
    'DestinationPin',
    'LocationConfidence',
    'PropertySurroundings',
    'SpatialFilters',
]


class LocationConfidence(StrEnum):
    """Coordinate validation tier computed against administrative boundaries."""

    VERIFIED_POINT = 'verified_point'
    BORDER_BUFFER = 'border_buffer'
    STREET_POINT = 'street_point'
    STREET_MISMATCH = 'street_mismatch'
    DISTRICT_MISMATCH = 'district_mismatch'
    DISTRICT_CENTROID_ONLY = 'district_centroid_only'
    MALFORMED_OR_MISSING = 'malformed_or_missing'


@dataclass(frozen=True, slots=True, kw_only=True)
class PropertySurroundings(Record):
    """Precomputed static walking/straight-line proximity to transit and daily amenities."""

    nearest_rail_stop_name: str | None = None
    nearest_rail_network: str | None = None
    nearest_rail_distance_m: Count | None = None
    nearest_brt_stop_name: str | None = None
    nearest_brt_distance_m: Count | None = None
    nearest_gym_name: str | None = None
    nearest_gym_m: Count | None = None
    nearest_minimarket_m: Count | None = None
    nearest_supermarket_m: Count | None = None
    nearest_mall_name: str | None = None
    nearest_mall_m: Count | None = None
    nearest_laundry_m: Count | None = None
    nearest_healthcare_m: Count | None = None
    food_places_within_300m: Count | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DestinationPin(Record):
    """User-entered office, campus, or client site coordinate with desired travel modes."""

    label: str
    lat: Annotated[float, _Range(-90, 90)]
    lon: Annotated[float, _Range(-180, 180)]
    modes: Annotated[tuple[TravelMode, ...], _NonEmpty()] = (
        TravelMode.RIDE_HAILING,
        TravelMode.MOTORCYCLE,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class SpatialFilters(Record):
    """Radius, district fallback, gender policy, and surrounding amenity filters."""

    max_search_radius_m: Positive = 10_000
    include_unpinned_in_districts: tuple[str, ...] = ()
    gender_policy: tuple[str, ...] = ()
    max_rail_distance_m: Count | None = None
    max_brt_distance_m: Count | None = None
    max_gym_distance_m: Count | None = None
    max_minimarket_distance_m: Count | None = None
    max_mall_distance_m: Count | None = None
