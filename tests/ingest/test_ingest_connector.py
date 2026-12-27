"""The connector runs against an in-memory fake. The domain is reserved and nothing is fetched."""

import json
import unittest
from dataclasses import replace
from datetime import date, datetime, timezone

from kost_compass.contracts import AcquisitionMode, ClaimField, PublicationScope
from kost_compass.ingest import (
    Bounds, Response, check_acquisition, check_external_processing, check_fields, check_publication,
    check_retention, default_policies, run_connector,
)
from kost_compass.ingest.connector import Page, SchemaDrift

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
BASE = 'https://listings.example'
POLICY = replace(default_policies()['example-synthetic'], source_id='fake',
                 acquisition_modes=(AcquisitionMode.AUTOMATED_FETCH,))


class Fake:
    source_id = 'fake'
    allowed_domains = frozenset({'listings.example'})

    def __init__(self, pages):
        self.pages = pages  # cursor -> (paths, next cursor)
        self.saved = []

    def discover(self, cursor, bounds, get):
        paths, following = self.pages[cursor]
        return Page(tuple(paths), following)

    def fetch(self, reference, get):
        return get(reference if '://' in reference else BASE + reference)

    def parse(self, payload):
        try:
            return json.loads(payload)
        except ValueError:
            raise SchemaDrift from None

    def validate(self, record):
        return [] if 'id' in record else ['id is missing']

    def checkpoint(self, cursor):
        self.saved.append(cursor)


class Transport:
    def __init__(self, responses):
        self.responses = responses
        self.urls = []

    def get(self, url, *, max_bytes):
        self.urls.append(url)
        return self.responses[url.removeprefix(BASE)]


def ok(*records):
    return Response(200, json.dumps(records).encode())


def run(connector, transport, policy=POLICY, **bounds):
    settings = {'regions': ('contoh',), 'max_pages': 5, 'min_delay_seconds': 0, **bounds}
    return run_connector(connector, transport, Bounds(**settings), now=NOW,
                         get_policy=lambda _: policy, clock=lambda: 0.0, sleep=lambda _: None)


class ConnectorTests(unittest.TestCase):
    def test_collects_pages_and_counts_invalid_records(self):
        fake = Fake({None: (['/a'], '2'), '2': (['/b'], None)})
        report = run(fake, Transport({'/a': ok({'id': 1}), '/b': ok({'x': 2})}))
        self.assertEqual((report.status, report.records), ('complete', ({'id': 1},)))
        self.assertEqual((report.counts['valid'], report.counts['invalid']), (1, 1))
        self.assertEqual(fake.saved, ['2', None])

    def test_shipped_website_policies_allow_fetch(self):
        for source_id, policy in default_policies().items():
            if source_id in ('user-observation', 'example-synthetic'):
                continue
            with self.subTest(source=source_id):
                transport = Transport({})
                fake = Fake({None: ([], None)})
                fake.source_id = source_id
                report = run(fake, transport, policy)
                self.assertEqual(report.status, 'complete')
                self.assertEqual(transport.urls, [])

    def test_leaving_the_allowlist_stops_before_the_request(self):
        for target in ('https://elsewhere.example/x', 'http://listings.example/x',
                       'https://listings.example@elsewhere.example/x', 'https://listings.example:8443/x'):
            with self.subTest(target=target):
                direct = Transport({})
                self.assertEqual(run(Fake({None: ([target], None)}), direct).stop_reason, 'url_not_allowed')
                self.assertEqual(direct.urls, [])
                redirected = Transport({'/a': Response(302, headers={'location': target})})
                self.assertEqual(run(Fake({None: (['/a'], None)}), redirected).stop_reason, 'url_not_allowed')
                self.assertEqual(redirected.urls, [BASE + '/a'])

    def test_denial_and_challenge_stop_the_source(self):
        for response, reason in ((Response(403), 'access_denied'), (Response(429), 'access_denied'),
                                 (Response(200, b'<div class="g-recaptcha">'), 'challenge')):
            with self.subTest(reason=reason, status=response.status):
                transport = Transport({'/a': response})
                report = run(Fake({None: (['/a', '/b'], None)}), transport)
                self.assertEqual((report.status, report.stop_reason), ('stopped', reason))
                self.assertEqual(len(transport.urls), 1)

    def test_a_failed_record_is_counted_and_retried_on_resume(self):
        fake = Fake({None: (['/a'], '2'), '2': (['/b'], '3'), '3': (['/c'], None)})
        report = run(fake, Transport({'/a': ok({'id': 1}), '/b': Response(500), '/c': ok({'id': 3})}))
        self.assertEqual((report.status, report.counts['failed'], report.cursor), ('partial', 1, '2'))
        self.assertEqual(fake.saved, ['2'])

    def test_persistent_schema_drift_stops(self):
        broken = Response(200, b'<html>')
        transport = Transport({'/a': broken, '/b': broken, '/c': broken})
        report = run(Fake({None: (['/a', '/b', '/c'], None)}), transport)
        self.assertEqual(report.stop_reason, 'schema_drift')
        self.assertEqual(len(transport.urls), 2)

    def test_bounds_and_policy_change_stop_the_run(self):
        pages = {None: (['/a', '/b'], None)}
        responses = {'/a': ok({'id': 1}), '/b': ok({'id': 2})}
        self.assertEqual(run(Fake(pages), Transport(responses), max_requests=1).stop_reason, 'max_requests')
        self.assertEqual(run(Fake(pages), Transport(responses), max_bytes=12).stop_reason, 'max_bytes')
        self.assertEqual(run(Fake(pages), Transport(responses), min_delay_seconds=200).stop_reason,
                         'max_seconds')
        policies = iter([POLICY, POLICY, replace(POLICY, policy_version='2')])
        report = run_connector(Fake(pages), Transport(responses),
                               Bounds(regions=('contoh',), min_delay_seconds=0),
                               now=NOW, get_policy=lambda _: next(policies))
        self.assertEqual((report.stop_reason, report.records), ('policy_changed', ({'id': 1},)))


class PolicyTests(unittest.TestCase):
    def test_only_actions_without_a_basis_are_denied(self):
        own = default_policies()['user-observation']
        self.assertTrue(check_acquisition(own, AcquisitionMode.LOCAL_IMPORT, now=NOW))
        self.assertTrue(check_retention(own, now=NOW))
        self.assertFalse(check_acquisition(own, AcquisitionMode.AUTOMATED_FETCH, now=NOW))
        self.assertFalse(check_external_processing(own, now=NOW))
        self.assertFalse(check_publication(own, PublicationScope.AGGREGATE_ONLY, now=NOW))
        facts = replace(own, publication_scope=PublicationScope.NORMALIZED_FACTS)
        self.assertTrue(check_publication(facts, PublicationScope.AGGREGATE_ONLY, now=NOW))
        self.assertFalse(check_publication(facts, PublicationScope.REDACTED_TEXT, now=NOW))
        narrow = replace(own, allowed_fields=(ClaimField.RENT_ORDINARY,))
        self.assertFalse(check_fields(narrow, [ClaimField.DEPOSIT]))
        expired = replace(own, review_by=date(2026, 12, 25))
        self.assertEqual(check_retention(expired, now=NOW).code, 'review_expired')


if __name__ == '__main__':
    unittest.main()
