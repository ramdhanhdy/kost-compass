"""One spelling for a street in an ad and on the map."""

import unittest

from kost_compass.ingest.streets import house_number, map_keys, street_keys


def exact(address):
    return street_keys(address).get('exact', [])


class StreetTests(unittest.TestCase):
    def test_an_ad_and_the_map_agree_on_one_spelling(self):
        for address, street in (
            ('Jl. Tebet Utara Dalam IF No. 2', 'Jalan Tebet Utara Dalam I F'),
            ('Jl.Tebet Timur Dalam IX-E No.30 Tebet Timur', 'Jalan Tebet Timur Dalam IX E'),
            ('Jl tebet timur dalam 7G', 'Jalan Tebet Timur Dalam VII G'),
            ('Jl. Pancoran Barat XIC, Jakarta Selatan', 'Jalan Pancoran Barat XI C'),
            ('Jl H Samali No.77', 'Jalan Haji Samali'), ('Jl. Barkah RT 12', 'Jalan K.H. Barkah'),
            ('Jl. Abuserin iv/23 RT 6', 'Jalan Abuserin IV'), ('jlharapan no 2', 'Jalan Harapan'),
            ('Jl. Raya Lenteng Agung No.25', 'Jalan Lenteng Agung Raya'), ('Jln taman setia budi no 19', 'Jalan Taman Setiabudi')):
            with self.subTest(address):
                self.assertTrue(map_keys(street) & set(exact(address)))

    def test_a_different_number_is_a_different_street(self):
        self.assertFalse(map_keys('Jalan Tebet Timur Dalam IX') & set(exact('Jl. Tebet Timur Dalam IX E No. 8')))
        self.assertFalse(map_keys('Jalan Tebet Timur Dalam I I') & set(exact('Jl. Tebet Timur Dalam XI')))

    def test_districts_and_a_bare_house_number_come_off_the_end(self):
        self.assertIn('kenanga', exact('Jl. Kenanga Pondok Labu Cilandak Jakarta Selatan'))
        self.assertIn('asembarisraya', exact('Jalan Asem Baris Raya 12, Kebon Baru'))
        self.assertEqual(exact('Jl. Kemang Timur No. 3')[0], 'kemangtimur')  # a district name can be the street

    def test_an_alley_needs_its_street_to_place_a_kost(self):
        found = street_keys('Jl Guru Mughni GG Kembang No.13')
        self.assertIn('gurumughnigangkembang', found['exact'])
        self.assertIn('gurumughni', found['wide'])
        self.assertIn('gangkembang', found['hint'])
        self.assertNotIn('exact', street_keys('Gg. Mangga rt 10/5 no 39'))

    def test_a_place_name_without_a_number_is_not_a_street(self):
        self.assertEqual((street_keys('Cikoko Pancoran'), street_keys('kalibata')), ({}, {}))
        self.assertEqual(list(street_keys('Gunung Balong')), ['hint'])
        self.assertIn('pondokjaya 3', exact('Pondok Jaya 3 Nomor 1A'))

    def test_a_range_at_the_end_is_a_house_number(self):
        self.assertEqual([house_number(a) for a in ('Jalan Industri Raya 9-11', 'Jalan Melati 9')], ['9', None])

    def test_a_number_after_raya_is_a_house_number(self):
        self.assertEqual([house_number(a) for a in ('Jl. Otista Raya 82 A', 'Jl. Asem Baris Raya 12, Tebet', 'Jl. Matraman Raya Gang 5', 'Jl. Melati Raya 3 No. 8')],
                         ['82A', '12', None, '8'])

    def test_a_house_number_keeps_its_letter(self):
        self.assertEqual([house_number(a) for a in ('Jl X No.15 H RT09', 'no 4 RT 5', 'no.14a, cipete', 'Jl X')], ['15H', '4', '14A', None])

    def test_no_address_no_street(self):
        self.assertEqual((street_keys(None), street_keys('')), ({}, {}))


if __name__ == '__main__':
    unittest.main()
