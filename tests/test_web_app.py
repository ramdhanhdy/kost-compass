"""HTTP boundary and server-rendered screens of the local app. All data is invented."""

from __future__ import annotations

import io
import os
import re
import socket
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

try:
    from fastapi.testclient import TestClient

    from kost_compass.web.app import create_app
except ImportError:  # the web extra or httpx is not installed
    TestClient = None

from kost_compass.contracts import Run
from kost_compass.store import open_store
from kost_compass.web import start

TOKEN = 'test-token'
HEADER = {'X-Kost-Token': TOKEN}
CSV = ('record_key,data_kind,observed_at,property_name,rent_monthly_idr\n'
       'contoh-x,{kind},2026-12-26T09:00:00+07:00,{name},1500000\n')


def csv_file(name: str = 'Kos Contoh X (simulasi)', kind: str = 'synthetic') -> bytes:
    return CSV.format(name=name, kind=kind).encode()


def client(**options) -> 'TestClient':
    return TestClient(create_app(**options), base_url='http://127.0.0.1')


def groups(result: dict) -> dict:
    return {key: [a['offer_id'] for a in result[key]] for key in ('eligible', 'review', 'excluded')}


class ImportWithoutExtraTests(unittest.TestCase):
    def test_package_imports_without_the_web_packages(self):
        code = ('import sys\n'
                'for name in ("fastapi", "uvicorn", "jinja2", "starlette"): sys.modules[name] = None\n'
                'import kost_compass.web\n')
        subprocess.run([sys.executable, '-c', code], check=True, capture_output=True,
                       cwd=Path(__file__).resolve().parents[1])

    def test_start_names_the_install_command(self):
        with mock.patch.dict(sys.modules, {'uvicorn': None}):
            with self.assertRaisesRegex(ImportError, r'pip install -e "\.\[web\]"'):
                start('127.0.0.1', 1, True)


@unittest.skipIf(TestClient is None, 'web extra or httpx is not installed')
class StartTokenTests(unittest.TestCase):
    def start(self, host: str, token: str | None):
        """Runs ``start`` without serving. Returns the app it would serve and everything it wrote."""
        output = io.StringIO()
        with mock.patch.dict(os.environ), mock.patch('uvicorn.run') as run:
            os.environ.pop('KOST_LOCAL_TOKEN', None)
            if token is not None:
                os.environ['KOST_LOCAL_TOKEN'] = token
            with redirect_stdout(output), redirect_stderr(output):
                start(host, 8000, True)
        return run.call_args.args[0], output.getvalue()

    def post_import(self, app, token: str):
        return TestClient(app, base_url='http://127.0.0.1').post(
            '/api/import?format=csv', content=csv_file(), headers={'X-Kost-Token': token})

    def test_import_and_review_are_disabled_by_default(self):
        for token in (None, ''):
            app, _ = self.start('127.0.0.1', token)
            local = TestClient(app, base_url='http://127.0.0.1')
            for path in ('/api/import', '/api/reviews'):
                with self.subTest(token=token, path=path):
                    response = local.post(path, content=b'', headers={'X-Kost-Token': ''})
                    self.assertEqual(response.status_code, 403)

    def test_supplied_token_enables_import_and_is_never_written(self):
        secret = 'supplied-by-caller-4f1c'
        app, output = self.start('127.0.0.1', secret)
        self.assertNotIn(secret, output)
        self.assertEqual(self.post_import(app, secret).status_code, 200)
        self.assertEqual(self.post_import(app, 'wrong').status_code, 401)

    def test_supplied_token_is_ignored_off_loopback(self):
        secret = 'supplied-by-caller-4f1c'
        app, output = self.start('0.0.0.0', secret)
        self.assertNotIn(secret, output)
        self.assertEqual(self.post_import(app, secret).status_code, 403)


