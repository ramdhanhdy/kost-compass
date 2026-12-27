"""H3 Resolution-9 cell indexing with a deterministic pure-Python hexagonal grid fallback.

When Uber ``h3`` is installed, uses native H3 Resolution-9 cells (~174.4 m edge length).
When ``h3`` is not installed, snaps coordinates onto a deterministic pointy-top axial
hexagonal grid with a 175 m edge length calibrated to Jakarta latitude (prefixed ``hex9:``),
so spatial caching and offline tests work identically without compiled extensions.
"""

from __future__ import annotations

import math

try:
    import h3 as _h3
except ImportError:  # pragma: no cover - tested via fallback directly
    _h3 = None

__all__ = [
    'HEX9_EDGE_METERS',
    'cell_to_latlng',
    'fallback_cell_to_latlng',
    'fallback_latlng_to_res9_cell',
    'latlng_to_res9_cell',
    'using_native_h3',
]

_EARTH_RADIUS_M = 6_371_008.8
_JAKARTA_REF_LAT_DEG = -6.2
_COS_REF_LAT = math.cos(math.radians(_JAKARTA_REF_LAT_DEG))
HEX9_EDGE_METERS = 175.0
_SQRT3 = math.sqrt(3.0)
_FALLBACK_PREFIX = 'hex9:'


def using_native_h3() -> bool:
    """Return True when the native ``h3`` library is available."""
    return _h3 is not None


def _validate_latlng(lat: float, lon: float) -> tuple[float, float]:
    for value, limit, name in ((lat, 90.0, 'lat'), (lon, 180.0, 'lon')):
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > limit:
            raise ValueError(f'{name} must be a finite numeric degree within [-{int(limit)}, {int(limit)}]')
    return float(lat), float(lon)


def _cube_round(q_f: float, r_f: float) -> tuple[int, int]:
    s_f = -q_f - r_f
    rq, rr, rs = round(q_f), round(r_f), round(s_f)
    dq, dr, ds = abs(rq - q_f), abs(rr - r_f), abs(rs - s_f)
    if dq > dr and dq > ds:
        rq = -rr - rs
    elif dr > ds:
        rr = -rq - rs
    return int(rq), int(rr)


def fallback_latlng_to_res9_cell(lat: float, lon: float) -> str:
    """Snap ``(lat, lon)`` onto a deterministic ~175 m pointy-top axial hexagonal grid."""
    lat_f, lon_f = _validate_latlng(lat, lon)
    x = math.radians(lon_f) * _EARTH_RADIUS_M * _COS_REF_LAT
    y = math.radians(lat_f) * _EARTH_RADIUS_M
    q_f = (_SQRT3 / 3.0 * x - (1.0 / 3.0) * y) / HEX9_EDGE_METERS
    r_f = ((2.0 / 3.0) * y) / HEX9_EDGE_METERS
    q, r = _cube_round(q_f, r_f)
    return f'{_FALLBACK_PREFIX}{q}:{r}'


def fallback_cell_to_latlng(cell: str) -> tuple[float, float]:
    """Invert a ``hex9:<q>:<r>`` fallback cell identifier to its ``(lat, lon)`` centroid."""
    if not isinstance(cell, str) or not cell.startswith(_FALLBACK_PREFIX):
        raise ValueError(f'Not a fallback hex9 cell: {cell!r}')
    body = cell[len(_FALLBACK_PREFIX):]
    parts = body.split(':')
    if len(parts) != 2:
        raise ValueError(f'Malformed fallback hex9 cell: {cell!r}')
    try:
        q, r = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError(f'Malformed fallback hex9 coordinates: {cell!r}') from exc
    x = HEX9_EDGE_METERS * (_SQRT3 * q + (_SQRT3 / 2.0) * r)
    y = HEX9_EDGE_METERS * (1.5 * r)
    lat = max(-90.0, min(90.0, math.degrees(y / _EARTH_RADIUS_M)))
    lon = max(-180.0, min(180.0, math.degrees(x / (_EARTH_RADIUS_M * _COS_REF_LAT))))
    return lat, lon


def latlng_to_res9_cell(lat: float, lon: float) -> str:
    """Return the H3 Resolution-9 cell ID for ``(lat, lon)`` (or ``hex9:`` fallback)."""
    lat_f, lon_f = _validate_latlng(lat, lon)
    if _h3 is not None:
        if hasattr(_h3, 'latlng_to_cell'):
            return str(_h3.latlng_to_cell(lat_f, lon_f, 9))
        return str(_h3.geo_to_h3(lat_f, lon_f, 9))  # h3 v3 compatibility
    return fallback_latlng_to_res9_cell(lat_f, lon_f)


def cell_to_latlng(cell: str) -> tuple[float, float]:
    """Return the ``(lat, lon)`` centroid of an H3 Resolution-9 cell (or ``hex9:`` fallback)."""
    if isinstance(cell, str) and cell.startswith(_FALLBACK_PREFIX):
        return fallback_cell_to_latlng(cell)
    if _h3 is not None:
        if hasattr(_h3, 'cell_to_latlng'):
            lat, lon = _h3.cell_to_latlng(cell)
            return float(lat), float(lon)
        lat, lon = _h3.h3_to_geo(cell)
        return float(lat), float(lon)
    raise ValueError(f'Cannot decode native H3 cell without h3 installed: {cell!r}')
