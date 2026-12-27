"""Live office-pin spatial search, PostGIS/in-memory catalogs, and FastAPI ``/api/search`` router."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, Protocol

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..contracts.base import CONTRACT_VERSION, ContractError, FieldError, parse_json
from ..contracts.enums import CoordinatePrecision, DataKind, TravelMode
from ..contracts.offers import Location, OfferBundle
from ..contracts.scenarios import Assessment, ComparisonResult, Destination, Scenario
from ..contracts.spatial import (
    DestinationPin,
    LocationConfidence,
    PropertySurroundings,
    SpatialFilters,
)
from ..decision import compare_offers
from ..geo import haversine_km
from ..routing.h3_cells import latlng_to_res9_cell
from ..routing.service import (
    HexRoute,
    HexRouteCache,
    InMemoryHexRouteCache,
    OsrmTableClient,
    attach_office_routes,
)
from .errors import ApiError, body

__all__ = [
    'POSTGIS_CANDIDATE_QUERY',
    'POSTGIS_NO_DESTINATION_QUERY',
    'InMemorySpatialCatalog',
    'PoiPoint',
    'PostGISSpatialCatalog',
    'RoutingTelemetry',
    'SpatialCandidate',
    'SpatialCatalog',
    'SpatialOfferEntry',
    'SpatialSearchResult',
    'SpatialSearchService',
    'compute_surroundings_from_pois',
    'create_spatial_router',
]

MAX_SEARCH_JSON_BYTES = 200_000
USER_OFFICE_DESTINATION_ID = 'user-office'

_SERVING_CONFIDENCES = frozenset(
    {LocationConfidence.VERIFIED_POINT, LocationConfidence.BORDER_BUFFER}
)

# Exact parameterized PostGIS spatial candidate query from LLD 03 Section 8.
POSTGIS_CANDIDATE_QUERY = """
WITH office AS (
    SELECT ST_SetSRID(ST_MakePoint(%(office_lon)s, %(office_lat)s), 4326)::geography AS geom
)
SELECT
    o.offer_id,
    o.lat,
    o.lon,
    o.h3_res9_index,
    o.location_confidence,
    o.kecamatan_name,
    o.gender_policy,
    ROUND((ST_Distance(o.serving_geom, office.geom) / 1000.0)::numeric, 2) AS straight_line_km,
    o.nearest_rail_stop_name,
    o.nearest_rail_network,
    o.nearest_rail_distance_m,
    o.nearest_brt_stop_name,
    o.nearest_brt_distance_m,
    o.nearest_gym_name,
    o.nearest_gym_m,
    o.nearest_minimarket_m,
    o.nearest_supermarket_m,
    o.nearest_mall_name,
    o.nearest_mall_m,
    o.nearest_laundry_m,
    o.nearest_healthcare_m,
    o.food_places_within_300m,
    o.offer_bundle_base,
    hr.outbound_minutes,
    hr.return_minutes,
    hr.road_distance_km,
    hr.route_source
FROM marts.fct_active_offers AS o
CROSS JOIN office
LEFT JOIN cache.hex_routes AS hr
    ON hr.origin_h3 = o.h3_res9_index
   AND hr.dest_h3 = %(dest_h3)s
   AND hr.mode = %(primary_mode)s
WHERE (
        (o.serving_geom IS NOT NULL AND ST_DWithin(o.serving_geom, office.geom, %(max_search_radius_m)s))
        OR (o.serving_geom IS NULL AND o.kecamatan_name = ANY(%(include_unpinned_districts)s))
      )
  AND (%(gender_filter)s IS NULL OR o.gender_policy = ANY(%(gender_filter)s))
  AND (%(max_rail_m)s IS NULL OR o.nearest_rail_distance_m <= %(max_rail_m)s)
  AND (%(max_brt_m)s IS NULL OR o.nearest_brt_distance_m <= %(max_brt_m)s)
  AND (%(max_gym_m)s IS NULL OR o.nearest_gym_m <= %(max_gym_m)s)
  AND (%(max_minimarket_m)s IS NULL OR o.nearest_minimarket_m <= %(max_minimarket_m)s)
  AND (%(max_mall_m)s IS NULL OR o.nearest_mall_m <= %(max_mall_m)s)
