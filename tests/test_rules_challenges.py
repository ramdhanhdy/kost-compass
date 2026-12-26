"""Handoff section 07 challenge table. All text below is invented test data."""

import unittest

from kost_compass.evidence import CONFLICTING, STATED, UNKNOWN, amount_idr, extract


def read(case: unittest.TestCase, text: str, field: str) -> list:
    """Findings of one field, after checking that every cited span slices back."""
    findings = extract(text)
    for item in findings:
        case.assertTrue(0 <= item.start < item.end <= len(text), item)
        case.assertEqual(text[item.start:item.end], item.quote, item)
    return [item for item in findings if item.field == field]


def one(case: unittest.TestCase, text: str, field: str):
    found = read(case, text, field)
    case.assertEqual(len(found), 1, f'{field} in {text!r}: {found}')
    return found[0]


class ChallengeTable(unittest.TestCase):
    def test_monthly_notations(self):
        for text in ('1,8jt/bln', '1.800.000 per bulan', '1800rb/bulan', 'Rp1.800.000/bulan',
                     'RP. 1.800.000,- PER BULAN', '1,8 JT / BLN.', 'harga 1,8juta\nper\nbulan',
                     '1.800rb tiap bulan', 'Sewa bulanan: Rp 1.800.000', '1800k/bln', 'IDR 1,800,000 perbulan'):
            with self.subTest(text=text):
                price = one(self, text, 'price')
                self.assertEqual((price.value, price.period, price.kind, price.status),
                                 (1_800_000, 'month', 'rent', STATED))

    def test_three_notations_together_agree(self):
        prices = read(self, '1,8jt/bln · 1.800.000 per bulan · 1800rb/bulan', 'price')
        self.assertEqual([(p.value, p.status) for p in prices], [(1_800_000, STATED)] * 3)

    def test_decimal_multiplier_needs_abbreviation(self):
        for text in ('1.8 jt/bln', '1.8JT/BLN', '1.8\njuta per bulan'):
            with self.subTest(text=text):
                self.assertEqual(one(self, text, 'price').value, 1_800_000)
        self.assertIsNone(amount_idr('1.8'))
        self.assertIsNone(amount_idr('1.800', 'jt'))

    def test_bare_grouped_number_is_not_guessed(self):
        for text in ('2.500', 'Harga 2.500', 'harga:\n2.500.', 'sewa 2,500'):
            with self.subTest(text=text):
                price = one(self, text, 'price')
                self.assertEqual((price.value, price.period, price.status), (None, None, UNKNOWN))
                self.assertIn(price.quote.rstrip('.')[-5:], ('2.500', '2,500'))

    def test_lower_bound(self):
        for text in ('Mulai 1,5 juta', 'MULAI DARI 1,5 JT!', 'mulai\n1.5jt', 'Start from Rp1.500.000',
                     'mulai dr 1500rb'):
            with self.subTest(text=text):
                price = one(self, text, 'price')
                self.assertEqual((price.value, price.kind, price.period, price.room),
                                 (1_500_000, 'lower_bound', None, None))
                self.assertEqual(price.start, 0)

    def test_annual_upfront_is_never_monthly(self):
        for text in ('18 juta/tahun, bayar di muka', '18JT PER TAHUN. DIBAYAR DIMUKA',
                     '18jt/thn\nbayar\ndi depan', 'Tahunan: Rp18.000.000 (bayar dimuka)'):
            with self.subTest(text=text):
                price = one(self, text, 'price')
                self.assertEqual((price.value, price.period), (18_000_000, 'year'))
                self.assertEqual(one(self, text, 'payment_terms').value, 'upfront')

    def test_promotion_then_normal(self):
        for text in ('1,7 jt tiga bulan pertama, normal 2,2 jt/bln',
                     '1,7JT 3 BULAN PERTAMA; NORMAL 2,2JT/BLN',
                     'Promo 1,7jt\n3 bln pertama, harga normal 2,2jt per bulan',
                     '3 bulan pertama 1,7 jt, selanjutnya 2,2 jt/bln'):
            with self.subTest(text=text):
                promo, normal = read(self, text, 'price')
                self.assertEqual((promo.value, promo.kind, promo.promo_months),
                                 (1_700_000, 'promo', 3))
                self.assertEqual((normal.value, normal.kind, normal.period, normal.status),
                                 (2_200_000, 'regular', 'month', STATED))

    def test_capped_electricity(self):
        for text in ('Gratis listrik sampai 100 kWh', 'GRATIS LISTRIK S/D 100KWH',
                     'gratis listik\nhingga 100 kwh', 'Listrik termasuk, maks. 100 kWh',
                     'termsuk listrik max 100 kwh'):
            with self.subTest(text=text):
                power = one(self, text, 'electricity')
                self.assertEqual((power.value, power.cap_kwh, power.status), ('capped', 100, STATED))
                self.assertIn('100', power.quote)

    def test_unreadable_cap_is_unknown(self):
        self.assertIsNone(one(self, 'Gratis listrik sampai 2 ampere', 'electricity').value)

    def test_excluded_electricity_included_water(self):
        for text in ('Belum termasuk listrik, air sudah include', 'BLM TERMASUK LISTRIK; AIR SDH INCLUDE',
                     'belum termasuk\nlistrik,\nair sudah\ninclude', 'Belum termsuk listrik. Air udah inklud!',
                     'Listrik belum, air termasuk', 'Listrik bayar sendiri, gratis air',
                     'belum termasuk listrik dan air sudah include'):
            with self.subTest(text=text):
                self.assertEqual(one(self, text, 'electricity').value, 'separate')
                self.assertEqual(one(self, text, 'water').value, 'included')

    def test_lists_share_one_marker(self):
        for text, expected in (('Listrik, air, dan wifi sudah termasuk', 'included'),
                               ('Harga belum termasuk listrik dan air', 'separate'),
                               ('Listrik & air diluar harga', 'separate')):
            with self.subTest(text=text):
                self.assertEqual(one(self, text, 'electricity').value, expected)
                self.assertEqual(one(self, text, 'water').value, expected)

    def test_trailing_marker_does_not_spread_over_a_comma_list(self):
        text = 'Listrik token, air gratis'
        self.assertEqual(read(self, text, 'electricity'), [])
        self.assertEqual(one(self, text, 'water').value, 'included')

    def test_utility_cap_amount_is_not_a_price(self):
        text = 'Listrik include maks Rp100rb'
        self.assertEqual(one(self, text, 'electricity').cap_idr, 100_000)
        self.assertEqual(read(self, text, 'price'), [])

    def test_amount_before_a_km_line_is_still_read(self):
        self.assertEqual(one(self, 'Rp2.500.000\nKM dalam', 'price').value, 2_500_000)

    def test_marker_on_next_line_belongs_to_that_line(self):
        text = 'Sudah termasuk air dan listrik\nBelum termasuk laundry'
        self.assertEqual(one(self, text, 'electricity').value, 'included')
        self.assertEqual(one(self, text, 'water').value, 'included')

    def test_hot_water_and_questions_claim_nothing(self):
        self.assertEqual(read(self, 'Sudah termasuk air panas', 'water'), [])
        self.assertIsNone(one(self, 'Apakah listrik termasuk?', 'electricity').value)
        self.assertEqual(read(self, 'listrik token', 'electricity'), [])

    def test_bathroom_stays_with_its_room_type(self):
        for text in ('KM dalam untuk deluxe, reguler KM luar', 'km DALAM utk Deluxe; Regular km LUAR',
                     'Kamar mandi dalam (deluxe)\nReguler: kamar mandi luar',
                     'Tipe Deluxe:\nK.M. dalam\nTipe Reguler:\nK.M. luar',
                     'KM dalam deluxe, KM luar reguler'):
            with self.subTest(text=text):
                claims = read(self, text, 'bathroom')
                self.assertEqual({(c.room, c.value, c.status) for c in claims},
                                 {('deluxe', 'inside', STATED), ('reguler', 'outside', STATED)})

    def test_ambiguous_bathroom_is_unknown(self):
        for text in ('KM dalam/luar', 'Tidak ada KM dalam'):
            with self.subTest(text=text):
                self.assertIsNone(one(self, text, 'bathroom').value)
        self.assertEqual(read(self, '2 km dalam perjalanan', 'bathroom'), [])

    def test_deposit_multiple_of_unambiguous_rent(self):
        for text in ('Sewa 2jt/bln. Deposit 1x sewa', 'DEPOSIT 1 X SEWA, 2JT PER BULAN',
                     'Rp2.000.000/bulan\nuang jaminan\nsatu bulan sewa'):
            with self.subTest(text=text):
                deposit = one(self, text, 'deposit')
                self.assertEqual((deposit.value, deposit.multiple, deposit.refundable),
                                 (2_000_000, 1, None))
                self.assertIn('2', text[slice(*deposit.basis)])

    def test_deposit_multiple_without_clear_base_is_unknown(self):
        for text in ('Deposit 1x sewa', 'Mulai 1,5 juta. Deposit 1x sewa', '18jt/tahun, deposit 1x sewa',
                     '1,7jt 3 bulan pertama, normal 2,2jt/bln, deposit 1x sewa',
                     '2jt/bln atau 2,5jt/bln, deposit 1x sewa'):
            with self.subTest(text=text):
                deposit = one(self, text, 'deposit')
                self.assertEqual((deposit.value, deposit.multiple), (None, 1))

    def test_deposit_amounts_and_refundability(self):
        deposit = one(self, 'Deposit Rp500.000 dikembalikan', 'deposit')
        self.assertEqual((deposit.value, deposit.refundable), (500_000, True))
        self.assertEqual(one(self, 'deposit: 500rb (tidak dikembalikan)', 'deposit').refundable, False)
        self.assertEqual(one(self, 'Tanpa deposit', 'deposit').value, 0)
        self.assertIsNone(one(self, 'Ada deposit', 'deposit').value)
        self.assertEqual(read(self, 'Deposit 500rb', 'price'), [])

    def test_full_room_with_waitlist(self):
        for text in ('Kamar penuh, bisa waiting list', 'KAMAR FULL. BISA WAITINGLIST',
                     'kamar sudah\npenuh, bisa wait-list'):
            with self.subTest(text=text):
                self.assertEqual(one(self, text, 'vacancy').value, 'full')
                self.assertEqual(one(self, text, 'waitlist').value, 'offered')
        self.assertEqual(read(self, 'Bisa waiting list', 'vacancy'), [])
        self.assertEqual(read(self, 'Kamar full furnished', 'vacancy'), [])
        self.assertEqual(one(self, 'Masih ada 2 kamar kosong', 'vacancy').value, 'available')

    def test_distance_is_a_claim_only(self):
        for text in ('Dekat MRT, 5 menit', 'DEKAT MRT - 5 MNT', 'deket MRT\n5 menit', 'Dkt MRT (5 min)'):
            with self.subTest(text=text):
                claim = one(self, text, 'distance_claim')
                self.assertEqual((claim.value, claim.unit, claim.label, claim.mode),
                                 (5, 'minutes', 'MRT', None))
        claim = one(self, '1,5 km dari Stasiun Contoh', 'distance_claim')
        self.assertEqual((claim.value, claim.unit), (1500, 'meters'))
        self.assertEqual(read(self, '1.500 m dari Halte Contoh', 'price'), [])

    def test_electricity_conflict_is_kept_on_both_sides(self):
        for text in ('Listrik termasuk ... token bayar sendiri', 'LISTRIK INCLUDE. TOKEN BAYAR SENDIRI!',
                     'listrik sudah\ntermasuk, token\nbayar sendiri'):
            with self.subTest(text=text):
                claims = read(self, text, 'electricity')
                self.assertEqual([(c.value, c.status) for c in claims],
                                 [('included', CONFLICTING), ('separate', CONFLICTING)])

    def test_room_or_time_distinction_resolves_conflict(self):
        for text in ('Deluxe listrik termasuk, reguler token bayar sendiri',
                     'Listrik gratis 3 bulan pertama, setelahnya token bayar sendiri'):
            with self.subTest(text=text):
                self.assertNotIn(CONFLICTING, [c.status for c in read(self, text, 'electricity')])

    def test_conflicting_rents(self):
        prices = read(self, 'Sewa 2jt/bln. Harga 2,4jt per bulan', 'price')
        self.assertEqual([p.status for p in prices], [CONFLICTING, CONFLICTING])

    def test_extra_charge_is_not_rent(self):
        text = 'Sewa 1,8jt/bln + 150rb listrik, parkir motor 100rb/bln'
        self.assertEqual([p.value for p in read(self, text, 'price')], [1_800_000])
        self.assertEqual([(c.label, c.value) for c in read(self, text, 'other_charge')],
                         [('listrik', 150_000), ('parkir', 100_000)])

    def test_range_and_approximate_are_unknown(self):
        for text in ('1,5 - 2 juta', 'sekitar 1,5jt/bln'):
            with self.subTest(text=text):
                self.assertIsNone(one(self, text, 'price').value)

    def test_offsets_count_code_points(self):
        price = one(self, '🏠 Kost contoh — 1,8jt/bln', 'price')
        self.assertEqual(price.quote, '1,8jt/bln')

    def test_phone_like_and_unit_numbers_are_not_money(self):
        self.assertEqual(extract('Listrik 1300 VA, luas 3x4 m, lantai 2'), [])


if __name__ == '__main__':
    unittest.main()
