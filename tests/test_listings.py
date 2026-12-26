"""Collected listings: rows to offers, and the app over them. Every row here is invented."""

import json
import tempfile
import unittest
from pathlib import Path

from kost_compass.contracts import ContractError, verify_span
from kost_compass.decision import compare_offers, sensitivity_grid
from kost_compass.ingest.listings import bundle_from_row, read_listings, shareable
from kost_compass.web import present
from kost_compass.web.state import load_state, scenario_from_params


def row(offer_id='X1', **changes):
    return {'id': offer_id, 'source': 'mamikos', 'url': f'https://example.invalid/{offer_id}',
            'observed_at': '2026-12-26T12:00:00+00:00', 'title': f'Kost Contoh {offer_id}', 'area': 'Tebet',
            'lat': -6.23, 'lon': 106.85, 'precision': 'property', 'box': 'Rp1.500.000 /bulan', 'price_idr': 1_500_000,
            'price_period': 'month', 'price_period_stated': True, 'from_price': False, 'promo_idr': None,
            'minimum_months': None, 'gender': None, 'text': 'Kamar mandi dalam. Wifi.', 'also': []} | changes


def charge(bundle, category):
    return next((c for c in bundle.offer.charges if c.category == category), None)


class RowTests(unittest.TestCase):
    def test_every_claim_cites_its_text(self):
        bundle = bundle_from_row(row(text='AC, wifi, listrik token. Deposit Rp500.000. Akses 24 jam. Parkir motor.'))
        self.assertGreater(len(bundle.claims), 5)
        for claim in bundle.claims:
            self.assertEqual(verify_span(claim.evidence_ref, bundle.texts[0].text), claim.raw_value)

    def test_electricity_wording(self):
        for text, treatment, status in (
                ('Daya listrik : 1300 VA (Token)', 'payable', 'unknown'),
                ('Tidak termasuk listrik', 'payable', 'unknown'),
                ('Termasuk internet/wifi, air, listrik', 'included', 'observed'),
                ('Listrik dan air sudah termasuk', 'included', 'observed'),
                ('Listrik token. Harga termasuk listrik.', 'payable', 'conflicting'),
                ('listrik token, listrik untuk air free', 'payable', 'unknown')):
            with self.subTest(text):
                found = charge(bundle_from_row(row(text=text)), 'electricity')
                self.assertEqual((found.treatment, found.status, found.amount_idr), (treatment, status, None))
        self.assertIsNone(charge(bundle_from_row(row(text='Dekat halte.')), 'electricity'))

    def test_deposit_amount_or_share_of_rent(self):
        for text, amount, status in (('Deposit: 500rb', 500_000, 'observed'), ('Deposit Rp500.000 kamar', 500_000, 'observed'), ('Deposit sebesar 50% dari sewa', 750_000, 'inferred'),
                                     ('Deposit sebesar biaya sewa bulanan', 1_500_000, 'inferred')):
            with self.subTest(text):
                found = charge(bundle_from_row(row(text=text)), 'deposit')
                self.assertEqual((found.amount_idr, found.status), (amount, status))
        self.assertIsNone(charge(bundle_from_row(row(text='Deposit: ...')), 'deposit'))

    def test_wordings_found_by_a_second_reader(self):
        for text, treatment, status in (
                ('Token masing-masing kamar', 'payable', 'unknown'),
                ('Electricity not included', 'payable', 'unknown'),
                ('Electricity included', 'included', 'observed'),
                ('Listrik dan air: [Termasuk biaya sewa kamar]', 'included', 'observed')):
            with self.subTest(text):
                found = charge(bundle_from_row(row(text=text)), 'electricity')
                self.assertEqual((found.treatment, found.status), (treatment, status))
        for text in ('Listrik dan air: [Termasuk biaya sewa kamar/tidak]',  # template left unfilled
                     'Listrik dan air: Termasuk sewa namun tdk bebas pemakaian'):
            with self.subTest(text):
                self.assertIsNone(charge(bundle_from_row(row(text=text)), 'electricity'))

    def test_bathroom_wording(self):
        for text, present in (('Km mandi DALAM tanpa air panas', True), ('Private bathroom', True),
                              ('Kamar Mandi Terhubung', True), ('K.Mandi Luar', False),
                              ('Kamar mandi dan dapur diluar', False), ('Kamar mandi disebelahnya (luar)', False),
                              ('Kamar Mandi Dalam\n Tidak', False), ('kamar mandi dalam atau luar', None),
                              ('Fasilitas umum: 2 kamar mandi', None)):
            with self.subTest(text):
                facts = {f.facility: f.present for f in bundle_from_row(row(text=text)).room_type.facilities}
                self.assertEqual(facts.get('private_bathroom'), present)

    def test_full_means_no_vacancy(self):
        for text, state in (('FASILITAS KAMAR\nFull Size Bed 120x200 cm', 'unknown'), ('Kamar Full Furnished', 'unknown'),
                            ('Kamar full AC', 'unknown'), ('Maaf, kamar penuh.', 'full'), ('Kamar sudah full', 'full'),
                            ('Tersedia ruang jemur', 'unknown'), ('Bangunan baru tersedia 14 kamar', 'unknown'),
                            ('Kamar kosong bisa diisi sendiri', 'unknown'), ('Tersedia 5 kamar kosong', 'available'),
                            ('KAMAR ADA KOSONG SISA 2', 'available'), ('Ada satu Kamar Kost Kosong', 'available')):
            with self.subTest(text):
                self.assertEqual(bundle_from_row(row(text=text)).offer.availability.state, state)

    def test_deposit_decimals_and_none(self):
        for text, amount in (('Deposit: Rp1.5jt', 1_500_000), ('Deposit 1,25 juta', 1_250_000),
                             ('Deposit (refundable) Rp 500.000', 500_000), ('Deposit: 0', 0),
                             ('Deposit: (tidak ada)', 0),
                             ('deposit/jaminan (1 x di awal kontrak) sebesar 100rb', 100_000)):
            with self.subTest(text):
                self.assertEqual(charge(bundle_from_row(row(text=text)), 'deposit').amount_idr, amount)
        self.assertEqual(charge(bundle_from_row(row(text='Deposit (refundable) Rp 500.000')), 'deposit').refundable, 'refundable')

    def test_longer_minimum_stay_in_the_text_wins(self):
        box = 'Rp1.500.000 /bulan Minimum sewa 1 bulan'
        for changes, months, status in (({'text': 'MIN KOS 3 BLN.'}, 3, 'observed'),
                                        ({'text': 'Min. kos 3 bln.', 'box': box, 'minimum_months': 1}, 3, 'inferred'),
                                        ({'text': 'AC.', 'box': box, 'minimum_months': 1}, 1, 'observed'),
                                        ({'text': 'Diskon sewa min. 12 Bulan'}, None, 'unknown')):
            with self.subTest(changes['text'], box='box' in changes):
                found = bundle_from_row(row(**changes)).offer.minimum_commitment
                self.assertEqual((found.months, found.status), (months, status))

    def test_guest_fee_is_not_rent(self):
        bundle = bundle_from_row(row(text='Tamu menginap +100 Ribu/hari. Bisa BERDUA +500 Ribu.'))
        self.assertEqual([c.amount_idr for c in bundle.offer.charges], [1_500_000])

    def test_missing_price_stays_unknown(self):
        rent = charge(bundle_from_row(row(box='Hubungi', price_idr=None)), 'rent')
        self.assertEqual((rent.amount_idr, rent.status), (None, 'unknown'))

    def test_period_not_stated_is_inferred(self):
        self.assertEqual(charge(bundle_from_row(row(price_period_stated=False)), 'rent').status, 'inferred')

    def test_shareable_row_keeps_the_facts_and_drops_the_text(self):
        full = row(text='Rumah nyaman milik keluarga. Listrik token.\nDeposit sebesar 50% dari sewa. AC, kamar mandi\ndalam. Pemandangan taman.')
        shared = shareable(full)
        self.assertNotIn('keluarga', json.dumps(shared))
        self.assertNotIn('taman', json.dumps(shared))
        self.assertIsNone(shared['lat'])
        one, two = bundle_from_row(full), bundle_from_row(shared)
        facts = [[(c.category, c.treatment, c.amount_idr, c.status) for c in b.offer.charges] for b in (one, two)]
        self.assertEqual(*facts)
        self.assertEqual(*[[(f.facility, f.present) for f in b.room_type.facilities] for b in (one, two)])
        self.assertEqual(*[[(r.route_id, r.outbound_minutes, r.outbound_cost_idr) for r in b.routes] for b in (one, two)])

    def test_bad_file_names_the_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'rows.jsonl'
            path.write_text(json.dumps(row()) + '\n' + json.dumps(row()) + '\n', encoding='utf-8')
            with self.assertRaisesRegex(ContractError, 'line 2'):
                read_listings(path)


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from fastapi.testclient import TestClient

            from kost_compass.web.app import create_app
        except ImportError as error:
            raise unittest.SkipTest(f'web extra not installed: {error}')
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.path = Path(folder.name) / 'rows.jsonl'
        rows = [row(f'X{n:02d}', price_idr=1_000_000 + n * 40_000, lat=-6.30 + n * 0.003, text='Listrik token.')
                for n in range(24)]
        rows += [row('Z01', area='Cilandak', gender='putra', title='Kost Lelaki', price_idr=900_000, source='pinhome'),
                 row('Z02', box='Hubungi', price_idr=None)]
        cls.path.write_text('\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
        cls.client = TestClient(create_app(offline=False, listings=cls.path, hosts=None))

    def get(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return response.text

    def test_pages_open_and_carry_no_simulation_label(self):
        for url in ('/', '/perubahan', '/perubahan?tempat=scbd', '/biaya?kamar=X01', '/bukti?kamar=X01', '/evaluasi', '/?cari=tidakada'):
            self.assertNotIn('Data simulasi', self.get(url))

    def test_second_reader_result_shows_only_with_real_listings(self):
        self.assertIn('data-testid="second-reader"', self.get('/evaluasi'))
        from fastapi.testclient import TestClient

        from kost_compass.web.app import create_app
        demo = TestClient(create_app(offline=True))
        self.assertNotIn('data-testid="second-reader"', demo.get('/evaluasi').text)

    def test_travel_counts_only_with_a_destination(self):
        plain = self.get('/?hari=20')
        for word in ('id="hari"', 'Pulang-pergi', 'kantor', '>Perjalanan<'):
            self.assertNotIn(word, plain)
        with_place = self.get('/?tempat=ui')
        self.assertIn('id="hari"', with_place)
        self.assertIn('>Perjalanan<', with_place)
        self.assertIn('Belum ada tujuan rutin', self.get('/perubahan'))
        none, some = (self.client.get(url).json()['eligible'] for url in ('/ekspor.json', '/ekspor.json?tempat=ui'))
        cost = [{r['offer_id']: r['recurring_idr'] for r in rows}['X01'] for rows in (none, some)]
        self.assertEqual(cost[0], 1_040_000 + 250_000)
        self.assertGreater(cost[1], cost[0])

    def test_different_facilities_do_not_contradict_each_other(self):
        for text, clashes in (('Kamar mandi dalam. Dapur. Wifi.', 0), ('Kamar mandi luar. Kamar mandi dalam. Dapur.', 2)):
            with self.subTest(text):
                offer = bundle_from_row(row(text=text))
                scenario = load_state(False, None, self.path).base_scenario((offer,), {})
                item = present.assessments(compare_offers((offer,), scenario))[0]
                view = present.evidence(offer, item, scenario)
                cited = [c for p in view['texts'][0]['cites'] for c in p['claims']]
                self.assertEqual(sum(c['conflict'] for c in cited), clashes)

    def test_travel_headline_names_rooms_and_whole_days(self):
        rows = [row('N1', title='Kost Dekat', price_idr=1_500_000, lat=-6.226, lon=106.809, text='Listrik token.'),
                row('J1', title='Kost Jauh', price_idr=1_000_000, lat=-6.33, lon=106.80, text='Listrik token.')]
        from fastapi.testclient import TestClient

        from kost_compass.web.app import create_app
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'rows.jsonl'
            path.write_text('\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
            page = TestClient(create_app(offline=False, listings=path, hosts=None)).get('/perubahan?tempat=scbd').text
        self.assertRegex(page, r'<h1>Mulai \d+ hari bepergian per bulan, Kost Dekat termurah. Di bawah itu, Kost Jauh.</h1>')

    def test_original_ad_is_linked(self):
        self.assertIn('href="https://example.invalid/X01"', self.get('/bukti?kamar=X01'))

    def test_filters(self):
        self.assertNotIn('data-testid="row-Z01"', self.get('/?penghuni=perempuan'))
        self.assertIn('data-testid="row-Z01"', self.get('/?penghuni=laki-laki'))
        only = self.get('/?area=Cilandak')
        self.assertEqual(only.count('data-testid="row-'), 1)

    def test_long_list_is_cut_and_can_grow(self):
        self.assertEqual(self.get('/').count('data-testid="row-'), 20)
        self.assertEqual(self.get('/?tampil=40').count('data-testid="row-'), 26)

    def test_room_without_price_needs_a_check(self):
        self.assertIn('data-testid="row-Z02"', self.get('/?lihat=review'))
        self.assertIn('data-testid="count-review">1<', self.get('/'))

    def test_shared_electricity_estimate_changes_the_cost(self):
        low, high = (self.client.get(f'/ekspor.json?listrik={n}').json()['eligible'] for n in (100_000, 300_000))
        cost = [{r['offer_id']: r['recurring_idr'] for r in rows}['X01'] for rows in (low, high)]
        self.assertEqual(cost[1] - cost[0], 200_000)

    def test_leaders_match_the_full_grid(self):
        state = load_state(False, None, self.path)
        for pairs in ([], [('anggaran', '1700000')], [('tujuan', 'fastest_commute')], [('moda', 'motorcycle')]):
            with self.subTest(pairs):
                scenario = scenario_from_params(state.base_scenario(state.offers, {'tempat': 'scbd'}), pairs)
                grid = sensitivity_grid(state.offers, scenario, office_days=present.DAYS)
                full = {p.eligible[0] for p in grid if p.eligible}
                self.assertLessEqual(full, present.leaders(state.offers, scenario))


if __name__ == '__main__':
    unittest.main()
