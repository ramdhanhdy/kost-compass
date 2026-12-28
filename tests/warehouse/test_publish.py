"""The files the public app reads."""

import json
import tempfile
import unittest
from pathlib import Path

from kost_compass.ingest.connectors.unpackers.sites import shared_photo
from kost_compass.publish import buildings, card_photo, details, page_photo, plain_name, public_link, publish, well_placed


def offer(**changes):
    return {'building': 'b1', 'name': 'Kost Contoh', 'label': 'A', 'gender': 'putri', 'area': 'Tebet', 'city': 'Jakarta Selatan',
            'lat': -6.2300001, 'lon': 106.85, 'photo_url': None, 'rent': 1_500_000, 'electricity': 'separate', 'bath': True,
            'state': 'available', 'rail_m': 400, 'brt_m': None, 'url': 'https://contoh.id/a'} | changes


class PublishTests(unittest.TestCase):
    def test_rooms_share_one_building_and_silence_stays_silent(self):
        found = buildings([offer(lat=None, lon=None, rail_m=None, area='tebet timur'), offer(label='B', electricity='unknown', gender=None, bath=None)])
        self.assertEqual(len(found), 1)
        building = found[0]
        self.assertEqual((building['lat'], building['area'], building['rail_m'], len(building['rooms'])), (-6.23, 'Tebet', 400, 2))
        self.assertIs(building['rooms'][0]['electricity'], False)
        self.assertEqual(set(building['rooms'][1]), {'name', 'rent', 'state'})
        self.assertNotIn('brt_m', building)

    def test_a_building_the_map_cannot_show_is_left_out(self):
        self.assertEqual(buildings([offer(lat=None, lon=None)]), [])

    def test_a_pin_far_from_the_real_place_is_left_out(self):
        pin = {'pin_lat': offer()['lat'], 'pin_lon': offer()['lon']}
        self.assertEqual(well_placed([offer()], {'b1': {'metres': 1066} | pin}), [])
        self.assertEqual(len(well_placed([offer()], {'b1': {'metres': 90} | pin})), 1)
        self.assertEqual(len(well_placed([offer()], {'b1': {'metres': 1066} | pin | {'pin_lat': pin['pin_lat'] + 0.01}})), 1)  # corrected since
        self.assertEqual(len(well_placed([offer()], {})), 1)

    def test_photos_are_asked_for_at_card_size(self):
        self.assertEqual(card_photo('https://images.rukita.co/a.jpg?tr=c-at_max%2Cw-1200'), 'https://images.rukita.co/a.jpg?tr=w-256,h-256,fo-auto')
        self.assertIn('/rs:fill:256:256/', card_photo('https://img.pinhome.id/unsafe/rs:fit:1200:630/plain/a.jpg'))
        self.assertEqual(card_photo('https://media.coveliving.io/1/conversions/A-medium.jpg'), 'https://media.coveliving.io/1/conversions/A-small.jpg')
        sewa = 'https://sgp1.digitaloceanspaces.com/www.sewakost.com-1/listings/05-2026/ad1/kamar-9_large'
        self.assertEqual((card_photo(sewa + '.webp'), card_photo(sewa + '.jpg')), (sewa.removesuffix('_large') + '.webp', sewa + '.jpg'))
        self.assertIsNone(card_photo(None))

    def test_contact_details_do_not_reach_the_page(self):
        site = 'https://www.sewakost.com/kost/jakarta/jakarta-selatan/'
        self.assertEqual(public_link(site + 'kosan-strategis-080000000000-189499/'), site + 'kosan-strategis-189499/')
        self.assertEqual(public_link(site + 'kos-ph-wa-0800-0000-0000-185481/'), site + 'kos-ph-185481/')
        self.assertEqual(public_link(site + 'kost-asia-baru-40a-201528/'), site + 'kost-asia-baru-40a-201528/')
        self.assertEqual((plain_name('Mangga [AKUN] Kost'), plain_name(None)), ('Mangga Kost', 'Kost'))

    def test_only_a_real_picture_link_is_a_photo(self):
        tag = '<meta property="og:image" content="{}">'.format
        self.assertEqual(shared_photo(tag('https://contoh.id/a.jpg?x=1&amp;y=2')), 'https://contoh.id/a.jpg?x=1&y=2')
        self.assertEqual(shared_photo('<meta content="https://contoh.id/a.webp" property="og:image"/>'), 'https://contoh.id/a.webp')
        for bad in (tag('https://contoh.id/index.html'), tag('javascript:alert(1)'), '<html></html>'):
            self.assertIsNone(shared_photo(bad))

    def test_details_follow_the_order_of_the_rooms(self):
        first = offer(source='rukita', text='Listrik token\nDeposit sebesar 50% dari biaya sewa bulanan', deposit=None, min_months=None,
                      rail_name='Tebet', minimarket_m=2600,
                      building_details={'shared': {'wifi': '', 'cctv': ''}, 'rules': {'open': ''}, 'photos': [{'u': 'lobby'}]},
                      room_details={'has': {'ac': ''}, 'size': '9\u00a0m²', 'photos': [{'u': 'bed'}]})
        second = first | {'label': 'B', 'bath': False, 'text': '', 'deposit': 300_000, 'min_months': 3,
                          'building_details': {'shared': {}, 'rules': {'curfew': ''}, 'photos': [{'u': 'lobby'}]},
                          'room_details': {'has': {'bath': ''}, 'size': None, 'photos': []}}
        page = details([first, second], buildings([first, second]), {'b1': {'rating': 4.5, 'reviews': 12, 'google': 'Kost Contoh'}},
                       {'b1': [{'topic': 'water', 'mentions': 2, 'last': '2026-05', 'of': 5}]})['b1']
        self.assertEqual([(r['deposit'], r.get('min_months'), r['has']) for r in page['rooms']],
                         [(750_000, None, {'ac': '', 'bath': ''}), (300_000, 3, {})])
        self.assertEqual((page['rules'], page['photos'], page['rating']), ({'curfew': ''}, [{'u': 'lobby'}], 4.5))
        self.assertEqual(page['near'], [['rail', 'Tebet', 400]])  # 2.6 km away is not around the kost
        self.assertEqual(page['rooms'][0]['value']['rating']['score'], 75)
        self.assertNotIn('text', page['rooms'][0])
        self.assertEqual((page['reviews'], page['checks'][0]['topic']), (12, 'water'))

    def test_gallery_photos_are_asked_for_at_page_size(self):
        self.assertEqual(page_photo('https://images.rukita.co/a.jpg'), 'https://images.rukita.co/a.jpg?tr=w-1000')
        self.assertIn('/rs:fit:1000:750/', page_photo('https://img.pinhome.id/unsafe/rs:fit:720:480/plain/a.jpg'))

    def test_an_empty_warehouse_keeps_the_last_file(self):
        class Empty:
            description = ()

            def execute(self, sql):
                return self

            def fetchall(self):
                return []

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'listings.json'
            target.write_text(json.dumps({'at': 'before'}), encoding='utf-8')
            with self.assertRaises(ValueError):
                publish(Empty(), target)
            self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'at': 'before'})


if __name__ == '__main__':
    unittest.main()
