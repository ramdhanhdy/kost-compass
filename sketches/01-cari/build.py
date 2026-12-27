"""Fill src.html with the published offers. Writes index.html, which stays out of git."""

import json
from pathlib import Path

from kost_compass.ingest.listings import DESTINATIONS
from kost_compass.warehouse import connect_warehouse

HERE = Path(__file__).parent
IMAGES = json.loads(Path('E:/2026/kost-compass-run/images.json').read_text(encoding='utf-8'))


def rows(conn, sql):
    cursor = conn.execute(sql)
    names = [column.name for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


with connect_warehouse(None) as conn:
    offers = rows(conn, """
        SELECT canonical_property_id AS b, offer_id, building_title, room_variant_label, gender_policy, lat, lon,
               COALESCE(kecamatan_name, advertised_area_raw) AS area, city_name, ordinary_rent_idr AS rent,
               CASE WHEN promo_price_idr < ordinary_rent_idr THEN promo_price_idr END AS promo,
               electricity_treatment AS listrik, has_private_bathroom AS bath, advertised_availability AS state,
               nearest_rail_stop_name AS rail, nearest_rail_network AS net, nearest_rail_distance_m AS rail_m,
               nearest_brt_stop_name AS brt, nearest_brt_distance_m AS brt_m, nearest_minimarket_m AS mini_m,
               canonical_url AS url
        FROM marts.fct_active_offers WHERE billing_period = 'month' ORDER BY 1, rent""")
    stops = rows(conn, "SELECT DISTINCT ON (stop_name, network) stop_name AS name, network AS net, ST_Y(geom::geometry) AS lat, ST_X(geom::geometry) AS lon FROM raw.transit_stops WHERE network <> 'transjakarta_brt' ORDER BY stop_name, network")
    areas = rows(conn, """SELECT kecamatan_name AS name, city_name AS city, ST_Y(centroid::geometry) AS lat, ST_X(centroid::geometry) AS lon
        FROM raw.admin_polygons WHERE kelurahan_name IS NULL AND kecamatan_name IN (SELECT kecamatan_name FROM marts.fct_active_offers)""")

buildings = {}
for o in offers:
    b = buildings.setdefault(o['b'], {'id': o['b'], 'name': o['building_title'], 'area': o['area'], 'city': o['city_name'],
                                      'lat': None, 'lon': None, 'img': None, 'rooms': []})
    if b['lat'] is None and o['lat'] is not None:
        b.update({k: o[k] for k in ('lat', 'lon', 'area', 'rail', 'net', 'rail_m', 'brt', 'brt_m', 'mini_m')})
        b['city'] = o['city_name']
    b['img'] = b['img'] or IMAGES.get(o['url'])
    b['rooms'].append({'n': o['room_variant_label'], 'g': o['gender_policy'], 'rent': o['rent'], 'promo': o['promo'],
                       'el': o['listrik'], 'bath': o['bath'], 's': o['state']})
data = {'buildings': list(buildings.values()), 'stops': stops, 'areas': areas, 'places': str(DESTINATIONS) and [
    {'name': v[0] if isinstance(v, (tuple, list)) else str(v), 'raw': str(v)} for v in DESTINATIONS.values()]}
if (HERE / 'src.html').exists():
    page = (HERE / 'src.html').read_text(encoding='utf-8')
    (HERE / 'index.html').write_text(page.replace('__DATA__', json.dumps(data, ensure_ascii=False, default=float).replace('</', '<\\/')), encoding='utf-8')
print(len(buildings), sum(b['img'] is not None for b in buildings.values()), len(stops), len(areas), data['places'][:2], stops[:2], areas[:2])
print(json.dumps(next(b for b in buildings.values() if len(b['rooms']) > 3), default=float)[:900])