@unittest.skipIf(TestClient is None, 'web extra or httpx is not installed')
class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = client(token=TOKEN)

    def compare(self, **body) -> dict:
        response = self.client.post('/api/compare', json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_health_and_simulated_label(self):
        health = self.client.get('/health').json()
        self.assertEqual((health['status'], health['offline'], health['data_kind']), ('ok', True, 'synthetic'))
        self.assertIn('Data simulasi', self.client.get('/').text)

    def test_each_screen_names_the_simulation_exactly_once(self):
        paths = ['/', '/?pareto=1', '/banding?pilih=A&pilih=B&pilih=C', '/perubahan', '/evaluasi',
                 '/evaluasi?data=real']
        paths += [f'/{screen}?kamar={offer}' for screen in ('biaya', 'bukti') for offer in 'ABC']
        for path in paths:
            with self.subTest(path=path):
                visible = re.sub(r'<[^>]*>', ' ', self.client.get(path).text)
                self.assertEqual(re.findall('simulasi', visible, re.IGNORECASE), ['simulasi'])

    def test_every_screen_answers_without_leaving_loopback(self):
        real_connect = socket.socket.connect

        def loopback_only(sock, address):
            if isinstance(address, tuple) and address[0] not in ('127.0.0.1', '::1'):
                raise AssertionError(f'outbound connection to {address}')
            return real_connect(sock, address)

        with mock.patch.object(socket.socket, 'connect', loopback_only):
            for path in ('/', '/biaya', '/perubahan', '/bukti', '/evaluasi', '/banding?pilih=A&pilih=B'):
                with self.subTest(path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 200)
                    self.assertNotRegex(response.text, r'(src|href|action)="https?:')
                    self.assertIn("default-src 'self'", response.headers['content-security-policy'])

    def test_compare_groups_and_threshold(self):
        result = self.compare()
        self.assertEqual(groups(result), {'eligible': ['B', 'A'], 'review': ['C'], 'excluded': []})
        self.assertEqual(result['review'][0]['budget_threshold_idr'], 360000)
        self.assertEqual(result['evidence_links']['C']['offer'], '/api/offers/C')

    def test_compare_rejects_unknown_offer_and_field(self):
        self.assertEqual(self.client.post('/api/compare', json={'offer_ids': ['Z']}).status_code, 404)
        response = self.client.post('/api/compare', json={'url': 'http://example.invalid'})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['error']['fields'][0]['path'], 'url')

    def test_preview_shows_the_change_and_stores_nothing(self):
        response = self.client.post('/api/scenarios/preview', json={
            'changes': {'max_roundtrip_minutes': 60},
            'assumptions': [{'offer_id': 'C', 'field': 'charge.amount_idr', 'key': 'electricity', 'value': 150000}]})
        data = response.json()
        self.assertEqual(data['after']['eligible'], ['C', 'B'])
        self.assertEqual(data['after']['excluded'], ['A'])
        self.assertEqual(data['delta']['C']['recurring_after_idr'], 2490000)
        self.assertIn({'offer_id': 'A', 'gate': 'commute_time', 'item': None, 'outcome': 'fail'},
                      data['newly_active_constraints'])
        self.assertEqual(groups(self.compare())['review'], ['C'])

    def test_offer_detail_hides_private_references(self):
        data = self.client.get('/api/offers/C').json()
        self.assertNotIn('private_artifact_ref', data['observations'][0])
        self.assertNotIn('origin_ref', data['routes'][0])
        self.assertEqual(self.client.get('/api/offers/Z').json()['error']['code'], 'not_found')

    def test_mutations_need_the_local_token(self):
        for path in ('/api/import', '/api/reviews'):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, content=b'').status_code, 401)
                self.assertEqual(client(token=None).post(path, content=b'').status_code, 403)

    def test_foreign_host_name_is_refused(self):
        self.assertEqual(self.client.get('/', headers={'Host': 'attacker.example'}).status_code, 400)

    def test_import_dry_run_commit_and_escaping(self):
        data = csv_file('<script>alert(1)</script>')
        dry = self.client.post('/api/import?format=csv', content=data, headers=HEADER).json()
        self.assertEqual((dry['ok'], dry['committed'], dry['rows']), (True, False, 1))
        self.assertNotIn('<script>alert', self.client.get('/').text)
        self.assertEqual(len(groups(self.compare())['review']), 1)  # the dry run wrote nothing

        done = self.client.post('/api/import?format=csv&commit=true', content=data, headers=HEADER)
        self.assertEqual(done.status_code, 200, done.text)
        page = self.client.get('/').text
        self.assertNotIn('<script>alert', page)
        self.assertIn('&lt;script&gt;', page)
        offer_id = done.json()['offer_ids'][0]
        review = next(a for a in self.compare()['review'] if a['offer_id'] == offer_id)
        self.assertIsNone(review['recurring_idr'])

    def test_import_refuses_bad_rows_mixed_kinds_and_large_files(self):
        bad = self.client.post('/api/import?format=csv&commit=true', headers=HEADER,
                               content=csv_file().replace(b'1500000', b'1.5 juta'))
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(bad.json()['error']['fields'][0]['path'], 'row[1].rent_monthly_idr')
        mixed = self.client.post('/api/import?format=csv&commit=true', content=csv_file(kind='real'), headers=HEADER)
        self.assertEqual(mixed.json()['error']['fields'][0]['code'], 'mixed_data_kinds')
        huge = self.client.post('/api/import', content=b'x' * 2_000_001, headers=HEADER)
        self.assertEqual(huge.status_code, 413)

    def test_stale_review_is_rejected(self):
        body = {'claim_id': 'clm-C-rent', 'claim_version': 1, 'action': 'accept', 'reason': 'contoh'}
        first = self.client.post('/api/reviews', json=body, headers=HEADER)
        self.assertEqual(first.json()['claim_version'], 2, first.text)
        second = self.client.post('/api/reviews', json=body, headers=HEADER)
        self.assertEqual((second.status_code, second.json()['error']['code']), (409, 'stale_version'))

    def test_run_manifest_is_sanitized(self):
        store = open_store()
        store.save_run(Run.from_dict({
            'run_id': 'run-1', 'code_sha': 'abc', 'input_manifest_digest': 'sha256:' + '0' * 64,
            'data_kind': 'synthetic', 'task': 'extract', 'provider': None,
            'started_at': '2026-12-26T05:00:00+00:00', 'attempts': 1, 'elapsed_ms': 2,
            'usage': {'input_tokens': None, 'output_tokens': None, 'cost': None, 'currency': 'USD',
                      'cost_basis': 'local', 'billing_uncertain': False},
            'counts': {'items': 1}, 'output_refs': ['var/private/raw.json'], 'status': 'succeeded'}))
        response = client(store=store).get('/api/runs/run-1')
        self.assertEqual(response.json()['counts'], {'items': 1})
        self.assertNotIn('var/private', response.text)
        self.assertEqual(self.client.get('/api/runs/run-1').status_code, 404)


