"""Load district borders, transit stops, daily-needs places and street names from OpenStreetMap (ODbL)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from ..ingest.streets import map_keys
from .loaders import load_osm_pois, load_transit_stops

ENDPOINTS = ('https://overpass-api.de/api/interpreter', 'https://overpass.kumi.systems/api/interpreter')
JABODETABEK = '-6.80,106.35,-5.90,107.30'  # south, west, north, east
STREETS = '-6.40,106.72,-6.12,106.89'  # Jakarta Selatan, Jakarta Pusat and their edges; all of Jabodetabek would be too much to ask for
USER_AGENT = 'KostCompass/0.2 (kost comparison; low volume)'

QUERIES = {
    'borders': f'rel["boundary"="administrative"]["admin_level"~"^(4|5|6|7)$"]({JABODETABEK});out geom({JABODETABEK});',
    'stops': (f'(node["railway"~"^(station|halt)$"]({JABODETABEK});'
              f'nw["amenity"="bus_station"]({JABODETABEK});nw["public_transport"="station"]({JABODETABEK}););out center tags;'),
    'places': (f'(nw["shop"~"^(convenience|supermarket|mall|laundry)$"]({JABODETABEK});'
               f'nw["leisure"="fitness_centre"]({JABODETABEK});'
               f'nw["amenity"~"^(hospital|clinic|doctors|food_court|restaurant|fast_food)$"]({JABODETABEK}););out center tags;'),
    'streets': f'(way["highway"]["name"]({STREETS});way["highway"]["alt_name"]({STREETS}););out tags geom;',
}
_PLACES = {('shop', 'convenience'): 'minimarket', ('shop', 'supermarket'): 'supermarket', ('shop', 'mall'): 'mall',
           ('shop', 'laundry'): 'laundry', ('leisure', 'fitness_centre'): 'gym',
           ('amenity', 'hospital'): 'healthcare', ('amenity', 'clinic'): 'healthcare', ('amenity', 'doctors'): 'healthcare',
           ('amenity', 'food_court'): 'food_court_warung', ('amenity', 'restaurant'): 'food_court_warung',
           ('amenity', 'fast_food'): 'food_court_warung'}


def _post(query: str) -> bytes:
    import requests

    problem: Exception | None = None
    for endpoint in ENDPOINTS:
        try:
            response = requests.post(endpoint, data={'data': f'[out:json][timeout:300];{query}'},
                                     headers={'User-Agent': USER_AGENT}, timeout=330)
            response.raise_for_status()
            body = response.content
            if 'remark' in json.loads(body):  # Overpass reports a timeout inside a 200
                raise OSError('Overpass returned a partial answer')
            return body
        except (OSError, ValueError) as error:
            problem = error
            time.sleep(5)
    raise OSError(f'OpenStreetMap download failed: {problem}')


def fetch(folder: Path, *, refresh: bool = False, post: Callable[[str], bytes] = _post) -> dict[str, list[dict[str, Any]]]:
    """Each layer's elements, downloaded once into ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    layers = {}
    for name, query in QUERIES.items():
        path = folder / f'osm-{name}.json'
        if refresh or not path.exists():
            body = post(query)
            path.write_bytes(body)
        layers[name] = json.loads(path.read_text(encoding='utf-8'))['elements']
    return layers


def _point(element: dict[str, Any]) -> dict[str, float]:
    return element.get('center') or element


def _identifier(element: dict[str, Any]) -> str:
    return f"osm-{element['type']}-{element['id']}"


