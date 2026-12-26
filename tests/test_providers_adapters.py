"""Remote adapters against local fakes. No network; all text and replies are invented."""

import json
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import requests

from kost_compass.contracts import (ClaimField, ClassificationField, RedactedText, Task,
                                    TaskRequest, text_digest)
from kost_compass.evidence.pipeline import run_task
from kost_compass.evidence.providers import (GeneralModelProvider, JevProvider, Reply,
                                             ReplayProvider, ScaleDownProvider, Wire)
from test_evidence_pipeline import MemoryStore

TEXT = 'Sewa 2,1 jt/bln. Listrik token sendiri.'


def redacted():
    return RedactedText(text_id='text-1', observation_id='obs-1', language='id', text=TEXT,
                        sha256=text_digest(TEXT))


def extract_request():
    return TaskRequest(task=Task.EXTRACT, input_id='text-1', policy_scope='synthetic',
                       text=redacted(),
                       fields=(ClaimField.RENT_ORDINARY, ClaimField.ELECTRICITY_BILLING))


def classify_request():
    return TaskRequest(task=Task.CLASSIFY, input_id='text-1', policy_scope='synthetic',
                       text=redacted(), questions=(ClassificationField.ELECTRICITY,))


def reply(payload=None, status=200, headers=None, text=None):
    return SimpleNamespace(status_code=status, headers=headers or {},
                           text=json.dumps(payload) if text is None else text)


