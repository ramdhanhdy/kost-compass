"""Write the checked offers as the files the public app reads: one list, and one page of details per kost."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .ingest.listings import DESTINATIONS
from .value import distance_km, room_value

_OFFERS = """
SELECT canonical_property_id AS building, building_title AS name, room_variant_label AS label, gender_policy AS gender,
       COALESCE(kecamatan_name, advertised_area_raw) AS area, city_name AS city, lat, lon, photo_url,
       ordinary_rent_idr AS rent, electricity_treatment AS electricity, has_private_bathroom AS bath,
       advertised_availability AS state, nearest_rail_distance_m AS rail_m, nearest_brt_distance_m AS brt_m,
       canonical_url AS url, source_id AS source, deposit_idr AS deposit, min_commitment_months AS min_months,
       listing ->> 'text' AS text, building_details, room_details, nearest_rail_stop_name AS rail_name, nearest_brt_stop_name AS brt_name,
       nearest_minimarket_m AS minimarket_m, nearest_laundry_m AS laundry_m, nearest_healthcare_m AS clinic_m,
       nearest_mall_m AS mall_m, nearest_mall_name AS mall_name
FROM marts.fct_active_offers WHERE billing_period = 'month'
  AND canonical_property_id IN (SELECT canonical_property_id FROM marts.fct_active_offers WHERE lat IS NOT NULL)
ORDER BY canonical_property_id, ordinary_rent_idr, offer_id
"""
_RATINGS = """
SELECT canonical_property_id AS building, google_name AS google, rating, reviews, metres, pin_lat, pin_lon FROM marts.fct_kost_ratings
"""
_CHECKS = """
SELECT canonical_property_id AS building, topic, mentions, to_char(last_written, 'YYYY-MM') AS last, reviews_read AS of
FROM marts.fct_survey_checks ORDER BY canonical_property_id, mentions DESC, last_written DESC, topic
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
        return re.sub(r'-(?:medium|large)(\.\w+)$', r'-small\1', link)
    if '/www.sewakost.com-' in link:  # its .jpg photos often have no small copy
        return link.removesuffix('_large.webp') + '.webp' if link.endswith('_large.webp') else link
    return link


def page_photo(link: str) -> str:
    """The same photo at the size of a phone or a desktop gallery."""
    if link.startswith('https://images.rukita.co/'):
        return link.partition('?')[0] + '?tr=w-1000'
    return re.sub(r'/rs:fit:\d+:\d+/', '/rs:fit:1000:750/', link) if link.startswith('https://img.pinhome.id/') else link


def public_link(link: str) -> str:
    """The ad's address without a phone number an owner typed in its title. SewaKost finds an ad by the number at the end."""
    return re.sub(r'-(?:wa-)?(?:0|62)8[\d-]{7,}(?=-\d+/$)', '', link) if '//www.sewakost.com/' in link else link


def plain_name(name: str | None) -> str:
    """Without the marks left where contact details were removed."""
    return ' '.join(re.sub(r'\[[A-Z]+\]', ' ', name or '').split()) or 'Kost'


def _present(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if value is not None}


def _place(row: Mapping[str, Any]) -> dict[str, Any]:
    return dict(row) | {'lat': round(row['lat'], 5), 'lon': round(row['lon'], 5)}


