"""H3-cached OSRM matrix routing, geodesic fallback, fare estimation, and Route attachment."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
from math import ceil
from typing import Any, Protocol
from urllib.request import Request, urlopen

from ..contracts.enums import RouteQuality, TravelMode
from ..contracts.offers import OfferBundle, Route
from ..contracts.spatial import DestinationPin
from ..geo import haversine_km
from .h3_cells import cell_to_latlng

__all__ = [
    'DEFAULT_CONGESTION_MULTIPLIERS',
    'FALLBACK_ROUTE_SOURCE',
    'HexRoute',
    'HexRouteCache',
    'InMemoryHexRouteCache',
    'OsrmTableClient',
    'PostgresHexRouteCache',
    'attach_office_routes',
    'estimate_leg_fare_idr',
    'geodesic_fallback_route',
]

FALLBACK_ROUTE_SOURCE = 'geodesic-1.3x-fallback'
ROAD_CIRCUITY_FACTOR = 1.3
FALLBACK_FIXED_MINUTES = 5
FALLBACK_MINUTES_PER_KM = 3

# Peak-hour congestion multipliers applied to free-flow OSM road durations (LLD 03 Section 9).
DEFAULT_CONGESTION_MULTIPLIERS: dict[TravelMode, float] = {
    TravelMode.MOTORCYCLE: 1.35,
    TravelMode.RIDE_HAILING: 1.75,
    TravelMode.CAR: 1.75,
    TravelMode.TRANSIT: 1.40,
    TravelMode.BICYCLE: 1.15,
    TravelMode.WALK: 1.00,
    TravelMode.MIXED: 1.45,
}

_OSRM_PROFILES: dict[TravelMode, str] = {
    TravelMode.RIDE_HAILING: 'driving',
    TravelMode.MOTORCYCLE: 'driving',
    TravelMode.CAR: 'driving',
    TravelMode.TRANSIT: 'driving',
    TravelMode.MIXED: 'driving',
    TravelMode.BICYCLE: 'cycling',
    TravelMode.WALK: 'foot',
}


@dataclass(frozen=True, slots=True)
class HexRoute:
    """Cached road distance and rush-hour travel times between two H3 Resolution-9 cells."""

    origin_h3: str
    dest_h3: str
    mode: TravelMode
    road_distance_km: float
    outbound_minutes: int
    return_minutes: int
    route_source: str

    def __post_init__(self) -> None:
        if not isinstance(self.mode, TravelMode):
            object.__setattr__(self, 'mode', TravelMode(self.mode))
        object.__setattr__(self, 'road_distance_km', round(float(self.road_distance_km), 2))
        object.__setattr__(self, 'outbound_minutes', int(self.outbound_minutes))
        object.__setattr__(self, 'return_minutes', int(self.return_minutes))

    @property
    def cache_key(self) -> tuple[str, str, TravelMode]:
        return (self.origin_h3, self.dest_h3, self.mode)


class HexRouteCache(Protocol):
    """Batch read/write interface over H3 cell-pair routes."""

    def get_many(
        self, keys: Sequence[tuple[str, str, TravelMode]]
    ) -> dict[tuple[str, str, TravelMode], HexRoute]: ...

    def put_many(self, routes: Sequence[HexRoute]) -> None: ...


class InMemoryHexRouteCache:
    """Process-local dictionary cache for H3 route pairs."""

    def __init__(self, initial: Sequence[HexRoute] = ()):
        self._store: dict[tuple[str, str, TravelMode], HexRoute] = {
            r.cache_key: r for r in initial
        }

    def __len__(self) -> int:
        return len(self._store)

    def get_many(
        self, keys: Sequence[tuple[str, str, TravelMode]]
    ) -> dict[tuple[str, str, TravelMode], HexRoute]:
        found: dict[tuple[str, str, TravelMode], HexRoute] = {}
        for origin_h3, dest_h3, mode in keys:
            key = (origin_h3, dest_h3, TravelMode(mode))
            if key in self._store:
                found[key] = self._store[key]
        return found

    def put_many(self, routes: Sequence[HexRoute]) -> None:
        for route in routes:
            self._store[route.cache_key] = route


class PostgresHexRouteCache:
    """PostgreSQL ``cache.hex_routes`` adapter over any PEP-249 DB-API connection."""

    UPSERT_SQL = (
        'INSERT INTO cache.hex_routes '
        '(origin_h3, dest_h3, mode, road_distance_km, outbound_minutes, return_minutes, route_source, computed_at) '
        'VALUES (%s, %s, %s, %s, %s, %s, %s, NOW()) '
        'ON CONFLICT (origin_h3, dest_h3, mode) DO UPDATE SET '
        'road_distance_km = EXCLUDED.road_distance_km, '
        'outbound_minutes = EXCLUDED.outbound_minutes, '
        'return_minutes = EXCLUDED.return_minutes, '
        'route_source = EXCLUDED.route_source, '
        'computed_at = NOW()'
    )

    def __init__(self, conn: Any, *, auto_commit: bool = True):
        self._conn = conn
        self._auto_commit = auto_commit

    def get_many(
        self, keys: Sequence[tuple[str, str, TravelMode]]
    ) -> dict[tuple[str, str, TravelMode], HexRoute]:
        if not keys:
            return {}
        unique_keys = list(dict.fromkeys((o, d, TravelMode(m)) for o, d, m in keys))
        placeholders = ', '.join('(%s, %s, %s)' for _ in unique_keys)
        sql = (
            'SELECT origin_h3, dest_h3, mode, road_distance_km, outbound_minutes, '
            'return_minutes, route_source '
            f'FROM cache.hex_routes WHERE (origin_h3, dest_h3, mode) IN ({placeholders})'
        )
        params: list[Any] = []
        for origin_h3, dest_h3, mode in unique_keys:
            params.extend((origin_h3, dest_h3, mode.value))
        cur = self._conn.cursor()
        try:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
        finally:
            if hasattr(cur, 'close'):
                cur.close()
        found: dict[tuple[str, str, TravelMode], HexRoute] = {}
        for row in rows:
            route = HexRoute(
                origin_h3=str(row[0]),
                dest_h3=str(row[1]),
                mode=TravelMode(row[2]),
                road_distance_km=float(row[3]),
                outbound_minutes=int(row[4]),
                return_minutes=int(row[5]),
                route_source=str(row[6]),
            )
            found[route.cache_key] = route
        return found

    def put_many(self, routes: Sequence[HexRoute]) -> None:
        if not routes:
            return
        rows = [
            (
                r.origin_h3,
                r.dest_h3,
                r.mode.value,
                round(float(r.road_distance_km), 2),
                int(r.outbound_minutes),
                int(r.return_minutes),
                r.route_source,
            )
            for r in routes
        ]
        cur = self._conn.cursor()
        try:
            if hasattr(cur, 'executemany'):
                cur.executemany(self.UPSERT_SQL, rows)
            else:
                for params in rows:
                    cur.execute(self.UPSERT_SQL, params)
            if self._auto_commit and hasattr(self._conn, 'commit'):
                self._conn.commit()
        finally:
            if hasattr(cur, 'close'):
                cur.close()


def geodesic_fallback_route(
    origin_h3: str,
    dest_h3: str,
    mode: TravelMode,
    *,
    origin_latlon: tuple[float, float] | None = None,
    dest_latlon: tuple[float, float] | None = None,
) -> HexRoute:
    """Offline Tier-B estimate: ``1.3x`` geodesic road distance and ``ceil(5 + km * 3)`` minutes."""
    orig_lat, orig_lon = origin_latlon if origin_latlon is not None else cell_to_latlng(origin_h3)
    dest_lat, dest_lon = dest_latlon if dest_latlon is not None else cell_to_latlng(dest_h3)
    straight_km = haversine_km(orig_lat, orig_lon, dest_lat, dest_lon)
    road_km = round(straight_km * ROAD_CIRCUITY_FACTOR, 2)
    minutes = ceil(FALLBACK_FIXED_MINUTES + road_km * FALLBACK_MINUTES_PER_KM)
    return HexRoute(
        origin_h3=origin_h3,
        dest_h3=dest_h3,
        mode=TravelMode(mode),
        road_distance_km=road_km,
        outbound_minutes=minutes,
        return_minutes=minutes,
        route_source=FALLBACK_ROUTE_SOURCE,
    )


def _default_http_get_json(url: str, timeout_s: float) -> Mapping[str, Any]:
    req = Request(url, headers={'Accept': 'application/json'})
    with urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - configured local OSRM endpoint
        payload = json.loads(resp.read().decode('utf-8'))
    if not isinstance(payload, Mapping):
        raise ValueError('OSRM response must be a JSON object')
    return payload


class OsrmTableClient:
    """Batch OSRM ``/table/v1/`` matrix client with rush-hour scaling and offline fallback."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        send: Callable[[str], Mapping[str, Any]] | None = None,
        timeout_s: float = 2.0,
        route_source: str = 'osrm-id-v1',
        congestion_multipliers: Mapping[TravelMode, float] | None = None,
    ):
        self.base_url = base_url.rstrip('/') if base_url else None
        self._send = send
        self.timeout_s = timeout_s
        self.route_source = route_source
        self.congestion_multipliers: dict[TravelMode, float] = dict(DEFAULT_CONGESTION_MULTIPLIERS)
        if congestion_multipliers:
            for k, v in congestion_multipliers.items():
                self.congestion_multipliers[TravelMode(k)] = float(v)

    @property
    def enabled(self) -> bool:
        return self._send is not None or self.base_url is not None

    def build_table_url(
        self,
        origin_latlons: Sequence[tuple[float, float]],
        dest_latlon: tuple[float, float],
        mode: TravelMode,
    ) -> str:
        """Build an OSRM ``/table/v1/{profile}/...`` URL for ``N`` origins to ``1`` destination."""
        profile = _OSRM_PROFILES.get(TravelMode(mode), 'driving')
        coords = ';'.join(
            f'{lon:.6f},{lat:.6f}' for lat, lon in (*origin_latlons, dest_latlon)
        )
        sources = ';'.join(str(i) for i in range(len(origin_latlons)))
        dest_idx = len(origin_latlons)
        base = self.base_url or 'http://osrm.local'
        return (
            f'{base}/table/v1/{profile}/{coords}'
            f'?sources={sources}&destinations={dest_idx}&annotations=duration,distance'
        )

    def table_to_destination(
        self,
        origin_cells: Sequence[str],
        dest_h3: str,
        dest_latlon: tuple[float, float],
        mode: TravelMode,
    ) -> list[HexRoute]:
        """Resolve a batch of uncached H3 origin cells to a destination pin for one travel mode."""
        mode = TravelMode(mode)
        unique_origins = list(dict.fromkeys(origin_cells))
        if not unique_origins:
            return []
        origin_latlons = [cell_to_latlng(cell) for cell in unique_origins]
        if not self.enabled:
            return [
                geodesic_fallback_route(
                    cell,
                    dest_h3,
                    mode,
                    origin_latlon=orig_ll,
                    dest_latlon=dest_latlon,
                )
                for cell, orig_ll in zip(unique_origins, origin_latlons)
            ]

        url = self.build_table_url(origin_latlons, dest_latlon, mode)
        try:
            if self._send is not None:
                payload = self._send(url)
            else:
                payload = _default_http_get_json(url, self.timeout_s)
            if payload.get('code') not in (None, 'Ok'):
                raise ValueError(f"OSRM error code: {payload.get('code')!r}")
            durations = payload.get('durations')
            distances = payload.get('distances')
            if not isinstance(durations, Sequence) or not isinstance(distances, Sequence):
                raise ValueError('OSRM response missing durations or distances matrix')
        except Exception:
            return [
                geodesic_fallback_route(
                    cell,
                    dest_h3,
                    mode,
                    origin_latlon=orig_ll,
                    dest_latlon=dest_latlon,
                )
                for cell, orig_ll in zip(unique_origins, origin_latlons)
            ]

        multiplier = self.congestion_multipliers.get(mode, 1.0)
        n = len(unique_origins)
        results: list[HexRoute] = []
        for idx, (cell, orig_ll) in enumerate(zip(unique_origins, origin_latlons)):
            try:
                dur_row = durations[idx]
                dist_row = distances[idx]
                # Support both N x 1 (sources -> destination) and (N+1) x (N+1) matrices.
                col = n if len(dur_row) > 1 and n < len(dur_row) else 0
                out_sec = dur_row[col]
                dist_m = dist_row[col]
                if out_sec is None or dist_m is None:
                    raise ValueError('Unroutable pair')
                if len(durations) > n and idx < len(durations[n]) and durations[n][idx] is not None:
                    ret_sec = durations[n][idx]
                else:
                    ret_sec = out_sec
                road_km = round(max(0.0, float(dist_m) / 1000.0), 2)
                out_min = max(1, ceil((float(out_sec) * multiplier) / 60.0))
                ret_min = max(1, ceil((float(ret_sec) * multiplier) / 60.0))
                results.append(
                    HexRoute(
                        origin_h3=cell,
                        dest_h3=dest_h3,
                        mode=mode,
                        road_distance_km=road_km,
                        outbound_minutes=out_min,
                        return_minutes=ret_min,
                        route_source=self.route_source,
                    )
                )
            except Exception:
                results.append(
                    geodesic_fallback_route(
                        cell,
                        dest_h3,
                        mode,
                        origin_latlon=orig_ll,
                        dest_latlon=dest_latlon,
                    )
                )
        return results


