"""The whole refresh against a real PostGIS: pages in, checked offers and a spatial search out.

Set KOST_TEST_DATABASE_URL to a database this test may empty.
"""

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

DSN = os.environ.get('KOST_TEST_DATABASE_URL')


@unittest.skipUnless(DSN, 'KOST_TEST_DATABASE_URL is not set')
class WarehouseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from kost_compass.ingest.connectors.protocol import AcquiredPayload, capture_row
        from kost_compass.ingest.connectors.unpackers import unpacker_for
        from kost_compass.refresh import refresh
        from kost_compass.warehouse import (
            LocalBlobStore, bootstrap_warehouse, connect_warehouse, load_admin_polygons, load_captures, load_transit_stops,
        )
        from kost_compass.warehouse.osm import load_streets
        from tests.ingest import pages

        cls.conn = connect_warehouse(DSN)
        cls.addClassCleanup(cls.conn.close)
        cls.conn.execute('DROP SCHEMA IF EXISTS raw, staging, intermediate, snapshots, marts, cache CASCADE')
        cls.conn.commit()
        bootstrap_warehouse(cls.conn)

        def square(admin_id, kecamatan, kelurahan, west, south, east, north):
            ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
            return {'admin_id': admin_id, 'province_name': 'DKI Jakarta', 'city_name': 'Jakarta Selatan',
                    'kecamatan_name': kecamatan, 'kelurahan_name': kelurahan,
                    'geometry': {'type': 'Polygon', 'coordinates': [ring]}}
        load_admin_polygons(cls.conn, [
            square('d1', 'Cilandak', None, 106.78, -6.32, 106.82, -6.28),
            square('d2', 'Cilandak', 'Cilandak', 106.78, -6.32, 106.785, -6.315),  # a small area of the same name
            square('d3', 'Tebet', None, 106.84, -6.24, 106.86, -6.22)])
        load_transit_stops(cls.conn, [{'stop_id': 's1', 'network': 'mrt', 'stop_name': 'Fatmawati', 'lat': -6.2905, 'lon': 106.80}])

        def way(name, west, east, lat):
            return {'tags': {'name': name}, 'geometry': [{'lat': lat, 'lon': west}, {'lat': lat, 'lon': east}]}
        load_streets(cls.conn, [way('Jalan Mawar II', 106.790, 106.7915, -6.300), way('Jalan Panjang', 106.781, 106.795, -6.318)])

        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        captures = [(source, pages.URLS[source], page) for source, page in pages.PAGES.items()]
        def house(price):
            return pages.sewakost(price, '-6.3101,106.8103', 'Jl. Karbela No. 5')

        captures += [('sewakost', pages.URLS['sewakost'].replace('201949', number), page) for number, page in (
            ('201950', pages.sewakost('Rp 2')), ('201951', pages.sewakost(pin='34.30,74.16')),
            ('201952', pages.sewakost(pin='-6.23,106.85')),
            ('900301', house('Rp 2.900.000').replace('Kos Bu Contoh', 'Kos Karbela')), ('900302', house('Rp 2.900.000').replace('Kos Bu Contoh', 'Dekat BEJ')),
            ('900303', house('Rp 3.300.000').replace('Kos Bu Contoh', 'Kamar suite')),
            ('900307', pages.sewakost('Rp 3.500.000', '-6.2830,106.7903', 'Karbela 5').replace('Kos Bu Contoh', 'Kos Lain')),
            ('900308', pages.sewakost('Rp 3.500.000', '-6.2830,106.7903', 'Jl. Karbela No. 5').replace('Kos Bu Contoh', 'Kos Karbela')),
            ('900304', pages.sewakost('Rp 2.900.000', '-6.3101,106.8103', 'Jl. Lain No. 42').replace('Kos Bu Contoh', 'Kos tetangga')),
            ('900306', pages.sewakost('Rp 1.000.000', '-6.3130,106.8103').replace('Kos Bu Contoh', 'Kos Cilandak')),
            ('900310', pages.sewakost('Rp 1.000.000', '-6.2950,106.8050', 'Jl. Anggrek No. 6').replace('Kos Bu Contoh', 'Kos Anggrek Indah')),
            ('900311', pages.sewakost('Rp 1.000.000', '-6.2951,106.8051', 'Jl. Anggrek No. 43').replace('Kos Bu Contoh', 'Kos Anggrek Indah')),
            ('900309', pages.sewakost('Rp 1.000.000', '-6.2900,106.8000').replace('Kos Bu Contoh', 'Kos Cilandak').replace('Putri', 'Campur')),
            ('900401', pages.sewakost('Rp 1.100.000', '-6.2850,106.8150', 'Jl. Mawar II No. 3').replace('Kos Bu Contoh', 'Kos Satu')),
            ('900402', pages.sewakost('Rp 1.200.000', '34.30,74.16', 'Jl Mawar 2 no 9').replace('Kos Bu Contoh', 'Kos Dua')),
            ('900403', pages.sewakost('Rp 1.300.000', '-6.2850,106.8100', 'Jl. Panjang No. 7').replace('Kos Bu Contoh', 'Kos Tiga')),
            ('900404', pages.sewakost('Rp 1.400.000', '-6.3182,106.7930', 'Jl. Panjang No. 8').replace('Kos Bu Contoh', 'Kos Empat')),
            ('900501', pages.sewakost('Rp 1.100.000', '-6.2870,106.8050').replace('Kos Bu Contoh', 'Kos Kenanga')),
            ('900502', pages.sewakost('Rp 1.900.000', '-6.2880,106.8050').replace('Kos Bu Contoh', 'Kamar di Kenanga')),
            ('900503', pages.sewakost('Rp 1.900.000', '-6.2871,106.8050', 'Jl. Dahlia No. 4').replace('Kos Bu Contoh', 'Kos Dahlia')),
            ('900504', pages.sewakost('Rp 1.900.000', '-6.2872,106.8050', 'Jl. Dahlia No. 5').replace('Kos Bu Contoh', 'Kos Dahlia Putih')),
            ('900505', pages.sewakost('Rp 1.900.000', '-6.2960,106.8120', 'Jl. Seruni No. 20').replace('Kos Bu Contoh', 'Kos Seruni')),
            ('900506', pages.sewakost('Rp 2.300.000', '-6.2960,106.8120').replace('Kos Bu Contoh', 'Kos Seruni 20')),
            ('900507', pages.sewakost('Rp 1.900.000', '-6.2890,106.8130').replace('Kos Bu Contoh', 'Kos Flamboyan')),
            ('900508', pages.sewakost('Rp 2.300.000', '-6.28905,106.8130').replace('Kos Bu Contoh', 'Kos Flamboyan Kamar Double Cilandak')),
            ('900509', pages.sewakost('Rp 2.300.000', '-6.28905,106.8130').replace('Kos Bu Contoh', 'Kos Flamboyan 2')),
            ('900305', pages.sewakost('Rp 7.000.000', '-6.3001,106.8003').replace('Kos Bu Contoh', 'Kos nol lebih')))]
        for number, page in ((32, {'address': 'Jalan Mawar 2 no.3', 'price': 2_000_000, 'state': 'Sisa 1 Kamar', 'posted': '2026-01-01'}),
                             (33, {'posted': '2023-01-01'}), (34, {'state': 'Kamar Penuh', 'posted': '2026-01-01', 'price': 1_600_000, 'more': 'Toilet tamu: kamar mandi luar'})):
            captures.append(('pinhome', f'{pages.URLS["pinhome"]}-{number}',
                             pages.pinhome('(-6.3001', '106.7911)', key=number, name=f'Kost Nomor {number}', kind='Kost Putri', about='', **page)))
        captures.append(('infokost', 'https://infokost.id/listings/king-a-72', pages.infokost(72, 9, 'Cilandak House')))
        captures.append(('infokost', 'https://infokost.id/listings/king-a-73', pages.infokost(73, 10, 'Melati Cilandak')))
        captures.append(('infokost', 'https://infokost.id/listings/king-a-71', pages.infokost(71, 8, 'Rumah Contoh 10')))
        for seq, (source, url, page) in enumerate(captures):
            payload = AcquiredPayload(url=url, status=200, body=page.encode(), payload_format='raw_html',
                                      acquisition_provider='test', acquisition_version='1', elapsed_ms=0)
            load_captures(cls.conn, source, [capture_row(
                payload, LocalBlobStore(Path(folder.name)), unpacker_for(source), source_id=source, run_id='t', seq=seq,
                fetched_at=datetime.now(timezone.utc) - timedelta(hours=1))])
        for number, place in (('900501', 'g1'), ('900502', 'g1'), ('900503', 'g2'), ('900504', 'g2')):
            cls.conn.execute('INSERT INTO raw.place_matches (ad_url, place_key, metres, pin_lat, pin_lon, matched_by) VALUES (%s, %s, 0, 0, 0, %s)',
                             (pages.URLS['sewakost'].replace('201949', number), place, 'rule'))
        cls.conn.commit()
        cls.said = []
        # Nine rooms are too few for a meaningful rejection rate; the one bad price is tested below.
        refresh(cls.conn, dsn=DSN, say=cls.said.append)

        from kost_compass.places import find_places, read_reviews
        from kost_compass.refresh import PLACES, dbt

        def ask(provider, query):  # Kos Karbela is known to the paid service only
            cls.asked.append((provider, query))
            if provider == 'exa':
                return {'results': [{'url': 'https://exa.ai/library/place/k1', 'title': 'Kos Karbela', 'publishedDate': '2026-12-01',
                                     'text': '- **Categories:** Hostel\n- **Coordinates:** -6.3101, 106.8103\n- **Rating:** 4.0 out of 5 from 9 reviews'}]}, 0.007
            text = ('Category: Hostel\nRating: 4.0 out of 5 from 2 reviews\nCoordinates: -6.3000, 106.7910\nData as of: 2026-12-01\n\n'
                    'Review (2 out of 5, 2026-05-01): Air mati\nReview (1 out of 5, 2015-01-01): Air mati dulu')
            return {'results': [{'url': 'https://www.google.com/maps/place?q=place_id:s1', 'title': 'Kos Satu', 'excerpts': [text]}]}, 0.0
        cls.asked = []
        cls.first = find_places(cls.conn, ask=ask, say=cls.said.append)
        cls.calls = len(cls.asked)
        cls.again = find_places(cls.conn, ask=ask, say=cls.said.append)
        read_reviews(cls.conn, ask=lambda text: {'water': 0.95, 'wifi': 0.4})
        dbt(PLACES, dsn=DSN)

    def test_a_search_is_bought_once(self):
        self.assertEqual(self.first['usd'], round(0.007 * self.first['exa'], 3))
        self.assertEqual((len(self.asked), self.again['usd'], self.first.get('failed')), (self.calls, 0, None))
        self.assertEqual(self.rows('SELECT COUNT(*) FROM raw.place_searches'), [(self.calls,)])

    def test_ratings_and_recent_complaints_reach_the_kost(self):
        kost = dict(self.rows("SELECT source_room_key, canonical_property_id FROM intermediate.int_properties__resolved WHERE source_id = 'sewakost'"))
        ratings = {key: rest for key, *rest in self.rows('SELECT canonical_property_id, google_name, rating, reviews FROM marts.fct_kost_ratings')}
        self.assertEqual(ratings[kost['900401']], ['Kos Satu', 4.0, 2])
        self.assertEqual(ratings[kost['900301']], ['Kos Karbela', 4.0, 9])
        self.assertEqual(self.rows('SELECT canonical_property_id, topic, mentions, reviews_read FROM marts.fct_survey_checks'), [(kost['900401'], 'water', 1, 1)])

    def rows(self, sql):
        rows = self.conn.execute(sql).fetchall()
        self.conn.commit()
        return rows

    def offers(self):
        from kost_compass.ingest.listings import bundle_from_json

        return {offer: bundle_from_json(listing) for offer, listing in self.rows(
            'SELECT offer_id, listing::text FROM marts.fct_active_offers')}

    def test_prices_reach_the_offers_and_a_broken_one_is_held_back(self):
        found = dict(self.rows('SELECT offer_id, ordinary_rent_idr FROM marts.fct_active_offers'))
        self.assertEqual(found['rukita:11'], 5_500_000)
        self.assertEqual(found['sewakost:201949'], 1_500_000)
        self.assertEqual(self.rows('SELECT offer_id, quarantine_reason_code FROM marts.fct_quarantined_listings ORDER BY 1'),
                         [('pinhome:33', 'outdated_ad'), ('sewakost:201950', 'missing_or_below_floor_price'), ('sewakost:900305', 'implausible_price')])

    def test_only_checked_pins_are_served(self):
        found = dict(self.rows('SELECT offer_id, location_confidence FROM marts.fct_active_offers'))
        self.assertEqual({key: found[key] for key in ('rukita:11', 'sewakost:201951', 'sewakost:201952')}, {
            'rukita:11': 'verified_point', 'sewakost:201951': 'malformed_or_missing', 'sewakost:201952': 'district_mismatch'})
        self.assertIsNone(self.offers()['sewakost:201952'].location)

    def test_the_written_street_corrects_a_pin(self):
        found = {key: rest for key, *rest in self.rows(
            'SELECT offer_id, location_confidence, round(lat::numeric, 3), round(lon::numeric, 3) FROM marts.fct_active_offers')}
        middle = [Decimal('-6.300'), Decimal('106.791')]
        self.assertEqual(found['sewakost:900401'], ['street_point', *middle])  # its pin is on another street
        self.assertEqual(found['sewakost:900402'], ['street_point', *middle])  # its pin is in another country
        self.assertEqual(found['sewakost:900403'], ['street_mismatch', None, None])  # too long a street to guess where
        self.assertEqual(found['sewakost:900404'][0], 'verified_point')

    def test_one_room_on_two_sites_is_one_offer(self):
        offers = self.offers()
        self.assertNotIn('infokost:70', offers)
        self.assertEqual({o.source_id for o in offers['rukita:11'].observations}, {'rukita', 'infokost'})
        self.assertIn('rukita:12', offers)  # a similar price is not the same room

    def test_one_house_advertised_again_on_the_same_site(self):
        found = dict(self.rows('SELECT offer_id, canonical_property_id FROM marts.fct_active_offers'))
        self.assertEqual(len({'sewakost:900301', 'sewakost:900302'} & found.keys()), 1)  # the same price is the same room
        home = found.get('sewakost:900301') or found['sewakost:900302']
        self.assertEqual(found['sewakost:900303'], home)
        self.assertEqual(found['sewakost:900308'], home)  # its pin is wrong, its name and number are not
        self.assertNotEqual(found['sewakost:900307'], home)
        self.assertNotEqual(found['sewakost:900304'], home)  # the same point, another house number

    def test_the_same_address_on_two_sites_is_one_kost(self):
        found = dict(self.rows("SELECT source_id || ':' || source_room_key, canonical_property_id FROM intermediate.int_properties__resolved"))
        self.assertEqual(found['pinhome:32'], found['sewakost:900401'])  # Mawar II No. 3
        self.assertNotEqual(found['pinhome:32'], found['sewakost:900402'])  # Mawar II No. 9

    def test_one_place_on_google_is_one_kost_unless_the_house_numbers_differ(self):
        found = dict(self.rows("SELECT source_room_key, canonical_property_id FROM intermediate.int_properties__resolved WHERE source_id = 'sewakost'"))
        self.assertEqual(found['900501'], found['900502'])
        self.assertNotEqual(found['900503'], found['900504'])

    def test_the_same_own_words_at_one_point_are_one_kost(self):
        found = dict(self.rows("SELECT source_room_key, canonical_property_id FROM intermediate.int_properties__resolved WHERE source_id = 'sewakost'"))
        self.assertEqual(found['900507'], found['900508'])
        self.assertNotEqual(found['900507'], found['900509'])

    def test_a_house_number_in_the_name_is_the_same_house(self):
        found = dict(self.rows("SELECT source_room_key, canonical_property_id FROM intermediate.int_properties__resolved WHERE source_id = 'sewakost'"))
        self.assertEqual(found['900505'], found['900506'])

    def test_a_guest_toilet_does_not_hide_the_private_bathroom(self):
        self.assertEqual(self.rows("SELECT has_private_bathroom FROM marts.fct_active_offers WHERE offer_id = 'pinhome:34'"), [(True,)])

    def test_an_old_ad_is_not_believed_about_free_rooms(self):
        found = dict(self.rows('SELECT source_room_key, structured_availability FROM staging.int_rooms__latest_per_source'))
        self.assertEqual((found['32'], found['34']), ('unknown', 'full'))

    def test_a_name_that_is_only_the_district_joins_nothing(self):
        found = dict(self.rows('SELECT offer_id, canonical_property_id FROM marts.fct_active_offers'))
        self.assertNotEqual(found['sewakost:900306'], found['infokost:72'])
        self.assertNotEqual(found['sewakost:900310'], found['sewakost:900311'])  # one name, two house numbers
        self.assertNotEqual(found['sewakost:900309'], found['infokost:73'])  # "Melati Cilandak" at the same spot

    def test_another_house_number_is_another_kost(self):
        found = dict(self.rows('SELECT offer_id, canonical_property_id FROM marts.fct_active_offers'))
        self.assertNotEqual(found['infokost:71'], found['rukita:11'])

    def test_terms_carry_their_evidence(self):
        offer = self.offers()['rukita:11'].offer
        charges = {c.category: c for c in offer.charges}
        self.assertEqual((charges['deposit'].amount_idr, charges['deposit'].status), (2_750_000, 'inferred'))
        self.assertEqual((charges['electricity'].treatment, charges['electricity'].status), ('payable', 'unknown'))
        self.assertIsNone(offer.minimum_commitment.months)
        self.assertEqual(self.offers()['pinhome:31'].offer.minimum_commitment.months, 3)
        self.assertEqual(dict(self.rows('SELECT offer_id, has_private_bathroom FROM marts.fct_active_offers'))['rukita:11'], True)

    def test_text_is_read_once(self):
        from kost_compass.refresh import enrich

        self.assertGreater(self.said[1]['texts'], 0)
        self.assertEqual(enrich(self.conn)['texts'], 0)

    def test_offers_carry_a_summary(self):
        summary, = self.rows("SELECT summary_text FROM marts.fct_active_offers WHERE offer_id = 'rukita:11'")[0]
        self.assertIn('listrik', summary.lower())

    def test_search_near_an_office(self):
        from fastapi.testclient import TestClient

        from kost_compass.routing.service import OsrmTableClient, PostgresHexRouteCache
        from kost_compass.web.app import create_app
        from kost_compass.web.spatial import PostGISSpatialCatalog, SpatialSearchService
        from kost_compass.web.warehouse import LiveConnection, PublishedOffers

        calls = []

        def road(url):
            calls.append(url)
            count = url.split('/driving/')[1].split('?')[0].count(';')
            return {'code': 'Ok', 'durations': [[600.0]] * count, 'distances': [[4000.0]] * count}

        conn = LiveConnection(DSN)
        self.addCleanup(lambda: conn._conn.close())
        service = SpatialSearchService(PostGISSpatialCatalog(conn), route_cache=PostgresHexRouteCache(conn),
                                       osrm_client=OsrmTableClient('http://osrm.invalid', send=road))
        client = TestClient(create_app(offline=False, hosts=None, published=PublishedOffers(conn), spatial_service=service))
        body = {'destination': {'label': 'Kantor', 'lat': -6.291, 'lon': 106.801, 'modes': ['motorcycle']},
                'spatial_filters': {'max_search_radius_m': 3000, 'max_rail_distance_m': 800},
                'scenario': {'scenario_id': 'uji', 'stay_months': 6, 'office_days_per_month': 20, 'mode': 'motorcycle'}}
        first = client.post('/api/search', json=body)
        self.assertEqual(first.status_code, 200, first.text)
        pin = first.json()['pins']['rukita:11']
        self.assertEqual(pin['surroundings']['nearest_rail_stop_name'], 'Fatmawati')
        self.assertEqual(pin['roundtrip_minutes'], 28)
        self.assertGreater(len(calls), 0)
        asked = len(calls)
        second = client.post('/api/search', json=body).json()
        self.assertEqual((len(calls), second['telemetry']['cache_hit_rate']), (asked, 1.0))
        page = client.get('/?kantor_nama=Kantor&kantor_lat=-6.291&kantor_lon=106.801&radius_km=3&tampil=40')
        self.assertEqual(page.status_code, 200)
        self.assertIn('Rumah Contoh', page.text)


if __name__ == '__main__':
    unittest.main()
