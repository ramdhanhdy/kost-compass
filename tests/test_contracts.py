"""Contract validation and JSON boundary. All records are invented."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import unittest

from kost_compass import contracts as c

DEMO = Path(__file__).resolve().parents[1] / 'examples' / 'demo'
NOW = datetime(2026, 12, 26, 5, tzinfo=timezone.utc)
DIGEST = c.text_digest('contoh')


def charge(**changes):
    values = dict(charge_id='chg-1', offer_version=1, category='electricity', treatment='payable',
                  amount_idr=200_000, cadence='monthly', due_at='during_month', status='observed',
                  claim_ids=('clm-1',))
    return c.Charge(**(values | changes))


def provider_info(**changes):
    values = dict(provider='rules', model=None, model_version=None, endpoint=None, prompt_version='1',
                  prompt_digest=DIGEST, schema_digest=DIGEST, settings={})
    return c.ProviderInfo(**(values | changes))


def result(**changes):
    values = dict(contract_version='1.0', task='classify', input_id='text-1', input_digest=DIGEST,
                  replay_key=DIGEST, provider=provider_info(), status='succeeded', delivery='local',
                  attempts=1, started_at=NOW, elapsed_ms=2,
                  usage=c.Usage(input_tokens=None, output_tokens=None, cost=Decimal(0), currency='USD',
                                cost_basis='local'),
                  classifications=(c.Classification(field='electricity', label='separate', confidence=None,
                                                    probabilities=None, review_required=False),))
    return c.EvidenceResult(**(values | changes))


class ContractCase(unittest.TestCase):
    def assertInvalid(self, expected, build, *args, **kwargs):
        """``expected`` is the set of (path, code) pairs the call must report."""
        with self.assertRaises(c.ContractError) as caught:
            build(*args, **kwargs)
        self.assertEqual({(e.path, e.code) for e in caught.exception.errors}, set(expected))

    @classmethod
    def setUpClass(cls):
        cls.offers = c.read_offers(DEMO / 'offers.jsonl')
        cls.scenario = c.read_scenario(DEMO / 'office20.json')


class ValueTests(ContractCase):
    def test_money_is_a_nonnegative_integer(self):
        for value, code in ((True, 'invalid_type'), (1.0, 'invalid_type'), ('200000', 'invalid_type'),
                            (float('inf'), 'invalid_type'), (-1, 'out_of_range')):
            with self.subTest(value=value):
                self.assertInvalid({('amount_idr', code)}, charge, amount_idr=value)

    def test_timestamps_need_an_offset_and_are_stored_in_utc(self):
        jakarta = datetime(2026, 12, 26, 12, tzinfo=timezone(timedelta(hours=7)))
        scenario = replace(self.scenario, as_of=jakarta)
        self.assertEqual(scenario.to_dict()['as_of'], '2026-12-26T05:00:00+00:00')
        self.assertInvalid({('as_of', 'missing_offset')}, replace, self.scenario, as_of='2026-12-26T12:00:00')
        self.assertInvalid({('as_of', 'invalid_format')}, replace, self.scenario, as_of='26/12/2026')

    def test_hostile_text_and_years_give_field_errors(self):
        self.assertInvalid({('scenario_id', 'invalid_text')}, replace, self.scenario, scenario_id='x\ud800')
        self.assertInvalid({('as_of', 'out_of_range')}, replace, self.scenario, as_of='0001-01-01T00:00:00+07:00')

    def test_malformed_dates_are_rejected(self):
        for value in ('2026-02-30', '20261226', '26-12-2026', NOW):
            with self.subTest(value=value):
                self.assertInvalid({('move_in_date', 'invalid_format')}, replace, self.scenario, move_in_date=value)

    def test_strict_json(self):
        for text, code in (('{"a": NaN}', 'not_finite'), ('{"a": -Infinity}', 'not_finite'),
                           ('{"a": 1, "a": 2}', 'duplicate_key'), ('{', 'invalid_json'),
                           ('9' * 5000, 'invalid_json'), ('[' * 200_000, 'invalid_json')):
            with self.subTest(text=text[:20]), self.assertRaises(c.ContractError) as caught:
                c.parse_json(text)
            self.assertEqual(caught.exception.errors[0].code, code)

    def test_all_problems_are_reported_with_nested_paths(self):
        data = self.offers[0].to_dict()
        data['offer']['charges'][0]['amount_idr'] = -5
        data['offer']['charges'][1]['cadence'] = 'weekly'
        data['observations'][0]['observed_at'] = 'yesterday'
        data['surprise'] = 1
        del data['data_kind']
        self.assertInvalid({
            ('offer.charges[0].amount_idr', 'out_of_range'), ('offer.charges[1].cadence', 'unknown_value'),
            ('observations[0].observed_at', 'invalid_format'), ('surprise', 'unknown_field'),
            ('data_kind', 'required')}, c.OfferBundle.from_dict, data)

    def test_jsonl_errors_name_the_line(self):
        lines = (DEMO / 'offers.jsonl').read_text(encoding='utf-8').splitlines()
        broken = json.loads(lines[1])
        broken['offer']['version'] = 0
        text = '\n'.join([lines[0], '', json.dumps(broken), lines[0]])
        self.assertInvalid({('line[3].offer.version', 'out_of_range'), ('line[4].offer.offer_id', 'duplicate_id')},
                           c.parse_offers, text)

    def test_format_idr_uses_indonesian_separators(self):
        self.assertEqual([c.format_idr(n) for n in (0, 999, 360_000, 14_600_000)],
                         ['Rp0', 'Rp999', 'Rp360.000', 'Rp14.600.000'])

    def test_file_digest_ignores_checkout_line_endings(self):
        self.assertEqual(c.file_digest(b'a\r\nb\r\n'), c.file_digest(b'a\nb\n'))
        self.assertNotEqual(c.text_digest('a\r\nb'), c.text_digest('a\nb'))


class RoundTripTests(ContractCase):
    def test_demo_records_survive_json(self):
        for offer in self.offers:
            self.assertEqual(c.OfferBundle.from_json(offer.to_json()), offer)
        self.assertEqual(c.Scenario.from_json(self.scenario.to_json()), self.scenario)

    def test_envelope_survives_json_with_exact_cost(self):
        usage = c.Usage(input_tokens=812, output_tokens=None, cost=Decimal('0.0000406'), currency='USD',
                        cost_basis='planning rate')
        envelope = result(usage=usage)
        self.assertEqual(json.loads(envelope.to_json())['usage']['cost'], '0.0000406')
        self.assertEqual(c.EvidenceResult.from_json(envelope.to_json()), envelope)

    def test_scenario_hash_depends_on_values_only(self):
        self.assertEqual(c.Scenario.from_json(self.scenario.to_json()).scenario_hash, self.scenario.scenario_hash)
        changed = replace(self.scenario, office_days_per_month=19)
        self.assertNotEqual(changed.scenario_hash, self.scenario.scenario_hash)


class ChargeTests(ContractCase):
    def test_free_included_missing_and_irrelevant_stay_distinct(self):
        free = charge(treatment='free', amount_idr=0)
        included = charge(treatment='included', amount_idr=None, included_in='chg-rent')
        missing = charge(amount_idr=None, status='unknown')
        irrelevant = charge(treatment='not_applicable', amount_idr=None, status='not_applicable', claim_ids=())
        self.assertEqual(len({free, included, missing, irrelevant}), 4)
        self.assertEqual([x.amount_idr for x in (free, included, missing, irrelevant)], [0, None, None, None])

    def test_a_missing_amount_cannot_claim_to_be_known(self):
        self.assertInvalid({('status', 'status_mismatch')}, charge, amount_idr=None)
        self.assertInvalid({('status', 'status_mismatch')}, charge, status='unknown')

    def test_observed_values_need_evidence_and_assumptions_need_an_id(self):
        self.assertInvalid({('claim_ids', 'missing_evidence')}, charge, claim_ids=())
        self.assertInvalid({('assumption_id', 'status_mismatch')}, charge, status='user_assumed', claim_ids=())

    def test_inclusion_needs_its_parent(self):
        self.assertInvalid({('included_in', 'status_mismatch')}, charge, treatment='included', amount_idr=None)

    def test_capped_inclusion_keeps_the_excess_unknown(self):
        capped = charge(treatment='capped', amount_idr=None, status='unknown', included_in='chg-rent',
                        conditions='Gratis sampai 100 kWh')
        self.assertIsNone(capped.amount_idr)
        self.assertInvalid({('conditions', 'required')}, replace, capped, conditions=None)

    def test_ranges(self):
        ranged = charge(amount_idr=None, amount_min_idr=200_000, amount_max_idr=300_000)
        self.assertEqual(ranged.status, 'observed')
        self.assertInvalid({('amount_max_idr', 'invalid_range')}, replace, ranged, amount_max_idr=100_000)
        self.assertInvalid({('amount_min_idr', 'invalid_range')}, charge, amount_min_idr=1)

    def test_deposit_must_state_refundability(self):
        self.assertInvalid({('refundable', 'required')}, charge, category='deposit', cadence='one_time')


class OfferTests(ContractCase):
    def test_ordinary_rent_periods_cannot_overlap(self):
        offer = self.offers[0].offer
        extra = replace(offer.charges[0], charge_id='chg-A-rent-2', from_month=3)
        self.assertInvalid({(f'charges[{len(offer.charges)}].from_month', 'overlapping_months')},
                           replace, offer, charges=offer.charges + (extra,))

    def test_inclusion_must_point_to_a_charge_of_the_offer(self):
        offer = self.offers[1].offer
        self.assertInvalid({('charges[3].included_in', 'unknown_reference')}, replace, offer,
                           charges=offer.charges[:3] + (replace(offer.charges[3], included_in='chg-else'),))

    def test_with_version_moves_every_charge(self):
        offer = self.offers[0].offer.with_version(2, 1)
        self.assertEqual({offer.version, *(x.offer_version for x in offer.charges)}, {2})
        self.assertEqual(offer.supersedes, 1)

    def test_a_bundle_rejects_a_quote_that_is_not_in_the_text(self):
        data = self.offers[0].to_dict()
        ref = data['claims'][0]['evidence_ref']
        ref['quote'] = ref['quote'].replace('1,8', '1,6')
        self.assertInvalid({('claims[0].evidence_ref.quote', 'span_mismatch')}, c.OfferBundle.from_dict, data)

    def test_a_bundle_rejects_mixed_data_and_stored_assumptions(self):
        bundle = self.offers[0]
        real = replace(bundle.observations[0], data_kind='real')
        self.assertInvalid({('observations[0].data_kind', 'mixed_data_kinds')}, replace, bundle, observations=(real,))
        assumed = replace(bundle.offer.availability, status='user_assumed', claim_ids=(), assumption_id='asm-1')
        self.assertInvalid({('offer.availability.assumption_id', 'assumption_in_offer')}, replace, bundle,
                           offer=replace(bundle.offer, availability=assumed))

    def test_partial_coordinates_and_missing_legs(self):
        self.assertInvalid({('lon', 'partial_coordinates')}, c.Location, location_id='loc-1', lat=-6.2, lon=None,
                           precision='property', source='invented')
        self.assertInvalid({('lat', 'out_of_range')}, c.Location, location_id='loc-1', lat=106.8, lon=-6.2,
                           precision='property', source='invented')
        self.assertIsNone(replace(self.offers[0].routes[0], return_minutes=None).roundtrip_minutes)


class SpanTests(ContractCase):
    def test_offsets_count_unicode_characters(self):
        text = '🏠 Sewa 2,1 jt/bln'
        ref = c.EvidenceRef(kind='text_span', sha256=c.text_digest(text), text_id='t', start=7, end=17)
        self.assertEqual(c.verify_span(ref, text), '2,1 jt/bln')
        self.assertInvalid({('sha256', 'digest_mismatch')}, c.verify_span, ref, text + ' ')
        self.assertInvalid({('end', 'invalid_span')}, c.verify_span, replace(ref, end=99), text)

    def test_reference_kinds_do_not_mix(self):
        self.assertInvalid({('pointer', 'invalid_evidence')}, c.EvidenceRef, kind='structured', sha256=DIGEST,
                           document='a.csv', row=2)
        cell = c.EvidenceRef(kind='structured', sha256=DIGEST, document='a.csv', row=2, column='sewa')
        self.assertInvalid({('quote', 'invalid_evidence')}, replace, cell, quote='x')


class ScenarioTests(ContractCase):
    def test_monthly_schedule_must_cover_the_stay_and_fit_each_month(self):
        self.assertInvalid({('office_days_by_month', 'wrong_length')}, replace, self.scenario,
                           office_days_by_month=(20, 20))
        self.assertInvalid({('office_days_by_month[1]', 'out_of_range')}, replace, self.scenario,
                           move_in_date=date(2027, 1, 1), office_days_by_month=(20, 29, 20, 20, 20, 20))
        varied = replace(self.scenario, office_days_by_month=(20, 0, 20, 20, 20, 20))
        self.assertEqual(varied.schedule, (20, 0, 20, 20, 20, 20))

    def test_assumption_values_match_their_field(self):
        base = self.scenario.assumptions[0]
        for changes, path in (({'value': True}, 'value'), ({'value': -1}, 'value'), ({'value': 1.5}, 'value'),
                              ({'key': None}, 'key'), ({'field': 'offer.availability', 'key': None}, 'value'),
                              ({'field': 'facility.present', 'key': 'pool', 'value': True}, 'key')):
            with self.subTest(changes=changes):
                self.assertInvalid({(path, f'invalid_{path}')}, replace, base, **changes)

    def test_one_assumption_per_target(self):
        again = replace(self.scenario.assumptions[0], assumption_id='asm-again', value=1)
        self.assertInvalid({('assumptions[1]', 'duplicate_target')}, replace, self.scenario,
                           assumptions=self.scenario.assumptions + (again,))


class EnvelopeTests(ContractCase):
    def test_failure_carries_an_error_and_no_output(self):
        error = c.ProviderError(category='timeout', message='no answer in 30 s')
        failed = result(status='retryable', error=error, classifications=())
        self.assertEqual(failed.error.category, 'timeout')
        self.assertInvalid({('error', 'status_mismatch')}, result, status='retryable', classifications=())
        self.assertInvalid({('classifications', 'invalid_value')}, result, status='retryable', error=error)

    def test_invalid_output_goes_to_review(self):
        error = c.ProviderError(category='malformed_output', message='not JSON')
        self.assertInvalid({('review_required', 'status_mismatch')}, result, status='invalid', error=error,
                           classifications=())

    def test_unknown_labels_and_bad_probabilities_are_rejected(self):
        good = result().classifications[0]
        self.assertInvalid({('label', 'unknown_value')}, replace, good, label='maybe')
        self.assertInvalid({('confidence', 'out_of_range')}, replace, good, confidence=1.2)
        self.assertInvalid({('confidence', 'not_finite')}, replace, good, confidence=float('nan'))
        self.assertInvalid({('probabilities', 'invalid_distribution')}, replace, good,
                           probabilities={'separate': 0.5, 'included': 0.2})

    def test_replay_key_changes_with_input_prompt_and_policy_only(self):
        text = self.offers[0].texts[0]
        request = c.TaskRequest(task='extract', input_id='A', policy_scope='demo', text=text, fields=('deposit',))
        key = c.replay_key(request, provider_info())
        self.assertEqual(c.replay_key(replace(request, input_id='renamed'), provider_info()), key)
        others = {c.replay_key(replace(request, policy_scope='other'), provider_info()),
                  c.replay_key(replace(request, fields=('rent_ordinary',)), provider_info()),
                  c.replay_key(request, provider_info(prompt_version='2')),
                  c.replay_key(request, provider_info(settings={'temperature': 0}))}
        self.assertEqual(len(others | {key}), 5)


class PolicyAndReportTests(ContractCase):
    def test_a_granted_action_needs_a_basis(self):
        values = dict(source_id='s', policy_version='1', reviewed_at=None, evidence_url=None, permission_ref=None,
                      scope='recheck pending', acquisition_modes=(), allowed_fields=(),
                      external_processing='unreviewed', retention='unreviewed', retention_days=None,
                      publication_scope='none', attribution=None, review_by=None, reviewer=None)
        pending = c.SourcePolicy(**values)
        self.assertInvalid({('permission_ref', 'missing_basis'), ('reviewed_at', 'missing_basis'),
                            ('reviewer', 'missing_basis')}, replace, pending, external_processing='allowed')

    def test_empty_denominator_has_no_value(self):
        self.assertInvalid({('value', 'zero_denominator')}, c.Metric, name='false_affordability', value=Decimal(0),
                           unit='share', numerator=0, denominator=0)
        absent = c.Metric(name='false_affordability', value=None, unit='share', numerator=0, denominator=0,
                          unavailable_reason='no verified recommended offers')
        self.assertIsNone(absent.value)


if __name__ == '__main__':
    unittest.main()