ORDER BY o.serving_geom <-> office.geom NULLS LAST
LIMIT %(limit)s;
""".strip()

POSTGIS_NO_DESTINATION_QUERY = """
SELECT
    o.offer_id,
    o.lat,
    o.lon,
    o.h3_res9_index,
    o.location_confidence,
    o.kecamatan_name,
    o.gender_policy,
    NULL::numeric AS straight_line_km,
    o.nearest_rail_stop_name,
    o.nearest_rail_network,
    o.nearest_rail_distance_m,
    o.nearest_brt_stop_name,
    o.nearest_brt_distance_m,
    o.nearest_gym_name,
    o.nearest_gym_m,
    o.nearest_minimarket_m,
    o.nearest_supermarket_m,
    o.nearest_mall_name,
    o.nearest_mall_m,
    o.nearest_laundry_m,
    o.nearest_healthcare_m,
    o.food_places_within_300m,
    o.offer_bundle_base,
    NULL::integer AS outbound_minutes,
    NULL::integer AS return_minutes,
    NULL::numeric AS road_distance_km,
    NULL::text AS route_source
FROM marts.fct_active_offers AS o
WHERE (%(district_filter)s IS NULL OR o.kecamatan_name = ANY(%(district_filter)s))
  AND (%(gender_filter)s IS NULL OR o.gender_policy = ANY(%(gender_filter)s))
  AND (%(max_rail_m)s IS NULL OR o.nearest_rail_distance_m <= %(max_rail_m)s)
  AND (%(max_brt_m)s IS NULL OR o.nearest_brt_distance_m <= %(max_brt_m)s)
  AND (%(max_gym_m)s IS NULL OR o.nearest_gym_m <= %(max_gym_m)s)
  AND (%(max_minimarket_m)s IS NULL OR o.nearest_minimarket_m <= %(max_minimarket_m)s)
  AND (%(max_mall_m)s IS NULL OR o.nearest_mall_m <= %(max_mall_m)s)
