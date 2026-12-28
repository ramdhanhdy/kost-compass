"""Each site's page becomes the raw rooms the warehouse stages."""

import unittest

from kost_compass.ingest.connectors.unpackers.sites import _pinhome_name
from kost_compass.ingest.connectors import RegistrySourceCollector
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

    def test_pinhome_says_who_how_many_and_since_when(self):
        def one(**page):
            capture = read('pinhome', pages.pinhome(**page)).extracted_json
            return capture['building'] | {f'room_{key}': value for key, value in capture['rooms'][0].items()}
        ad = one(name='Kost Rumah Nini Tipe B Cilandak Barat Lokasi Strategis di jalan Tumaritis no 4A', address='jalan Tumaritis no 4A',
                 state='Sisa 2 Kamar', kind='Kost Putri', about='Dekat MRT')
        self.assertEqual([ad[key] for key in ('title', 'room_label', 'room_gender_raw', 'room_availability_raw', 'changed_on', 'house_number')],
                         ['Kost Rumah Nini', 'Tipe B', 'Putri', 'Sisa 2 Kamar', '2026-12-01', '4A'])
        self.assertIn('tumaritis', ad['streets']['exact'])
        self.assertEqual(one(kind='Kost Campur')['room_gender_raw'], 'PRIA')  # the form's default, against the owner's own words
        self.assertEqual(one(name='Kost Ar Em 1 Tebet Tipe 1 Ar Em 1 Tebet')['title'], 'Kost Ar Em 1 Tebet')
        self.assertEqual(one(name='Kost Strategis Murah Dekat Kokas')['title'], 'Kost Strategis Murah Dekat Kokas')  # nothing but sales talk

    def test_a_results_page_dates_the_ads(self):
        def card(slug, day):
            return ('"href":[0,"/kost/kamar/%s"],"id":[0,1],"lastModifiedAt":[0,"%sT10:00:00Z"]' % (slug, day)).replace('"', '&quot;')
        found = RegistrySourceCollector('pinhome')._changed((card('kost-a', '2026-12-20') + card('kost-b', '2025-06-11')).encode())
        self.assertEqual(found, {'/kost/kamar/kost-a': {'changed_on': '2026-12-20'}})  # the site touched every ad on the other day

    def test_an_ad_without_a_name_is_called_after_its_street(self):
        self.assertEqual(_pinhome_name('Disewakan Kost', 'Jalan Haji Ung RT 11 RW 2 No 362')[0], 'Kost Jalan Haji Ung')
        self.assertEqual(_pinhome_name('Kost Melia', 'Jalan Haji Ung No 362')[0], 'Kost Melia')
        self.assertEqual(_pinhome_name('Kost Ibu Fariha No Type Khusus Cewe di Condet', '')[0], 'Kost Ibu Fariha')
        self.assertEqual(_pinhome_name('Kost Indrakilla 1 .', '')[0], 'Kost Indrakilla 1')

    def test_a_name_said_twice_is_kept_once(self):
        self.assertEqual(_pinhome_name('Kost Khadijah Khadijah Kost Murah', '')[0], 'Kost Khadijah')
        self.assertEqual(_pinhome_name('Kost Kura Kura Hijau Standar', '')[0], 'Kost Kura Kura Hijau')
        self.assertEqual(_pinhome_name('Kost Tipe Tipe 1 Kost Zakky Tebet', ''), ('Kost Zakky Tebet', 'Tipe 1'))

    def test_each_city_has_its_own_results_pages(self):
        self.assertEqual(RegistrySourceCollector('pinhome', city='jakarta-pusat').query_or_seed_url, 'https://www.pinhome.id/kost/kota-jakarta-pusat-91')
        self.assertEqual(RegistrySourceCollector('sewakost').query_or_seed_url, 'https://www.sewakost.com/kost/jakarta/jakarta-selatan/')
        with self.assertRaises(ValueError):
            RegistrySourceCollector('rukita', city='bandung')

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

    def test_sewakost_ads_are_dated_by_their_photo_folder_or_number(self):
        def changed(page, number=201949):
            url = f'https://www.sewakost.com/kost/jakarta/jakarta-pusat/kos-{number}/'
            return unpacker_for('sewakost').unpack(page.encode(), url=url).extracted_json['building']['changed_on']
        photo = '<img src="https://cdn.contoh.id/listings/02-2022/ad7/kamar_large.webp">'
        self.assertEqual(changed(pages.sewakost() + photo), '2022-02-01')
        self.assertEqual(changed(pages.sewakost(), 1394), '2024-11-01')
        self.assertIsNone(changed(pages.sewakost()))

    def test_sewakost_weekly_price_in_the_box(self):
        about = '\u2022 Harian : Rp 300.000,- \u2022 Mingguan : Rp 1.500.000 \u2022 Bulanan : Rp 4.500.000'
        self.assertEqual(rooms('sewakost', pages.sewakost('Rp 1.500.000', about=about))[0]['period_raw'], 'minggu')
        self.assertIsNone(rooms('sewakost', pages.sewakost('Rp 4.500.000', about=about))[0]['period_raw'])

    def test_sewakost_daily_price_written_short(self):
        about = 'Terima kos harian 100rb AC, 850rb perbln'
        self.assertEqual(rooms('sewakost', pages.sewakost('Rp 100.000', about=about))[0]['period_raw'], 'hari')
        self.assertIsNone(rooms('sewakost', pages.sewakost('Rp 850.000', about=about))[0]['period_raw'])

    def test_sewakost_price_with_a_zero_too_many(self):
        self.assertEqual(rooms('sewakost', pages.sewakost('Rp 17.000.000', about='Rp1.700.000 / bulan'))[0]['price_raw'], 'Rp 1.700.000')
        parking = pages.sewakost('Rp 3.500.000', about='Parkir mobil 350.000/bulan')
        self.assertEqual(rooms('sewakost', parking)[0]['price_raw'], 'Rp 3.500.000')

    def test_pinhome_price_of_a_whole_house_is_not_a_rent(self):
        self.assertIsNone(rooms('pinhome', pages.pinhome(about='Rp45.000.000/tahun (sewa langsung 5 kamar)'))[0]['price_raw'])
        self.assertIsNotNone(rooms('pinhome')[0]['price_raw'])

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
