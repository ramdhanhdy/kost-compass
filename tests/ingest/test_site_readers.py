"""Each site's page becomes the raw rooms the warehouse stages."""

import unittest

from kost_compass.ingest.connector import SchemaDrift
from kost_compass.ingest.connectors.unpackers import unpacker_for
from tests.ingest import pages


def read(source, page=None, **options):
    return unpacker_for(source).unpack((page or pages.PAGES[source]).encode(), url=pages.URLS[source], **options)


def rooms(source, page=None):
    return read(source, page).extracted_json['rooms']


class SiteReaderTests(unittest.TestCase):
    def test_every_room_of_a_building_is_read_at_its_own_price(self):
        found = rooms('rukita')
        self.assertEqual([(r['key'], r['price_raw'], r['promo_raw'], r['availability_raw']) for r in found], [
            ('11', '5500000', None, 'available'), ('12', '4850000', '4500000', 'full'),
            ('13', '5000000', None, 'available')])
        self.assertIn('Tersedia mulai 2027-01-02', found[2]['text'])

    def test_a_neighbour_never_lends_its_price_or_pin(self):
        building = read('rukita').extracted_json['building']
        self.assertEqual((building['lat_token'], building['lon_token']), ('-6.29', '106.80'))
        self.assertNotIn('1600000', [r['price_raw'] for r in rooms('rukita')])

    def test_text_stored_by_reference_is_found_and_redacted(self):
        text = rooms('rukita')[0]['text']
        self.assertIn('Kost tenang.', text)
        self.assertNotIn('0812', text)
        self.assertNotIn('$50', text)

    def test_unticked_electricity_is_a_statement(self):
        self.assertIn('Listrik token, tidak termasuk listrik', rooms('rukita')[0]['text'])
        self.assertIn('Termasuk air', rooms('infokost')[0]['text'])

    def test_cove_takes_the_shortest_term(self):
        room, = rooms('cove')
        self.assertEqual((room['price_raw'], room['promo_raw'], room['availability_raw'], room['gender_raw']),
                         ('2000000', '1600000', 'full', 'female-exclusive'))
        self.assertIn('Kamar mandi luar', room['text'])

    def test_pinhome_pin_and_description(self):
        capture = read('pinhome')
        building, room = capture.extracted_json['building'], capture.extracted_json['rooms'][0]
        self.assertEqual((building['lat_token'], building['lon_token']), ('-6.2851', '106.8112'))
        self.assertEqual((building['title'], room['gender_raw'], room['min_months_raw']), ('Kost Contoh', 'PRIA', '1'))
        self.assertIn('MIN KOS 3 BLN', room['text'])
        self.assertNotIn('Karir', room['text'])

    def test_a_district_centre_is_not_a_pin(self):
        capture = read('pinhome', pages.pinhome('(-6.2845', '106.8001)'))
        self.assertFalse(capture.has_coordinate_tokens)
        self.assertIn('pin_is_district_centre', capture.parse_warnings)

    def test_sewakost_fields(self):
        room, = rooms('sewakost')
        self.assertEqual((room['key'], room['price_raw'], room['period_raw'], room['gender_raw']),
                         ('201949', 'mulai Rp 1.500.000', None, 'Kost Putri'))
        self.assertNotIn('0812', room['text'])
        self.assertIsNone(rooms('sewakost', pages.sewakost('Hubungi'))[0]['price_raw'])
        self.assertIn('Kamar mandi luar', room['text'])
        self.assertNotIn('bath', room['details']['has'])

    def test_sewakost_is_titled_by_its_own_name(self):
        def title(own):
            page = pages.sewakost() + f'<div id="df_field_nama_kost"><div class="value">{own}</div></div><!-- field output tpl end -->'
            return read('sewakost', page).extracted_json['building']['title']
        self.assertEqual((title('Wirya Residence'), title('Kost Putri'), title('None')), ('Wirya Residence', 'Kos Bu Contoh', 'Kos Bu Contoh'))

    def test_sewakost_weekly_price_in_the_box(self):
        about = '\u2022 Harian : Rp 300.000,- \u2022 Mingguan : Rp 1.500.000 \u2022 Bulanan : Rp 4.500.000'
        self.assertEqual(rooms('sewakost', pages.sewakost('Rp 1.500.000', about=about))[0]['period_raw'], 'minggu')
        self.assertIsNone(rooms('sewakost', pages.sewakost('Rp 4.500.000', about=about))[0]['period_raw'])

    def test_mamikos_visible_text(self):
        room, = rooms('mamikos')
        self.assertEqual((room['price_raw'], room['promo_raw'], room['availability_raw'], room['gender_raw']),
                         ('Rp950.000', 'Rp845.500', 'available', 'Putra'))
        room, = rooms('mamikos', pages.mamikos('Rp3.425.000\n/bulan', 'Ikut Daftar Tunggu').replace('Tersisa 3 kamar', ''))
        self.assertEqual((room['price_raw'], room['promo_raw'], room['availability_raw']), ('Rp3.425.000', None, 'full'))

    def test_a_changed_page_is_drift_not_an_empty_listing(self):
        for source in pages.PAGES:
            with self.subTest(source), self.assertRaises(SchemaDrift):
                read(source, '<html><h2>Situs baru</h2></html>')

    def test_provider_markdown_admits_what_was_lost(self):
        capture = read('rukita', '# Rumah\nRp 2.300.000, WA 081234567890', payload_format='provider_markdown')
        self.assertFalse(capture.has_structured_price_box or capture.has_coordinate_tokens)
        self.assertIn('structured_data_lost', capture.parse_warnings)
        self.assertNotIn('0812', capture.extracted_json['rooms'][0]['text'])


if __name__ == '__main__':
    unittest.main()