ORDER BY o.offer_id ASC
LIMIT %(limit)s;
""".strip()


@dataclass(frozen=True, slots=True, kw_only=True)
class PoiPoint:
    """Point of interest used by ``InMemorySpatialCatalog.from_bundles`` to compute surroundings."""

    category: str  # 'rail' | 'brt' | 'gym' | 'minimarket' | 'supermarket' | 'mall' | 'laundry' | 'healthcare' | 'food'
    name: str
    lat: float
    lon: float
    network: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SpatialOfferEntry:
    """One active offer with its validated location metadata and precomputed surroundings."""

    offer_id: str
    lat: float | None
    lon: float | None
    h3_res9_index: str | None
    location_confidence: LocationConfidence
    kecamatan_name: str | None = None
    gender_policy: str | None = None
    surroundings: PropertySurroundings = field(default_factory=PropertySurroundings)
    bundle: OfferBundle

    @property
    def has_serving_point(self) -> bool:
        return (
            self.lat is not None
            and self.lon is not None
            and self.location_confidence in _SERVING_CONFIDENCES
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class SpatialCandidate:
    """Candidate returned from a spatial catalog query."""

    entry: SpatialOfferEntry
    straight_line_km: float | None = None
    cached_route: HexRoute | None = None


class SpatialCatalog(Protocol):
    """Spatial and amenity candidate lookup interface."""

    def query_candidates(
        self,
        destination: DestinationPin | None,
        filters: SpatialFilters,
        *,
        dest_h3: str | None = None,
        primary_mode: TravelMode | None = None,
        limit: int = 250,
    ) -> tuple[SpatialCandidate, ...]: ...


def compute_surroundings_from_pois(
    lat: float, lon: float, pois: Sequence[PoiPoint]
) -> PropertySurroundings:
    """Compute ``PropertySurroundings`` distances in meters from a sequence of POIs."""
    nearest: dict[str, tuple[int, PoiPoint]] = {}
    food_within_300m = 0
    for poi in pois:
        dist_m = int(round(haversine_km(lat, lon, poi.lat, poi.lon) * 1000.0))
        cat = poi.category.strip().lower()
        if cat == 'food':
            if dist_m <= 300:
                food_within_300m += 1
            continue
        prev = nearest.get(cat)
        if prev is None or dist_m < prev[0]:
            nearest[cat] = (dist_m, poi)

    rail = nearest.get('rail')
    brt = nearest.get('brt')
    gym = nearest.get('gym')
    minimarket = nearest.get('minimarket')
    supermarket = nearest.get('supermarket')
    mall = nearest.get('mall')
    laundry = nearest.get('laundry')
    healthcare = nearest.get('healthcare')
    has_food_pois = any(p.category.strip().lower() == 'food' for p in pois)

    return PropertySurroundings(
        nearest_rail_stop_name=rail[1].name if rail else None,
        nearest_rail_network=rail[1].network if rail else None,
        nearest_rail_distance_m=rail[0] if rail else None,
        nearest_brt_stop_name=brt[1].name if brt else None,
        nearest_brt_distance_m=brt[0] if brt else None,
        nearest_gym_name=gym[1].name if gym else None,
        nearest_gym_m=gym[0] if gym else None,
        nearest_minimarket_m=minimarket[0] if minimarket else None,
        nearest_supermarket_m=supermarket[0] if supermarket else None,
        nearest_mall_name=mall[1].name if mall else None,
        nearest_mall_m=mall[0] if mall else None,
        nearest_laundry_m=laundry[0] if laundry else None,
        nearest_healthcare_m=healthcare[0] if healthcare else None,
        food_places_within_300m=food_within_300m if has_food_pois else None,
    )


def _infer_confidence(location: Location | None) -> LocationConfidence:
    if location is None or location.lat is None or location.lon is None:
        return LocationConfidence.MALFORMED_OR_MISSING
    if location.precision in (CoordinatePrecision.PROPERTY, CoordinatePrecision.ADDRESS):
        return LocationConfidence.VERIFIED_POINT
    if location.precision == CoordinatePrecision.AREA:
        return LocationConfidence.DISTRICT_CENTROID_ONLY
    return LocationConfidence.MALFORMED_OR_MISSING


def _infer_gender_policy(bundle: OfferBundle) -> str | None:
    label = (bundle.room_type.room_label if bundle.room_type else '').lower()
    for token in ('putri', 'putra', 'campur'):
        if token in label:
            return token
    return None


def _passes_filters(entry: SpatialOfferEntry, filters: SpatialFilters) -> bool:
    if filters.gender_policy:
        allowed_genders = {g.strip().lower() for g in filters.gender_policy}
        if entry.gender_policy is None or entry.gender_policy.strip().lower() not in allowed_genders:
            return False
    s = entry.surroundings
    if filters.max_rail_distance_m is not None:
        if s.nearest_rail_distance_m is None or s.nearest_rail_distance_m > filters.max_rail_distance_m:
            return False
    if filters.max_brt_distance_m is not None:
        if s.nearest_brt_distance_m is None or s.nearest_brt_distance_m > filters.max_brt_distance_m:
            return False
    if filters.max_gym_distance_m is not None:
        if s.nearest_gym_m is None or s.nearest_gym_m > filters.max_gym_distance_m:
            return False
    if filters.max_minimarket_distance_m is not None:
        if s.nearest_minimarket_m is None or s.nearest_minimarket_m > filters.max_minimarket_distance_m:
            return False
    if filters.max_mall_distance_m is not None:
        if s.nearest_mall_m is None or s.nearest_mall_m > filters.max_mall_distance_m:
            return False
    return True


class InMemorySpatialCatalog:
    """In-memory spatial catalog with PostGIS-equivalent radius, confidence, and amenity filtering."""

    def __init__(self, entries: Sequence[SpatialOfferEntry]):
        self._entries = tuple(entries)

    @property
    def entries(self) -> tuple[SpatialOfferEntry, ...]:
        return self._entries

    @classmethod
    def from_bundles(
        cls,
        bundles: Sequence[OfferBundle],
        *,
        surroundings_by_offer: Mapping[str, PropertySurroundings] | None = None,
        pois: Sequence[PoiPoint] | None = None,
        confidence_by_offer: Mapping[str, LocationConfidence] | None = None,
        kecamatan_by_offer: Mapping[str, str | None] | None = None,
        gender_by_offer: Mapping[str, str | None] | None = None,
    ) -> InMemorySpatialCatalog:
        entries: list[SpatialOfferEntry] = []
        for bundle in bundles:
            oid = bundle.offer_id
            loc = bundle.location
            lat = loc.lat if loc is not None else None
            lon = loc.lon if loc is not None else None
            confidence = (
                confidence_by_offer[oid]
                if confidence_by_offer and oid in confidence_by_offer
                else _infer_confidence(loc)
            )
            h3_cell = latlng_to_res9_cell(lat, lon) if lat is not None and lon is not None else None
            if surroundings_by_offer and oid in surroundings_by_offer:
                surroundings = surroundings_by_offer[oid]
            elif pois and lat is not None and lon is not None and confidence in _SERVING_CONFIDENCES:
                surroundings = compute_surroundings_from_pois(lat, lon, pois)
            else:
                surroundings = PropertySurroundings()
            kecamatan = (
                kecamatan_by_offer[oid]
                if kecamatan_by_offer and oid in kecamatan_by_offer
                else (bundle.property.area if bundle.property else None)
            )
            gender = (
                gender_by_offer[oid]
                if gender_by_offer and oid in gender_by_offer
                else _infer_gender_policy(bundle)
            )
            entries.append(
                SpatialOfferEntry(
                    offer_id=oid,
                    lat=lat,
                    lon=lon,
                    h3_res9_index=h3_cell,
                    location_confidence=confidence,
                    kecamatan_name=kecamatan,
                    gender_policy=gender,
                    surroundings=surroundings,
                    bundle=bundle,
                )
            )
        return cls(entries)

    def query_candidates(
        self,
        destination: DestinationPin | None,
        filters: SpatialFilters,
        *,
        dest_h3: str | None = None,
        primary_mode: TravelMode | None = None,
        limit: int = 250,
    ) -> tuple[SpatialCandidate, ...]:
        del dest_h3, primary_mode
        allowed_districts = {d.strip().lower() for d in filters.include_unpinned_in_districts}
        matches: list[SpatialCandidate] = []
        for entry in self._entries:
            if not _passes_filters(entry, filters):
                continue
            if destination is not None:
                if entry.has_serving_point:
                    assert entry.lat is not None and entry.lon is not None
                    exact_km = haversine_km(entry.lat, entry.lon, destination.lat, destination.lon)
                    if exact_km * 1000.0 > filters.max_search_radius_m:
                        continue
                    matches.append(
                        SpatialCandidate(entry=entry, straight_line_km=round(exact_km, 2))
                    )
                else:
                    kec = entry.kecamatan_name.strip().lower() if entry.kecamatan_name else ''
                    if kec and kec in allowed_districts:
                        matches.append(SpatialCandidate(entry=entry, straight_line_km=None))
            else:
                if allowed_districts:
                    kec = entry.kecamatan_name.strip().lower() if entry.kecamatan_name else ''
                    if not kec or kec not in allowed_districts:
                        continue
                matches.append(SpatialCandidate(entry=entry, straight_line_km=None))

        if destination is not None:
            matches.sort(
                key=lambda c: (
                    c.straight_line_km is None,
                    c.straight_line_km if c.straight_line_km is not None else float('inf'),
                    c.entry.offer_id,
                )
            )
        else:
            matches.sort(key=lambda c: c.entry.offer_id)
        return tuple(matches[:limit])


def _row_to_mapping(row: Any, columns: Sequence[str] | None) -> Mapping[str, Any]:
    if isinstance(row, Mapping):
        return row
    if columns is None:
        raise ValueError('Cursor description is required to hydrate tuple rows')
    return dict(zip(columns, row))


def _opt_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _opt_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text.strip() else None


class PostGISSpatialCatalog:
    """PostGIS spatial serving catalog executing LLD 03 Section 8 SQL over any PEP-249 connection."""

    def __init__(self, conn: Any):
        self._conn = conn

    def build_query(
        self,
        destination: DestinationPin | None,
        filters: SpatialFilters,
        *,
        dest_h3: str | None = None,
        primary_mode: TravelMode | None = None,
        limit: int = 250,
    ) -> tuple[str, dict[str, Any]]:
        """Return ``(sql, params)`` for the PostGIS candidate query."""
        common: dict[str, Any] = {
            'gender_filter': list(filters.gender_policy) if filters.gender_policy else None,
            'max_rail_m': filters.max_rail_distance_m,
            'max_brt_m': filters.max_brt_distance_m,
            'max_gym_m': filters.max_gym_distance_m,
            'max_minimarket_m': filters.max_minimarket_distance_m,
            'max_mall_m': filters.max_mall_distance_m,
            'limit': int(limit),
        }
        if destination is None:
            params = {
                **common,
                'district_filter': (
                    list(filters.include_unpinned_in_districts)
                    if filters.include_unpinned_in_districts
                    else None
                ),
            }
            return POSTGIS_NO_DESTINATION_QUERY, params

        resolved_dest_h3 = dest_h3 or latlng_to_res9_cell(destination.lat, destination.lon)
        resolved_mode = (primary_mode or destination.modes[0]).value
        params = {
            **common,
            'office_lon': destination.lon,
            'office_lat': destination.lat,
            'dest_h3': resolved_dest_h3,
            'primary_mode': resolved_mode,
            'max_search_radius_m': filters.max_search_radius_m,
            'include_unpinned_districts': list(filters.include_unpinned_in_districts),
        }
        return POSTGIS_CANDIDATE_QUERY, params

    def query_candidates(
        self,
        destination: DestinationPin | None,
        filters: SpatialFilters,
        *,
        dest_h3: str | None = None,
        primary_mode: TravelMode | None = None,
        limit: int = 250,
    ) -> tuple[SpatialCandidate, ...]:
        sql, params = self.build_query(
            destination,
            filters,
            dest_h3=dest_h3,
            primary_mode=primary_mode,
            limit=limit,
        )
        cur = self._conn.cursor()
        try:
            cur.execute(sql, params)
            rows = cur.fetchall()
            columns = [desc[0] for desc in cur.description] if getattr(cur, 'description', None) else None
        finally:
            if hasattr(cur, 'close'):
                cur.close()

        resolved_dest_h3 = params.get('dest_h3')
        resolved_mode = TravelMode(params['primary_mode']) if 'primary_mode' in params else None
        candidates: list[SpatialCandidate] = []
        for raw_row in rows:
            data = _row_to_mapping(raw_row, columns)
            raw_bundle = data['offer_bundle_base']
            bundle = (
                OfferBundle.from_json(raw_bundle)
                if isinstance(raw_bundle, str)
                else OfferBundle.from_dict(raw_bundle)
            )
            surroundings = PropertySurroundings(
                nearest_rail_stop_name=_opt_str(data.get('nearest_rail_stop_name')),
                nearest_rail_network=_opt_str(data.get('nearest_rail_network')),
                nearest_rail_distance_m=_opt_int(data.get('nearest_rail_distance_m')),
                nearest_brt_stop_name=_opt_str(data.get('nearest_brt_stop_name')),
                nearest_brt_distance_m=_opt_int(data.get('nearest_brt_distance_m')),
                nearest_gym_name=_opt_str(data.get('nearest_gym_name')),
                nearest_gym_m=_opt_int(data.get('nearest_gym_m')),
                nearest_minimarket_m=_opt_int(data.get('nearest_minimarket_m')),
                nearest_supermarket_m=_opt_int(data.get('nearest_supermarket_m')),
                nearest_mall_name=_opt_str(data.get('nearest_mall_name')),
                nearest_mall_m=_opt_int(data.get('nearest_mall_m')),
                nearest_laundry_m=_opt_int(data.get('nearest_laundry_m')),
                nearest_healthcare_m=_opt_int(data.get('nearest_healthcare_m')),
                food_places_within_300m=_opt_int(data.get('food_places_within_300m')),
            )
            h3_cell = _opt_str(data.get('h3_res9_index'))
            entry = SpatialOfferEntry(
                offer_id=str(data['offer_id']),
                lat=_opt_float(data.get('lat')),
                lon=_opt_float(data.get('lon')),
                h3_res9_index=h3_cell,
                location_confidence=LocationConfidence(data['location_confidence']),
                kecamatan_name=_opt_str(data.get('kecamatan_name'))
                or (bundle.property.area if bundle.property else None),
                gender_policy=_opt_str(data.get('gender_policy')) or _infer_gender_policy(bundle),
                surroundings=surroundings,
                bundle=bundle,
            )
            cached_route: HexRoute | None = None
            if (
                resolved_dest_h3 is not None
                and resolved_mode is not None
                and h3_cell is not None
                and data.get('outbound_minutes') is not None
                and data.get('return_minutes') is not None
                and data.get('road_distance_km') is not None
                and data.get('route_source') is not None
            ):
                cached_route = HexRoute(
                    origin_h3=h3_cell,
                    dest_h3=str(resolved_dest_h3),
                    mode=resolved_mode,
                    road_distance_km=float(data['road_distance_km']),
                    outbound_minutes=int(data['outbound_minutes']),
                    return_minutes=int(data['return_minutes']),
                    route_source=str(data['route_source']),
                )
            candidates.append(
                SpatialCandidate(
                    entry=entry,
                    straight_line_km=_opt_float(data.get('straight_line_km')),
                    cached_route=cached_route,
                )
            )
        return tuple(candidates)


@dataclass(frozen=True, slots=True, kw_only=True)
class RoutingTelemetry:
    """Observability counters for one spatial search request."""

    candidate_count: int
    routed_offer_count: int
    unique_origin_cells: int
    cache_hits: int
    cache_misses: int
    osrm_calls: int
    dest_h3: str | None
    elapsed_ms: float

    @property
    def cache_hit_rate(self) -> float:
        total = self.cache_hits + self.cache_misses
        return round(self.cache_hits / total, 4) if total > 0 else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            'candidate_count': self.candidate_count,
            'routed_offer_count': self.routed_offer_count,
            'unique_origin_cells': self.unique_origin_cells,
            'cache_hits': self.cache_hits,
            'cache_misses': self.cache_misses,
            'cache_hit_rate': self.cache_hit_rate,
            'osrm_calls': self.osrm_calls,
            'dest_h3': self.dest_h3,
            'elapsed_ms': round(self.elapsed_ms, 2),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class SpatialSearchResult:
    """Combined decision ranking, map GeoJSON pins, surroundings, and cache telemetry."""

    comparison: ComparisonResult
    destination: DestinationPin | None
    spatial_filters: SpatialFilters
    pins: dict[str, dict[str, Any]]
    geojson: dict[str, Any]
    telemetry: RoutingTelemetry

    def to_dict(self) -> dict[str, Any]:
        return {
            'destination': self.destination.to_dict() if self.destination else None,
            'spatial_filters': self.spatial_filters.to_dict(),
            'comparison': self.comparison.to_dict(),
            'pins': self.pins,
            'geojson': self.geojson,
            'telemetry': self.telemetry.to_dict(),
        }


def _all_assessments(result: ComparisonResult) -> dict[str, Assessment]:
    by_id: dict[str, Assessment] = {}
    for group in (result.eligible, result.unranked, result.review, result.excluded):
        for item in group:
            by_id[item.offer_id] = item
    return by_id


class SpatialSearchService:
    """Orchestrates spatial filtering, H3 batch routing/caching, and ``compare_offers``."""

    def __init__(
        self,
        catalog: SpatialCatalog,
        *,
        route_cache: HexRouteCache | None = None,
        osrm_client: OsrmTableClient | None = None,
        now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.catalog = catalog
        self.route_cache: HexRouteCache = route_cache if route_cache is not None else InMemoryHexRouteCache()
        self.osrm_client: OsrmTableClient = osrm_client if osrm_client is not None else OsrmTableClient()
        self._now_fn = now_fn

    def search(
        self,
        destination: DestinationPin | None,
        filters: SpatialFilters,
        scenario: Scenario,
        *,
        limit: int = 250,
    ) -> SpatialSearchResult:
        started = perf_counter()
        now = self._now_fn()
        if now.utcoffset() is None:
            now = now.replace(tzinfo=timezone.utc)

        dest_h3 = (
            latlng_to_res9_cell(destination.lat, destination.lon)
            if destination is not None
            else None
        )
        candidates = self.catalog.query_candidates(
            destination,
            filters,
            dest_h3=dest_h3,
            primary_mode=scenario.mode,
            limit=limit,
        )

        cache_hits = 0
        cache_misses = 0
        osrm_calls = 0
        unique_origin_cells: set[str] = set()
        routed_offer_count = 0

        if destination is not None:
            assert dest_h3 is not None
            modes = tuple(dict.fromkeys((scenario.mode, *destination.modes)))
            resolved_routes: dict[tuple[str, str, TravelMode], HexRoute] = {}
            origin_cell_by_offer: dict[str, str] = {}

            for cand in candidates:
                entry = cand.entry
                if not entry.has_serving_point:
                    continue
                assert entry.lat is not None and entry.lon is not None
                origin_h3 = entry.h3_res9_index or latlng_to_res9_cell(entry.lat, entry.lon)
                origin_cell_by_offer[entry.offer_id] = origin_h3
                unique_origin_cells.add(origin_h3)
                if cand.cached_route is not None and cand.cached_route.cache_key not in resolved_routes:
                    resolved_routes[cand.cached_route.cache_key] = cand.cached_route

            sql_hit_keys = set(resolved_routes.keys())
            needed_keys = list(
                dict.fromkeys(
                    (origin_h3, dest_h3, mode)
                    for origin_h3 in unique_origin_cells
                    for mode in modes
                )
            )
            cache_hits += sum(1 for k in needed_keys if k in sql_hit_keys)
            keys_to_lookup = [k for k in needed_keys if k not in resolved_routes]
            if keys_to_lookup:
                from_cache = self.route_cache.get_many(keys_to_lookup)
                resolved_routes.update(from_cache)
                cache_hits += len(from_cache)

            missing_by_mode: dict[TravelMode, list[str]] = {}
            for origin_h3, _dest, mode in needed_keys:
                if (origin_h3, dest_h3, mode) not in resolved_routes:
                    missing_by_mode.setdefault(mode, []).append(origin_h3)
                    cache_misses += 1

            newly_computed: list[HexRoute] = []
            for mode, missing_origins in missing_by_mode.items():
                osrm_calls += 1
                computed = self.osrm_client.table_to_destination(
                    missing_origins,
                    dest_h3,
                    (destination.lat, destination.lon),
                    mode,
                )
                for route in computed:
                    resolved_routes[route.cache_key] = route
                    newly_computed.append(route)
            if newly_computed:
                self.route_cache.put_many(newly_computed)

            prepared_bundles: list[OfferBundle] = []
            for cand in candidates:
                entry = cand.entry
                origin_h3 = origin_cell_by_offer.get(entry.offer_id)
                if origin_h3 is None:
                    # Unpinned / district_mismatch offer: never fabricate a road route.
                    prepared_bundles.append(entry.bundle)
                    continue
                offer_routes = {
                    mode: resolved_routes[(origin_h3, dest_h3, mode)]
                    for mode in modes
                    if (origin_h3, dest_h3, mode) in resolved_routes
                }
                prepared_bundles.append(
                    attach_office_routes(
                        entry.bundle,
                        destination,
                        offer_routes,
                        retrieved_at=now,
                        straight_line_km=cand.straight_line_km,
                        destination_id=USER_OFFICE_DESTINATION_ID,
                    )
                )
                routed_offer_count += 1

            effective_scenario = replace(
                scenario,
                destination=Destination(
                    destination_id=USER_OFFICE_DESTINATION_ID,
                    label=destination.label,
                    location=Location(
                        location_id='loc-user-office',
                        lat=destination.lat,
                        lon=destination.lon,
                        precision=CoordinatePrecision.PROPERTY,
                        source='user_pin',
                    ),
                ),
            )
        else:
            prepared_bundles = [cand.entry.bundle for cand in candidates]
            effective_scenario = replace(
                scenario,
                office_days_per_month=0,
                office_days_by_month=None,
                max_roundtrip_minutes=None,
            )

        comparison = compare_offers(prepared_bundles, effective_scenario)
        assessments_by_id = _all_assessments(comparison)

        pins: dict[str, dict[str, Any]] = {}
        features: list[dict[str, Any]] = []
        for cand in candidates:
            entry = cand.entry
            assessment = assessments_by_id.get(entry.offer_id)
            prop_name = entry.bundle.property.display_name if entry.bundle.property else entry.offer_id
            pin_meta = {
                'offer_id': entry.offer_id,
                'property_name': prop_name,
                'lat': entry.lat if entry.has_serving_point else None,
                'lon': entry.lon if entry.has_serving_point else None,
                'h3_res9_index': entry.h3_res9_index if entry.has_serving_point else None,
                'location_confidence': entry.location_confidence.value,
                'kecamatan_name': entry.kecamatan_name,
                'gender_policy': entry.gender_policy,
                'straight_line_km': cand.straight_line_km,
                'surroundings': entry.surroundings.to_dict(),
                'status': assessment.status.value if assessment else None,
                'recurring_idr': assessment.recurring_idr if assessment else None,
                'horizon_average_idr': assessment.horizon_average_idr if assessment else None,
                'roundtrip_minutes': assessment.commute.roundtrip_minutes if assessment else None,
            }
            pins[entry.offer_id] = pin_meta
            geometry = (
                {'type': 'Point', 'coordinates': [entry.lon, entry.lat]}
                if entry.has_serving_point and entry.lat is not None and entry.lon is not None
                else None
            )
            features.append(
                {
                    'type': 'Feature',
                    'id': entry.offer_id,
                    'geometry': geometry,
                    'properties': pin_meta,
                }
            )

        telemetry = RoutingTelemetry(
            candidate_count=len(candidates),
            routed_offer_count=routed_offer_count,
            unique_origin_cells=len(unique_origin_cells),
            cache_hits=cache_hits,
            cache_misses=cache_misses,
            osrm_calls=osrm_calls,
            dest_h3=dest_h3,
            elapsed_ms=(perf_counter() - started) * 1000.0,
        )
        return SpatialSearchResult(
            comparison=comparison,
            destination=destination,
            spatial_filters=filters,
            pins=pins,
            geojson={'type': 'FeatureCollection', 'features': features},
            telemetry=telemetry,
        )


async def _read_json_object(request: Request, allowed_keys: Sequence[str]) -> dict[str, Any]:
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_SEARCH_JSON_BYTES:
            raise ApiError(413, 'too_large')
    try:
        text = bytes(raw).decode('utf-8')
    except UnicodeDecodeError:
        raise ApiError(422, 'invalid_request', [FieldError('body', 'invalid_encoding', 'must be UTF-8')]) from None
    if not text.strip():
        raise ApiError(422, 'invalid_request', [FieldError('body', 'required', 'request body is required')])
    data = parse_json(text)
    if not isinstance(data, dict):
        raise ApiError(422, 'invalid_request', [FieldError('body', 'invalid_type', 'must be a JSON object')])
    unknown = [FieldError(key, 'unknown_field', 'is not accepted') for key in data if key not in allowed_keys]
    if unknown:
        raise ApiError(422, 'invalid_request', unknown)
    return data


def _build_scenario(
    raw_scenario: Any,
    destination: DestinationPin | None,
    *,
    as_of: datetime,
    default_data_kind: DataKind,
) -> Scenario:
    if not isinstance(raw_scenario, Mapping):
        raise ContractError([FieldError('scenario', 'invalid_type', 'must be an object')])
    merged: dict[str, Any] = dict(raw_scenario)
    merged.setdefault('contract_version', CONTRACT_VERSION)
    merged.setdefault('version', 1)
    merged.setdefault('data_kind', default_data_kind.value)
    merged.setdefault('as_of', as_of.isoformat())
    merged.setdefault('recurring_budget_idr', None)
    merged.setdefault('move_in_limit_idr', None)
    merged.setdefault('max_roundtrip_minutes', None)
    if 'destination' not in merged:
        if destination is not None:
            merged['destination'] = {
                'destination_id': USER_OFFICE_DESTINATION_ID,
                'label': destination.label,
                'location': {
                    'location_id': 'loc-user-office',
                    'lat': destination.lat,
                    'lon': destination.lon,
                    'precision': CoordinatePrecision.PROPERTY.value,
                    'source': 'user_pin',
                },
            }
        else:
            merged['destination'] = {
                'destination_id': 'no-destination',
                'label': 'Tanpa tujuan tetap',
                'location': None,
            }
    if 'mode' not in merged:
        merged['mode'] = (
            destination.modes[0].value if destination is not None else TravelMode.RIDE_HAILING.value
        )
    if destination is None and 'office_days_per_month' not in merged:
        merged['office_days_per_month'] = 0
    try:
        return Scenario.from_dict(merged)
    except ContractError as exc:
        raise ContractError(exc.under('scenario')) from None


def create_spatial_router(
    service: SpatialSearchService,
    *,
    default_as_of: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    default_data_kind: DataKind = DataKind.REAL,
) -> APIRouter:
    """Create a FastAPI ``APIRouter`` exposing ``POST /api/search``."""
    spatial_router = APIRouter(prefix='/api')

    @spatial_router.post('/search')
    async def search_offers(request: Request) -> Any:
        try:
            payload = await _read_json_object(
                request, ('destination', 'spatial_filters', 'scenario', 'limit')
            )
            raw_dest = payload.get('destination')
            destination: DestinationPin | None = None
            if raw_dest is not None:
                try:
                    destination = DestinationPin.from_dict(raw_dest)
                except ContractError as exc:
                    raise ContractError(exc.under('destination')) from None

            raw_filters = payload.get('spatial_filters')
            if raw_filters is None:
                filters = SpatialFilters()
            else:
                try:
                    filters = SpatialFilters.from_dict(raw_filters)
                except ContractError as exc:
                    raise ContractError(exc.under('spatial_filters')) from None

            if 'scenario' not in payload or payload['scenario'] is None:
                raise ContractError([FieldError('scenario', 'required', 'is required')])

            now = default_as_of()
            if now.utcoffset() is None:
                now = now.replace(tzinfo=timezone.utc)
            scenario = _build_scenario(
                payload['scenario'],
                destination,
                as_of=now,
                default_data_kind=default_data_kind,
            )

            raw_limit = payload.get('limit', 250)
            if type(raw_limit) is not int or raw_limit < 1 or raw_limit > 500:
                raise ContractError(
                    [FieldError('limit', 'out_of_range', 'must be an integer between 1 and 500')]
                )

            result = service.search(destination, filters, scenario, limit=raw_limit)
            return result.to_dict()
        except ContractError as exc:
            return JSONResponse(body('invalid_request', exc.errors), status_code=422)
        except ApiError as exc:
            return JSONResponse(body(exc.code, exc.fields), status_code=exc.status)

    return spatial_router