@unittest.skipIf(TestClient is None, 'web extra or httpx is not installed')
class ScreenTests(unittest.TestCase):
    def setUp(self):
        self.client = client()

    def export(self, **params) -> dict:
        return self.client.get('/ekspor.json?' + urlencode(params)).json()

    def test_attendance_flips_the_order(self):
        self.assertEqual(groups(self.export(hari=20))['eligible'], ['B', 'A'])
        self.assertEqual(groups(self.export(hari=4))['eligible'], ['A', 'B'])
        self.assertIn('Impas 10 hari', self.client.get('/perubahan').text)

    def test_facility_evidence_names_the_facility(self):
        self.assertIn('<th scope="row">Kamar mandi dalam</th>', self.client.get('/bukti?kamar=C').text)

    def test_override_and_reset(self):
        changed = self.export(**{'u.electricity.C': 150000})
        self.assertEqual(groups(changed)['eligible'], ['C', 'B', 'A'])
        self.assertEqual(changed['eligible'][0]['recurring_idr'], 2490000)
        # An empty field is no assumption, not zero.
        self.assertEqual(groups(self.export(**{'u.electricity.C': ''}))['review'], ['C'])

    def test_empty_limit_switches_the_gate_off(self):
        self.assertEqual(groups(self.export(anggaran=2500000))['excluded'], ['A'])
        self.assertEqual(groups(self.export(anggaran=''))['excluded'], [])

    def test_invalid_input_is_reported_and_not_applied(self):
        response = self.client.get('/?anggaran=-5')
        self.assertEqual(response.status_code, 422)
        self.assertIn('anggaran', response.text)
        self.assertEqual(self.client.get('/ekspor.json?hari=99').status_code, 422)

    def test_dots_are_read_only_as_thousands_groups(self):
        for key in ('anggaran', 'u.electricity.C', 'bulan'):
            for text in ('1.5', '150.5', '1.2', '1500.000', '150.000.', '0.150'):
                with self.subTest(key=key, text=text):
                    response = self.client.get('/ekspor.json?' + urlencode({key: text}))
                    self.assertEqual(response.status_code, 422, response.text)
        for text in ('150.000', 'Rp150.000', '150000'):
            with self.subTest(text=text):
                changed = self.export(**{'u.electricity.C': text})
                self.assertEqual(changed['eligible'][0]['recurring_idr'], 2490000)

    def test_unknown_room_is_not_found(self):
        self.assertEqual(self.client.get('/biaya?kamar=Z').status_code, 404)

    def test_empty_store_and_evaluation_without_real_data(self):
        empty = client(offline=False, store=open_store())
        for path in ('/', '/biaya', '/perubahan', '/bukti', '/evaluasi'):
            with self.subTest(path=path):
                self.assertEqual(empty.get(path).status_code, 200)
        text = self.client.get('/evaluasi?data=real').text
        self.assertIn('Menunggu evaluasi nyata', text)
        self.assertIn('Tidak ada data asli', text)


if __name__ == '__main__':
    unittest.main()
