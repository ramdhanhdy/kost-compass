"""Facilities, rules, sizes and photos come out in the same words whatever the site."""

import unittest

from kost_compass.ingest.connectors.unpackers import unpacker_for
from kost_compass.ingest.details import pictures, room_size, ticked, worded
from tests.ingest import pages
from tests.ingest.pages import attribute


class DetailTests(unittest.TestCase):
    def test_only_ticked_boxes_count(self):
        facts, _ = ticked([attribute('AIR_CONDITIONER', 'AC'), attribute('TELEVISION', 'TV', False)])
        self.assertEqual(facts, {'ac': ''})

    def test_a_bed_is_named_and_a_rule_about_extra_beds_is_not_a_bed(self):
        extra = attribute('ADDITIONAL_TENANT_EXTRA_BED', 'Penghuni perlu membawa extra bed sendiri')
        for bed in (attribute('QUEEN_BED_160', 'Queen Bed 160x200 cm'), attribute('SINGLE_BED', 'Single Bed')):
            with self.subTest(bed['name']):
                facts, _ = ticked([bed, extra])
                self.assertTrue(facts['bed'].startswith(('Kasur queen 160', 'Kasur single')))
        self.assertEqual(ticked([extra, attribute('BED_COVER', 'Selimut')])[0], {})

    def test_a_window_to_the_outside_wins(self):
        both = [attribute('WINDOW_OUTSIDE', 'Luar'), attribute('WINDOW_INSIDE', 'Dalam')]
        self.assertEqual(ticked(both)[0], ticked(both[::-1])[0])

    def test_amounts_are_kept_short(self):
        facts, _ = ticked([attribute('SERVICE_LAUNDRY', 'Laundry', note='12 Kg/ bulan'), attribute('SERVICE_CLEANING', 'Cleaning', note='3x/ minggu'),
                           attribute('PARKING_CAR', 'Parkir', note='Silahkan kontak via Whatsapp')], shared=True)
        self.assertEqual(facts, {'laundry': '12 kg/bulan', 'cleaning': '3x/minggu', 'car': ''})

    def test_rules_use_one_wording(self):
        _, rules = ticked([
            attribute('GUEST_ALLOWED', 'Bertamu', note='Maksimal jam 10 malam, tamu lawan jenis dilarang masuk kamar'),
            attribute('GUEST_STAYOVER_ALLOWED', 'Menginap', note='Maksimal 3 hari, setelah itu Rp50.000/malam. Hanya teman sesama jenis.'),
            attribute('24_HOUR_ACCESS', 'Akses 24 jam', note='Maksimal jam 11 malam')], shared=True)
        self.assertEqual(rules, {'guest': 'Sampai pukul 22.00, lawan jenis tidak boleh masuk kamar',
                                 'stay': 'Gratis sampai 3 hari, lalu Rp50.000/malam. Hanya sesama jenis atau keluarga kandung'})

    def test_prose_knows_a_denial(self):
        room, shared, rules = worded('AC\nKm mandi dalam tanpa air panas\nTidak ada parkir motor\nWifi\nTidak untuk Pasutri\nAda Jam Malam')
        self.assertEqual((set(room), set(shared), set(rules)), ({'ac', 'bath'}, {'wifi'}, {'nocouple', 'curfew'}))

    def test_no_curfew_is_not_a_curfew(self):
        self.assertEqual(worded('Tidak ada jam malam')[2], {'open': ''})

    def test_size_is_the_room_not_the_bed(self):
        self.assertEqual(room_size('Kasur 120x200 cm'), None)
        self.assertEqual(room_size('luas kamar 3x3,5 meter'), '3\u00a0×\u00a03,5\u00a0m')
        self.assertEqual(room_size('', '22.4'), '22,4\u00a0m²')
        self.assertIsNone(room_size('', '0'))

    def test_only_pictures(self):
        self.assertEqual(pictures([{'type': 'VIDEO', 'url': 'v'}, {'type': 'IMAGE', 'url': 'a', 'label': 'Dapur'}, {'type': 'IMAGE', 'url': 'b', 'label': ''}]),
                         [{'u': 'a', 'l': 'Dapur'}, {'u': 'b'}])

    def test_every_site_gives_details_for_the_building_and_each_room(self):
        for source, page in pages.PAGES.items():
            with self.subTest(source):
                data = unpacker_for(source).unpack(page.encode(), url=pages.URLS[source]).extracted_json
                self.assertEqual(set(data['building']['details']), {'shared', 'rules', 'photos'})
                self.assertTrue(all(set(room['details']) == {'has', 'size', 'photos'} for room in data['rooms']))


if __name__ == '__main__':
    unittest.main()