def transit_stops(elements: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    stops = []
    for element in elements:
        tags = element['tags']
        owner = f"{tags.get('network', '')} {tags.get('operator', '')}".lower()
        network = ('mrt' if 'mrt jakarta' in owner else 'lrt' if 'lrt ' in owner else
                   'krl' if 'commuter' in owner else
                   'transjakarta_brt' if 'transjakarta' in owner.replace(' ', '') else None)
        if network and tags.get('name'):
            stops.append({'stop_id': _identifier(element), 'network': network, 'line_name': tags.get('line'),
                          'stop_name': tags['name'], 'lat': _point(element)['lat'], 'lon': _point(element)['lon']})
    return stops


def places(elements: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    for element in elements:
        tags = element['tags']
        category = next((name for (key, value), name in _PLACES.items() if tags.get(key) == value), None)
        if category:
            found.append({'poi_id': _identifier(element), 'amenity_category': category, 'display_name': tags.get('name'),
                          'brand': tags.get('brand'), 'lat': _point(element)['lat'], 'lon': _point(element)['lon']})
    return found


_BORDERS = """
CREATE TEMP TABLE osm_border ON COMMIT DROP AS
SELECT id, level, name, ST_Multi(ST_CollectionExtract(ST_BuildArea(ST_GeomFromGeoJSON(lines)), 3)) AS geom
FROM (SELECT * FROM jsonb_to_recordset(%s::jsonb) AS r(id text, level int, name text, lines text)) AS input;
DELETE FROM osm_border WHERE geom IS NULL OR ST_IsEmpty(geom);
"""
_ADMIN = """
WITH district AS (
    SELECT k.id, k.name, k.geom, c.name AS city, p.name AS province
    FROM osm_border k
    JOIN LATERAL (SELECT name FROM osm_border c WHERE c.level = 5 AND ST_Intersects(c.geom, ST_PointOnSurface(k.geom)) LIMIT 1) c ON TRUE
    LEFT JOIN LATERAL (SELECT name FROM osm_border p WHERE p.level = 4 AND ST_Intersects(p.geom, ST_PointOnSurface(k.geom)) LIMIT 1) p ON TRUE
    WHERE k.level = 6
), area AS (
    SELECT id, province, city, name AS kecamatan, NULL AS kelurahan, geom FROM district
    UNION ALL
    SELECT v.id, d.province, d.city, d.name, v.name, v.geom
    FROM osm_border v
    JOIN LATERAL (SELECT * FROM district d WHERE ST_Intersects(d.geom, ST_PointOnSurface(v.geom)) LIMIT 1) d ON TRUE
    WHERE v.level = 7
)
INSERT INTO raw.admin_polygons (admin_id, province_name, city_name, kecamatan_name, kelurahan_name, geom, centroid)
SELECT id, COALESCE(province, 'unknown'), city, kecamatan, kelurahan, geom::geography, ST_Centroid(geom)::geography FROM area
"""


def load_borders(conn: Any, elements: Iterable[dict[str, Any]]) -> int:
    """Join each border's line pieces into an area and place it inside its district and city."""
    borders = []
    for element in elements:
        lines = [[[p['lon'], p['lat']] for p in member['geometry'] if p]
                 for member in element.get('members', ()) if member['type'] == 'way' and member.get('geometry')]
        lines = [line for line in lines if len(line) > 1]
        if lines and element['tags'].get('name'):
            borders.append({'id': _identifier(element), 'level': int(element['tags']['admin_level']),
                            'name': element['tags']['name'],
                            'lines': json.dumps({'type': 'MultiLineString', 'coordinates': lines})})
    with conn.cursor() as cursor:
        create, remove = _BORDERS.strip().rsplit('\n', 1)
        cursor.execute(create, (json.dumps(borders),))
        cursor.execute(remove)
        cursor.execute('DELETE FROM raw.admin_polygons')
        cursor.execute(_ADMIN)
        loaded = cursor.rowcount
    conn.commit()
    return loaded


_STREETS = """
INSERT INTO raw.osm_streets (street_key, geom, middle, reach_m)
SELECT street_key, geom::geography, ST_ClosestPoint(geom, ST_Centroid(geom))::geography,
       ST_Length(ST_BoundingDiagonal(ST_Transform(geom, 32748))) / 2
FROM (
    SELECT street_key, ST_Collect(line) AS geom
    FROM (
        -- Pieces within 250 m are one street; the same name further away is another one.
        SELECT street_key, line, ST_ClusterDBSCAN(ST_Transform(line, 32748), 250, 1) OVER (PARTITION BY street_key) AS part
        FROM (
            SELECT key AS street_key, ST_SetSRID(ST_GeomFromText(wkt), 4326) AS line
            FROM jsonb_to_recordset(%s::jsonb) AS r(key text, wkt text)
        ) AS input
    ) AS pieces
    GROUP BY street_key, part
) AS streets
"""


def load_streets(conn: Any, elements: Iterable[dict[str, Any]]) -> int:
    lines = []
    for element in elements:
        wkt = 'LINESTRING(' + ','.join(f"{p['lon']} {p['lat']}" for p in element['geometry']) + ')'
        names = [element['tags'][tag] for tag in ('name', 'alt_name', 'old_name') if element['tags'].get(tag)]
        lines += [{'key': key, 'wkt': wkt} for key in sorted(set().union(*map(map_keys, names)))]
    with conn.cursor() as cursor:
        cursor.execute('DELETE FROM raw.osm_streets')
        cursor.execute(_STREETS, (json.dumps(lines),))
        loaded = cursor.rowcount
        cursor.execute('ANALYZE raw.osm_streets')
    conn.commit()
    return loaded


def load_osm(conn: Any, folder: Path, *, refresh: bool = False) -> dict[str, int]:
    layers = fetch(folder, refresh=refresh)
    return {'borders': load_borders(conn, layers['borders']),
            'stops': load_transit_stops(conn, transit_stops(layers['stops'])),
            'places': load_osm_pois(conn, places(layers['places'])),
            'streets': load_streets(conn, layers['streets'])}
