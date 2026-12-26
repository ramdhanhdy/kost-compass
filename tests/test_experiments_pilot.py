"""The pilot runner against local fakes. No network, no key; every text is invented."""

import json
import shutil
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kost_compass.contracts import CLASSIFICATION_LABELS, ContractError, Task
from kost_compass.evidence.pipeline import run_task
from kost_compass.evidence.providers import RulesProvider, ScaleDownProvider
from kost_compass.experiments import pilot
from kost_compass.experiments.scaledown_wire import wire
from kost_compass.store import open_store

KEY = 'test-only-key'


def scaledown_reply(url, *, headers, json: dict, timeout, allow_redirects):
    """A reply in the documented shape: one correct rent span, 'unknown' everywhere, a fixed note."""
    if 'questions' in json:
        answers = {}
        for name, question in json['questions'].items():
            rest = [label for label in question['criteria'] if label != 'unknown']
            answers[name] = {'type': 'choice', 'choice': 'unknown', 'confidence': 1.0,
                             'probabilities': {'unknown': 1.0, **dict.fromkeys(rest, 0.0)}}
        return _response({'model': json['model'], 'answers': answers,
                          'usage': {'input_tokens': 1000, 'output_tokens': 5, 'cost': 0.00005}})
    if json['model'] == 'extract-1':
        text = json['messages'][-1]['content']
        start = text.find('1,8jt/bln')
        entities = [] if start < 0 else [{'text': '1,8jt/bln', 'type': 'harga sewa normal', 'confidence': 0.9,
                                          'start': start, 'end': start + 9, 'context': ''}]
        content = {'entities': entities, 'structured_result': None}
    else:
        content = {'summary': 'Biaya belum pasti. Berapa biaya listrik?', 'finish_reason': 'stop'}
    return _response({'model': json['model'], 'choices': [{'message': {'content': _dump(content)}}],
                      'usage': {'prompt_tokens': 1000, 'completion_tokens': 0}})


def _dump(value):
    return json.dumps(value)


def _response(payload, status=200):
    return SimpleNamespace(status_code=status, headers={}, text=_dump(payload))


class PilotTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def recorder(self, post, *, cap='2.00'):
        self.sent = []

        def counted(url, **kwargs):
            self.sent.append((url, kwargs['headers']))
            return post(url, **kwargs)

        ledger = pilot.Ledger(self.folder / 'attempts.jsonl', Decimal(cap))
        return pilot.Recorder(self.folder, ledger, 'test', secrets=(KEY,), post=counted)

    def execute(self, recorder, store, *, texts=2):
        wanted = {f'{kind}-{n:02d}' for kind in ('pilot', 'packet') for n in range(1, texts + 1)}
        cases = {suite.name: [case for case in pilot.load_cases(suite.cases) if case.request.input_id in wanted]
                 for suite in pilot.SUITES}
        with mock.patch('time.sleep'):
            return pilot.execute(cases, pilot.build_systems(recorder, KEY), store, recorder)


class FrozenInputTests(PilotTestCase):
    def test_a_changed_expected_value_stops_everything(self):
        copy = self.folder / 'pilot'
        shutil.copytree(pilot.PILOT, copy)
        pilot.load_frozen(copy)
        gold = copy / 'gold.jsonl'
        gold.write_text(gold.read_text(encoding='utf-8').replace('1800000', '1900000', 1), encoding='utf-8')
        with self.assertRaises(ContractError) as caught:
            pilot.load_frozen(copy)
        self.assertEqual(caught.exception.errors[0].code, 'digest_mismatch')

    def test_text_outside_the_synthetic_policy_is_refused(self):
        line = (pilot.PILOT / 'cases.jsonl').read_text(encoding='utf-8').split('\n')[0]
        (self.folder / 'cases.jsonl').write_text(line.replace('pilot-synthetic', 'mamikos'), encoding='utf-8')
        with self.assertRaises(ContractError):
            pilot.load_cases('cases.jsonl', self.folder)