def _round_to_500(amount: float) -> int:
    return max(0, int(round(amount / 500.0) * 500))


def estimate_leg_fare_idr(road_distance_km: float, mode: TravelMode) -> int:
    """Estimate single-leg Jakarta commute cost in IDR from road distance and travel mode."""
    mode = TravelMode(mode)
    km = max(0.0, float(road_distance_km))
    if mode == TravelMode.RIDE_HAILING:
        # GoRide / GrabBike Jakarta floor + per-km bracket (aligned with ingest.listings).
        return _round_to_500(max(11_000.0, 2_700.0 * km))
    if mode == TravelMode.MOTORCYCLE:
        # Personal motorcycle: parking + fuel per km.
        return _round_to_500(2_500.0 + 250.0 * km)
    if mode == TravelMode.CAR:
        # Personal car: parking/toll base + fuel per km.
        return _round_to_500(15_000.0 + 2_200.0 * km)
    if mode == TravelMode.TRANSIT:
        # TransJakarta / KRL / MRT graduated fare estimate.
        if km <= 5.0:
            return 3_500
        return min(14_000, _round_to_500(3_500.0 + int(km // 3.0) * 1_500.0))
    if mode == TravelMode.MIXED:
        return _round_to_500(max(8_000.0, 1_500.0 * km))
    # WALK and BICYCLE have zero direct fare.
    return 0


def attach_office_routes(
    bundle: OfferBundle,
    destination: DestinationPin,
    hex_routes: Mapping[TravelMode, HexRoute],
    retrieved_at: datetime,
    straight_line_km: float | None = None,
    *,
    destination_id: str = 'user-office',
) -> OfferBundle:
    """Build valid ``Route`` contract records for ``destination_id`` and attach them to ``bundle``."""
    if not hex_routes:
        return bundle
    if retrieved_at.utcoffset() is None:
        retrieved_at = retrieved_at.replace(tzinfo=timezone.utc)
    origin_ref = bundle.property.property_id if bundle.property else f'offer-{bundle.offer_id}'
    new_routes: list[Route] = []
    replaced_ids: set[str] = set()
    for raw_mode, hex_route in hex_routes.items():
        mode = TravelMode(raw_mode)
        route_id = f'{bundle.offer_id}-{destination_id}-{mode.value}'
        replaced_ids.add(route_id)
        leg_fare = estimate_leg_fare_idr(hex_route.road_distance_km, mode)
        is_fallback = 'fallback' in hex_route.route_source.lower()
        quality = RouteQuality.USER_ESTIMATE if is_fallback else RouteQuality.NETWORK_ESTIMATE
        cache_tag = f'h3-r9:{hex_route.origin_h3}->{hex_route.dest_h3}'
        if straight_line_km is not None:
            cache_tag = f'{cache_tag}:sl={straight_line_km:.2f}km'
        new_routes.append(
            Route(
                route_id=route_id,
                origin_ref=origin_ref,
                destination_id=destination_id,
                mode=mode,
                outbound_minutes=hex_route.outbound_minutes,
                return_minutes=hex_route.return_minutes,
                outbound_cost_idr=leg_fare,
                return_cost_idr=leg_fare,
                source=f'{hex_route.route_source} ({destination.label})',
                retrieved_at=retrieved_at,
                quality=quality,
                cache_version=cache_tag,
            )
        )
    kept = tuple(r for r in bundle.routes if r.route_id not in replaced_ids)
    return replace(bundle, routes=(*kept, *new_routes))