class FakeSend:
    """Plays back a script of responses or exceptions and counts calls."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = 0

    def __call__(self, url, **kwargs):
        self.calls += 1
        step = self.script[min(self.calls, len(self.script)) - 1]
        if isinstance(step, Exception):
            raise step
        return step


WIRE = Wire(
    endpoint='https://fake.invalid', version='fake-1', schema={'fake': 1},
    encode=lambda request, key: ('https://fake.invalid/task', {'x-fake': key}, {}),
    decode=lambda task, body: Reply(claims=body.get('claims'), answers=body.get('answers'),
                                    summary=body.get('summary'), input_tokens=body['tokens']))
GOOD = {'claims': [{'field': 'rent_ordinary', 'quote': '2,1 jt/bln'},
                   {'field': 'electricity_billing', 'quote': 'Listrik token sendiri'}],
        'tokens': 1000}


def scaledown(*script, **options):
    send = FakeSend(*script)
    return ScaleDownProvider(WIRE, api_key='fake-key', send=send,
                             input_price=Decimal('0.05'), **options), send


def run(request, provider, **options):
    waits = []
    return run_task(request, provider, sleep=waits.append, **options), waits


class RetryTests(unittest.TestCase):
    def test_timeout_retries_are_bounded_and_billing_is_uncertain(self):
        provider, send = scaledown(requests.Timeout())
        result, waits = run(extract_request(), provider)
        self.assertEqual((result.status, result.error.category), ('retryable', 'timeout'))
        self.assertEqual((send.calls, result.attempts, len(waits)), (3, 3, 2))
        self.assertTrue(result.usage.billing_uncertain)
        self.assertIsNone(result.usage.cost)

    def test_408_and_server_errors_leave_billing_uncertain(self):
        for status, uncertain in ((408, True), (500, True), (504, True), (400, False), (429, False)):
            with self.subTest(status):
                provider, _ = scaledown(reply({}, status))
                result, _ = run(extract_request(), provider, max_attempts=1)
                self.assertEqual((result.usage.billing_uncertain, result.usage.cost),
                                 (uncertain, None))

    def test_429_waits_as_told_then_stops_when_the_wait_is_too_long(self):
        provider, send = scaledown(reply({}, 429, {'Retry-After': '7'}), reply(GOOD))
        result, waits = run(extract_request(), provider)
        self.assertEqual((result.status, result.attempts, waits), ('succeeded', 2, [7.0]))
        provider, send = scaledown(reply({}, 429, {'Retry-After': '3600'}))
        result, waits = run(extract_request(), provider)
        self.assertEqual((result.error.category, send.calls, waits), ('rate_limited', 1, []))

    def test_401_is_denied_without_retry_and_never_echoes_the_key(self):
        provider, send = scaledown(reply({'echo': 'fake-key'}, 401))
        result, _ = run(extract_request(), provider)
        self.assertEqual((result.status, result.error.category, send.calls),
                         ('denied', 'unauthorized', 1))
        self.assertNotIn('fake-key', result.to_json())

    def test_retry_and_resume_stores_only_the_finished_result(self):
        store = MemoryStore()
        provider, send = scaledown(*[reply({}, 503)] * 3, reply(GOOD))
        first, _ = run(extract_request(), provider, store=store)
        self.assertEqual((first.status, store.replays), ('retryable', {}))
        second, _ = run(extract_request(), provider, store=store)
        third, _ = run(extract_request(), provider, store=store)
        self.assertEqual((second.status, third.delivery, send.calls),
                         ('succeeded', 'cached_replay', 4))
        self.assertEqual(third.claims, second.claims)


class ValidationTests(unittest.TestCase):
    def test_good_extraction_reads_values_from_the_text_and_prices_tokens(self):
        provider, _ = scaledown(reply(GOOD))
        result, _ = run(extract_request(), provider)
        self.assertEqual([c.normalized_value for c in result.claims], [2_100_000, 'separate'])
        self.assertEqual(result.usage.cost, Decimal('0.00005'))

    def test_malformed_json_is_invalid_and_routed_to_review(self):
        provider, send = scaledown(reply(text='{"claims": ['))
        result, _ = run(extract_request(), provider)
        self.assertEqual((result.status, result.error.category, send.calls),
                         ('invalid', 'malformed_output', 1))
        self.assertTrue(result.review_required)

    def test_rejects_what_the_text_does_not_support(self):
        cases = {
            'unsupported_amount': {'field': 'rent_ordinary', 'quote': '2,1 jt', 'value': 1_200_000},
            'span_mismatch': {'field': 'rent_ordinary', 'quote': '2,1 jt', 'start': 0},
            'unknown_label': {'field': 'deposit', 'quote': '2,1 jt'},
            'invalid_confidence': {'field': 'rent_ordinary', 'quote': '2,1 jt', 'confidence': 1.5},
        }
        for category, item in cases.items():
            with self.subTest(category):
                provider, _ = scaledown(reply({'claims': [item], 'tokens': 10}))
                result, _ = run(extract_request(), provider)
                self.assertEqual((result.status, result.error.category, result.claims),
                                 ('invalid', category, ()))
                self.assertEqual(result.usage.input_tokens, 10)

    def test_classify_rejects_unknown_enum_and_confidence_out_of_range(self):
        cases = {'unknown_label': {'label': 'maybe'},
                 'invalid_confidence': {'label': 'separate', 'confidence': -0.1}}
        for category, answer in cases.items():
            with self.subTest(category):
                provider, _ = scaledown(reply({'answers': {'electricity': answer}, 'tokens': 1}))
                result, _ = run(classify_request(), provider)
                self.assertEqual((result.status, result.error.category), ('invalid', category))

    def test_summary_with_an_invented_amount_is_rejected(self):
        source, _ = scaledown(reply(GOOD))
        claims = run(extract_request(), source)[0].claims
        request = TaskRequest(task=Task.SUMMARIZE, input_id='s', policy_scope='synthetic',
                              claims=claims)
        provider, _ = scaledown(reply({'summary': {'text': 'Sewa Rp1.500.000 per bulan.'},
                                       'tokens': 1}))
        result, _ = run(request, provider)
        self.assertEqual((result.status, result.error.category, result.summary),
                         ('invalid', 'unsupported_amount', None))


class OfflineTests(unittest.TestCase):
    def test_cache_miss_offline_never_calls_the_provider(self):
        provider, send = scaledown(reply(GOOD))
        for chosen in (provider, ReplayProvider(provider, MemoryStore())):
            result, _ = run(extract_request(), chosen, offline=True)
            self.assertEqual((result.status, result.error.category), ('terminal', 'cache_miss'))
        self.assertEqual(send.calls, 0)

    def test_saved_live_result_replays_offline(self):
        store = MemoryStore()
        provider, send = scaledown(reply(GOOD))
        live, _ = run(extract_request(), provider, store=store)
        replayed, _ = run(extract_request(), ReplayProvider(provider, store), offline=True)
        self.assertEqual((replayed.delivery, replayed.claims, send.calls),
                         ('cached_replay', live.claims, 1))


class JevAndGeneralTests(unittest.TestCase):
    def test_jev_maps_excluded_to_separate(self):
        body = json.loads((Path(__file__).parent / 'fixtures' / 'jev-choice-response.json').read_text())
        result, _ = run(classify_request(), JevProvider(send=FakeSend(reply(body))))
        answer, = result.classifications
        self.assertEqual((answer.label, answer.probabilities['separate']), ('separate', 1.0))
        self.assertEqual(result.usage.cost, Decimal(0))
        del body['cost']
        body['usage']['cost'] = 0.000015  # where the live reply reports it
        result, _ = run(classify_request(), JevProvider(send=FakeSend(reply(body))))
        self.assertEqual((result.usage.cost, result.usage.cost_basis),
                         (Decimal('0.000015'), 'provider_reported'))
        body['model'] = 'some-paid-model'
        result, _ = run(classify_request(), JevProvider(send=FakeSend(reply(body))))
        self.assertEqual((result.status, result.error.category), ('invalid', 'malformed_output'))

    def test_general_model_validates_content_and_pinned_model(self):
        def chat(content, model='pinned-model'):
            return reply({'model': model, 'choices': [{'message': {'content': content}}],
                          'usage': {'prompt_tokens': 5, 'completion_tokens': 2}})

        content = json.dumps({'answers': {'electricity': {'label': 'separate'}}})
        cases = {'succeeded': chat(content),
                 'invalid': chat('Listrik terpisah.'),
                 'invalid ': chat(content, 'another-model')}
        for status, response in cases.items():
            with self.subTest(status):
                provider = GeneralModelProvider(endpoint='https://fake.invalid/chat',
                                                model='pinned-model', send=FakeSend(response))
                self.assertEqual(run(classify_request(), provider)[0].status, status.strip())


if __name__ == '__main__':
    unittest.main()