class OutsideCallTests(PilotTestCase):
    def test_key_goes_to_scaledown_only_and_is_never_stored(self):
        def echo(url, **kwargs):
            if 'opencode' in url:
                return _response({'message': 'no'}, 401)
            return _response({'echo': kwargs['headers']['x-api-key']}, 401)

        recorder = self.recorder(echo)
        with open_store() as store:
            rows, stopped = self.execute(recorder, store)
        self.assertEqual(set(stopped), {'scaledown', 'jev'})
        for url, headers in self.sent:
            self.assertEqual(KEY in headers.values(), url.startswith('https://api.scaledown.ai/'))
            self.assertNotIn('Authorization', headers)
        kept = ''.join(path.read_text(encoding='utf-8') for path in self.folder.rglob('*') if path.is_file())
        self.assertNotIn(KEY, kept)
        self.assertIn('[removed]', kept)

    def test_refused_key_stops_after_one_call_while_rules_finish(self):
        recorder = self.recorder(lambda url, **kwargs: _response({}, 401))
        with open_store() as store:
            rows, stopped = self.execute(recorder, store)
        self.assertEqual(len(self.sent), 2)  # one per outside provider
        self.assertTrue(stopped['scaledown'].startswith('unauthorized'))
        self.assertEqual(sum(row.system_id == 'rules' for row in rows['main']), 6)

    def test_throttling_stops_a_provider_after_its_bounded_attempts(self):
        recorder = self.recorder(lambda url, **kwargs: _response({}, 429))
        with open_store() as store:
            _, stopped = self.execute(recorder, store)
        self.assertEqual(len(self.sent), 2 * pilot.MAX_ATTEMPTS)
        self.assertTrue(stopped['scaledown'].startswith('rate_limited'))

    def test_cost_cap_covers_earlier_runs_and_blocks_before_sending(self):
        recorder = self.recorder(scaledown_reply, cap='0.0051')
        recorder.label = 'scaledown', 'extract', 'pilot-01'
        send = dict(headers={}, json={'model': 'extract-1', 'messages': [{'content': ''}]}, timeout=1)
        recorder('https://api.scaledown.ai/x', **send)
        recorder('https://api.scaledown.ai/x', **send)
        self.assertEqual(recorder.ledger.spent, Decimal('0.0001'))
        recorder('https://api.scaledown.ai/x', **send)
        again = pilot.Ledger(self.folder / 'attempts.jsonl', Decimal('0.0051'))
        self.assertEqual(again.spent, Decimal('0.00015'))
        with self.assertRaises(pilot.StopRun):
            again.check()

    def test_a_timeout_counts_as_spent(self):
        import requests

        def fail(url, **kwargs):
            raise requests.Timeout

        recorder = self.recorder(fail)
        recorder.label = 'scaledown', 'classify', 'pilot-01'
        with self.assertRaises(requests.Timeout):
            recorder('https://api.scaledown.ai/x', headers={}, json={}, timeout=1)
        self.assertEqual(recorder.ledger.spent, pilot.UNKNOWN_COST)

    def test_resume_repeats_no_finished_call_and_keeps_its_timing(self):
        recorder = self.recorder(scaledown_reply)
        with open_store() as store:
            first, _ = self.execute(recorder, store)
            calls = len(self.sent)
            second, _ = self.execute(recorder, store)
        # Jev has no valid answer in this fake, so only invalid replies are stored for it too.
        self.assertEqual(len(self.sent), calls)
        self.assertEqual([r.to_json() for r in first['main']], [r.to_json() for r in second['main']])


class WireTests(unittest.TestCase):
    def request(self, task):
        return next(case.request for case in pilot.load_cases('cases.jsonl') if case.request.task == task)

    def answer(self, task, payload):
        provider = ScaleDownProvider(wire(task), api_key=KEY, send=lambda url, **kwargs: _response(payload))
        return run_task(self.request(task), provider)

    def test_each_question_offers_exactly_the_contract_labels(self):
        request = self.request(Task.CLASSIFY)
        _, _, body = wire(Task.CLASSIFY).encode(request, KEY)
        self.assertEqual({q: set(spec['criteria']) for q, spec in body['questions'].items()},
                         {q.value: set(CLASSIFICATION_LABELS[q]) for q in request.questions})

    def test_a_paraphrase_instead_of_a_quote_is_rejected(self):
        content = {'entities': [{'text': 'listrik dibayar penyewa', 'type': 'ketentuan listrik', 'confidence': 0.9,
                                 'start': 46, 'end': 73, 'context': ''}]}
        result = self.answer(Task.EXTRACT, {'model': 'extract-1', 'usage': {'prompt_tokens': 1, 'completion_tokens': 0},
                                            'choices': [{'message': {'content': _dump(content)}}]})
        self.assertEqual((result.status, result.error.category), ('invalid', 'span_mismatch'))

    def test_a_cut_off_summary_is_rejected(self):
        content = {'summary': 'Harga', 'finish_reason': 'length'}
        result = self.answer(Task.SUMMARIZE, {'model': 'summarize-1', 'usage': {'prompt_tokens': 1, 'completion_tokens': 0},
                                              'choices': [{'message': {'content': _dump(content)}}]})
        self.assertEqual((result.status, result.error.category), ('invalid', 'malformed_output'))

    def test_summary_input_leaves_claim_ids_out(self):
        request = self.request(Task.SUMMARIZE)
        _, _, body = wire(Task.SUMMARIZE).encode(request, KEY)
        self.assertNotIn(request.claims[0].claim_id, json.dumps(body))


class PublishedResultTests(PilotTestCase):
    def test_partial_system_is_not_scored(self):
        cases = {suite.name: pilot.load_cases(suite.cases) for suite in pilot.SUITES}
        rows = {suite.name: [] for suite in pilot.SUITES}
        for suite in pilot.SUITES:
            for case in cases[suite.name]:
                rows[suite.name].append(pilot.ReplayRow(
                    data_kind='synthetic', system_id='rules', result=run_task(case.request, RulesProvider())))
        rows['main'].append(pilot.ReplayRow(data_kind='synthetic', system_id='scaledown',
                                            result=rows['main'][0].result))
        record = {'inputs': pilot.load_frozen()['files'], 'inputs_frozen_at': pilot.load_frozen()['frozen_at'],
                  'code': {'commit': None}}
        pilot.publish_results(self.folder, rows, cases, record)
        manifest = json.loads((self.folder / 'main.json').read_text(encoding='utf-8'))
        self.assertEqual([system['system_id'] for system in manifest['systems']], ['rules'])
        self.assertNotIn('"scaledown"', (self.folder / 'main-replay.jsonl').read_text(encoding='utf-8'))

    @unittest.skipUnless((pilot.PILOT / 'results/run.json').exists(), 'no published pilot run')
    def test_published_run_reproduces_its_tables_offline(self):
        with mock.patch('socket.socket.connect', side_effect=AssertionError('network used')):
            pilot.report(output=self.folder)
        for name in ('main/report.json', 'main/charts/main_endpoint.svg', 'main/tables/metrics.csv',
                     'overlap/report.json', 'overlap/tables/metrics.csv', 'summary_checks.csv'):
            with self.subTest(name=name):
                self.assertEqual((self.folder / name).read_text(encoding='utf-8'),
                                 (pilot.TABLES / name).read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