def buildings(offers: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Rooms grouped by building, only where the map can show it. A missing key means the ads do not say."""
    found: dict[str, dict[str, Any]] = {}
    for offer in offers:
        building = found.setdefault(offer['building'], {
            'id': offer['building'], 'name': plain_name(offer['name']), 'area': offer['area'], 'city': offer['city'],
            'url': public_link(offer['url']), 'rooms': []})
        if 'lat' not in building and offer['lat'] is not None:
            building |= _present({'lat': round(offer['lat'], 5), 'lon': round(offer['lon'], 5), 'area': offer['area'],
                                  'city': offer['city'], 'rail_m': offer['rail_m'], 'brt_m': offer['brt_m']})
            found[offer['building']] = building
        if photo := card_photo(offer['photo_url']):
            building.setdefault('photo', photo)
        building['rooms'].append(_present({
            'name': offer['label'], 'gender': offer['gender'], 'rent': offer['rent'], 'bath': offer['bath'],
            'electricity': {'included': True, 'separate': False}.get(offer['electricity']), 'state': offer['state'],
            'url': link if (link := public_link(offer['url'])) != building['url'] else None}))
    return [_present(building) for building in found.values() if 'lat' in building]


_NEARBY = (('rail', 'rail_name', 'rail_m'), ('brt', 'brt_name', 'brt_m'), ('minimarket', None, 'minimarket_m'),
           ('laundry', None, 'laundry_m'), ('clinic', None, 'clinic_m'), ('mall', 'mall_name', 'mall_m'))
NEARBY_M = 2500  # further than this is not "around the kost"
_DEPOSIT_SHARE = re.compile(r'deposit sebesar (\d{1,3})% dari biaya sewa bulanan', re.I)


def _shots(photos: Iterable[Mapping[str, str]], limit: int) -> list[dict[str, str]]:
    return [photo | {'u': page_photo(photo['u'])} for photo in photos][:limit]


def details(offers: Iterable[Mapping[str, Any]], published: Iterable[Mapping[str, Any]],
            ratings: Mapping[str, Mapping[str, Any]], checks: Mapping[str, list[dict[str, Any]]] | None = None) -> dict[str, dict[str, Any]]:
    """What only the Detail page needs. Rooms keep the order they have in the list."""
    kosts = {b['id']: {'lat': b['lat'], 'lon': b['lon'], 'shared': {}, 'rules': {}, 'photos': [], 'near': [], 'rooms': []} for b in published}
    for offer in offers:
        kost = kosts.get(offer['building'])
        if kost is None:
            continue
        of_building, of_room = offer.get('building_details') or {}, offer.get('room_details') or {}
        has = dict(of_room.get('has') or {})
        if offer['bath']:
            has.setdefault('bath', '')
        else:  # no, or the ad says both
            has.pop('bath', None)
        for key in ('shared', 'rules'):
            kost[key] = (of_building.get(key) or {}) | kost[key]
        kost['photos'] += [p for p in of_building.get('photos') or () if p not in kost['photos']]
        if not kost['near'] and offer['lat'] is not None:
            kost['near'] = [[kind, offer[name] if name else None, round(offer[metres])] for kind, name, metres in _NEARBY
                            if offer.get(metres) is not None and offer[metres] <= NEARBY_M]
        share = _DEPOSIT_SHARE.search(offer['text'] or '')
        photos = of_room.get('photos') or ([{'u': offer['photo_url']}] if offer['photo_url'] else [])
        kost['rooms'].append({
            'rent': offer['rent'], 'electricity': {'included': True, 'separate': False}.get(offer['electricity']), 'has': has,
            'size': of_room.get('size'), 'photos': _shots(photos, 8), 'thumb': card_photo(photos[0]['u']) if photos else None,
            'deposit': round(offer['rent'] * int(share[1]) / 100) if share else offer['deposit'], 'min_months': offer['min_months'], 'source': offer['source']})
    for key, kost in list(kosts.items()):
        if 'curfew' in kost['rules']:  # one room type with a curfew is enough to ask
            kost['rules'].pop('open', None)
        place = ratings.get(key)
        if place and place['rating']:
            kost |= {'rating': place['rating'], 'reviews': place.get('reviews'), 'place': place['google']}
            kosts[key] = kost
    homes = list(kosts.values())
    pages = {}
    for key, kost in kosts.items():
        rooms = [_present({k: v for k, v in room.items() if k not in ('rent', 'electricity') and v != []}
                          | {'value': room_value(kost, room, homes)}) for room in kost['rooms']]
        pages[key] = _present({'shared': kost['shared'], 'rules': kost['rules'], 'near': kost['near'], 'photos': _shots(kost['photos'], 10),
                               'rating': kost.get('rating'), 'reviews': kost.get('reviews'), 'place': kost.get('place'),
                               'checks': (checks or {}).get(key), 'rooms': rooms})
    return pages


def _write(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':'), default=float), encoding='utf-8', newline='\n')


PIN_OFF_M = 500  # an ad can carry the pin of another street


def well_placed(offers: Iterable[Mapping[str, Any]], ratings: Mapping[str, Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Leave out ads whose kost is found somewhere else on Google Maps, unless their pin was corrected since."""
    def wrong(offer: Mapping[str, Any]) -> bool:
        place = ratings.get(offer['building'])
        return bool(place and offer['lat'] is not None and place['metres'] > PIN_OFF_M
                    and distance_km(offer, {'lat': place['pin_lat'], 'lon': place['pin_lon']}) < 0.1)
    return [offer for offer in offers if not wrong(offer)]


def publish(conn: Any, target: Path) -> dict[str, int]:
    def rows(sql: str) -> list[dict[str, Any]]:
        cursor = conn.execute(sql)
        names = [column.name for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]

    ratings = {row['building']: row for row in rows(_RATINGS)}
    checks: dict[str, list[dict[str, Any]]] = {}
    for row in rows(_CHECKS):
        checks.setdefault(row.pop('building'), []).append(row)
    offers = well_placed(rows(_OFFERS), ratings)
    data = {
        'at': f'{datetime.now(timezone.utc):%Y-%m-%d}',
        'buildings': buildings(offers),
        'places': [{'name': name, 'lat': lat, 'lon': lon} for name, lat, lon in DESTINATIONS.values()],
        'stations': [_place(row) for row in rows(_STATIONS)],
        'areas': [_place(row) for row in rows(_AREAS)],
    }
    if not data['buildings']:
        raise ValueError('nothing to publish; the previous file is kept')
    target.parent.mkdir(parents=True, exist_ok=True)
    pages = details(offers, data['buildings'], ratings, checks)
    for building in data['buildings']:  # Simpanan ranks and suggests kosts without opening their pages
        for room, page in zip(building['rooms'], pages[building['id']]['rooms'], strict=True):
            if 'value' in page:
                room['value'] = page['value']['total']
    draft, folder = target.with_suffix('.tmp'), target.with_name('kost')
    fresh = target.with_name('kost.tmp')
    shutil.rmtree(fresh, ignore_errors=True)
    fresh.mkdir()
    for key, page in pages.items():
        _write(fresh / f'{key}.json', page)
    _write(draft, data)
    shutil.rmtree(folder, ignore_errors=True)
    fresh.replace(folder)
    draft.replace(target)  # last, so the list never names a page that is not there yet
    return {'buildings': len(data['buildings']), 'rooms': sum(len(b['rooms']) for b in data['buildings']),
            'photos': sum('photo' in b for b in data['buildings']), 'rated': sum('rating' in p for p in pages.values()),
            'with_checks': sum('checks' in p for p in pages.values()), 'bytes': target.stat().st_size}
