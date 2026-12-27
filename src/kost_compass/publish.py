"""Write the checked offers as the one file the public app reads. The app never queries the warehouse."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .ingest.listings import DESTINATIONS

_OFFERS = """
SELECT canonical_property_id AS building, building_title AS name, room_variant_label AS label, gender_policy AS gender,
       COALESCE(kecamatan_name, advertised_area_raw) AS area, city_name AS city, lat, lon, photo_url,
       ordinary_rent_idr AS rent, electricity_treatment AS electricity, has_private_bathroom AS bath,
       advertised_availability AS state, nearest_rail_distance_m AS rail_m, nearest_brt_distance_m AS brt_m,
       canonical_url AS url
FROM marts.fct_active_offers WHERE billing_period = 'month'
  AND canonical_property_id IN (SELECT canonical_property_id FROM marts.fct_active_offers WHERE lat IS NOT NULL)
ORDER BY canonical_property_id, ordinary_rent_idr, offer_id
"""
_STATIONS = """
SELECT DISTINCT ON (stop_name, network) stop_name AS name, network AS kind, ST_Y(geom::geometry) AS lat, ST_X(geom::geometry) AS lon
FROM raw.transit_stops WHERE network <> 'transjakarta_brt' ORDER BY stop_name, network
"""
_AREAS = """
SELECT kecamatan_name AS name, city_name AS city, ST_Y(centroid::geometry) AS lat, ST_X(centroid::geometry) AS lon
FROM raw.admin_polygons WHERE kelurahan_name IS NULL AND kecamatan_name IN (SELECT kecamatan_name FROM marts.fct_active_offers)
ORDER BY kecamatan_name, city_name
"""


def card_photo(link: str | None) -> str | None:
    """The same photo at card size, from the resizer its own site runs."""
    if not link:
        return None
    if link.startswith('https://images.rukita.co/'):
        return link.partition('?')[0] + '?tr=w-256,h-256,fo-auto'
    if link.startswith('https://img.pinhome.id/'):
        return re.sub(r'/rs:fit:\d+:\d+/', '/rs:fill:256:256/', link)
    if link.startswith('https://media.coveliving.io/'):
        return re.sub(r'-medium(\.\w+)$', r'-small\1', link)
    return link


def _present(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if value is not None}


def _place(row: Mapping[str, Any]) -> dict[str, Any]:
    return dict(row) | {'lat': round(row['lat'], 5), 'lon': round(row['lon'], 5)}


def buildings(offers: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Rooms grouped by building, only where the map can show it. A missing key means the ads do not say."""
    found: dict[str, dict[str, Any]] = {}
    for offer in offers:
        building = found.setdefault(offer['building'], {
            'id': offer['building'], 'name': offer['name'] or 'Kost', 'area': offer['area'], 'city': offer['city'],
            'url': offer['url'], 'rooms': []})
        if 'lat' not in building and offer['lat'] is not None:
            building |= _present({'lat': round(offer['lat'], 5), 'lon': round(offer['lon'], 5), 'area': offer['area'],
                                  'city': offer['city'], 'rail_m': offer['rail_m'], 'brt_m': offer['brt_m']})
            found[offer['building']] = building
        if photo := card_photo(offer['photo_url']):
            building.setdefault('photo', photo)
        building['rooms'].append(_present({
            'name': offer['label'], 'gender': offer['gender'], 'rent': offer['rent'], 'bath': offer['bath'],
            'electricity': {'included': True, 'separate': False}.get(offer['electricity']), 'state': offer['state'],
            'url': offer['url'] if offer['url'] != building['url'] else None}))
    return [_present(building) for building in found.values() if 'lat' in building]


def publish(conn: Any, target: Path) -> dict[str, int]:
    def rows(sql: str) -> list[dict[str, Any]]:
        cursor = conn.execute(sql)
        names = [column.name for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]

    data = {
        'at': f'{datetime.now(timezone.utc):%Y-%m-%d}',
        'buildings': buildings(rows(_OFFERS)),
        'places': [{'name': name, 'lat': lat, 'lon': lon} for name, lat, lon in DESTINATIONS.values()],
        'stations': [_place(row) for row in rows(_STATIONS)],
        'areas': [_place(row) for row in rows(_AREAS)],
    }
    if not data['buildings']:
        raise ValueError('nothing to publish; the previous file is kept')
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_suffix('.tmp')
    draft.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':'), default=float), encoding='utf-8', newline='\n')
    draft.replace(target)  # a reader never sees half a file
    return {'buildings': len(data['buildings']), 'rooms': sum(len(b['rooms']) for b in data['buildings']),
            'photos': sum('photo' in b for b in data['buildings']), 'bytes': target.stat().st_size}
