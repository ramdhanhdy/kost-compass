"""All records are invented."""

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from kost_compass.contracts import ContractError, parse_offers
from kost_compass.ingest import commit_import, manual_entry, plan_import
from kost_compass.store import open_store

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 26, 6, tzinfo=timezone.utc)
RECORD = {
    'source_id': 'example-synthetic', 'record_key': 'kamar-1', 'data_kind': 'synthetic',
    'observed_at': '2026-12-26T09:00:00+07:00', 'property_name': 'Kos Contoh (simulasi)',
    'rent_monthly_idr': '1800000', 'electricity_idr': '', 'water_idr': 'included',
    'deposit_idr': '500000', 'deposit_refundable': 'yes', 'facilities': 'private_bathroom',
    'destination_id': 'office-demo', 'travel_mode': 'mixed', 'outbound_minutes': '20',
    'return_minutes': '25', 'outbound_cost_idr': '5000', 'return_cost_idr': '5000',
    'text': 'Sewa 1,8 jt/bln. WA 081234567890',
}


def jsonl(*records):
    return ''.join(json.dumps(r) + '\n' for r in records).encode()


def csv_bytes(*records):
    columns = list(dict.fromkeys(k for r in records for k in r))
    lines = [','.join(columns)]
    lines += [','.join(f'"{r.get(c, "")}"' for c in columns) for r in records]
    return '\n'.join(lines).encode()


def plan(data, fmt='jsonl', **extra):
    return plan_import(data, fmt, document=f'contoh.{fmt}', now=NOW, **extra)


class ImportTests(unittest.TestCase):
    def test_unknown_stays_unknown_and_text_is_redacted(self):
        for fmt, data in (('csv', csv_bytes(RECORD)), ('jsonl', jsonl(RECORD))):
            with self.subTest(fmt=fmt):
                result = plan(data, fmt)
                self.assertEqual(result.errors, ())
                (bundle,) = result.bundles
                charges = {c.category: c for c in bundle.offer.charges}
                self.assertNotIn('electricity', charges)
                self.assertEqual(charges['rent'].amount_idr, 1800000)
                self.assertIsNone(charges['water'].amount_idr)
                self.assertEqual(charges['water'].included_in, charges['rent'].charge_id)
                self.assertIsNone(bundle.offer.billing_interval.months)
                self.assertNotIn('0812', bundle.to_json())
                self.assertEqual(result.redactions, {'phone': 1})

    def test_row_errors_name_the_row_and_column(self):
        bad = dict(RECORD, record_key='kamar-2', rent_monthly_idr='1,8jt', deposit_idr='-5',
                   observed_at='2026-12-26T09:00:00', lat='-6.2', surprise='x')
        result = plan(jsonl(RECORD, bad))
        self.assertEqual({e.path for e in result.errors},
                         {f'line[2].{c}' for c in
                          ('rent_monthly_idr', 'deposit_idr', 'observed_at', 'lon', 'surprise')})
        self.assertEqual(len(result.bundles), 1)

    def test_bool_and_float_money_are_rejected(self):
        for value in (True, 1800000.0):
            with self.subTest(value=value):
                result = plan(jsonl(dict(RECORD, rent_monthly_idr=value)))
                self.assertEqual([e.path for e in result.errors], ['line[1].rent_monthly_idr'])

    def test_dry_run_writes_nothing_and_a_plan_with_errors_cannot_commit(self):
        with open_store() as store:
            good = plan(jsonl(RECORD), store=store)
            self.assertEqual(store.list_offers(), ())
            broken = plan(jsonl(RECORD, dict(RECORD, record_key='')), store=store)
            with self.assertRaises(ContractError):
                commit_import(broken, store)
            self.assertEqual(store.list_offers(), ())
            self.assertEqual([s.outcome for s in commit_import(good, store)], ['created'])

    def test_duplicates_are_reported_within_the_file_and_against_the_store(self):
        twice = plan(jsonl(RECORD, RECORD))
        self.assertEqual([(d.row, d.kind, d.other_row) for d in twice.duplicates],
                         [(2, 'repeated_in_file', 1)])
        self.assertEqual(len(twice.bundles), 1)
        clash = plan(jsonl(RECORD, dict(RECORD, rent_monthly_idr='1900000')))
        self.assertEqual([e.path for e in clash.errors], ['line[2].record_key'])

        with open_store() as store:
            commit_import(plan(jsonl(RECORD), store=store), store)
            again = plan(jsonl(RECORD), store=store)
            self.assertEqual([d.kind for d in again.duplicates], ['already_stored_same'])
            self.assertEqual([s.outcome for s in commit_import(again, store)], ['unchanged'])
            changed = plan(jsonl(dict(RECORD, rent_monthly_idr='1900000')), store=store)
            self.assertEqual([d.kind for d in changed.duplicates], ['already_stored_changed'])
            self.assertEqual([s.outcome for s in commit_import(changed, store)], ['new_version'])
            renamed = plan(jsonl(dict(RECORD, offer_id='other')), store=store)
            self.assertEqual([e.code for e in renamed.errors], ['identity_conflict'])

    def test_unknown_source_and_mixed_kinds_are_refused(self):
        result = plan(jsonl(dict(RECORD, source_id='nobody-knows')))
        self.assertEqual([e.code for e in result.errors], ['no_policy'])
        self.assertEqual(result.bundles, ())
        known = plan(jsonl(dict(RECORD, source_id='mamikos')))
        self.assertEqual(known.errors, ())
        self.assertEqual(len(known.bundles), 1)
        mixed = plan(jsonl(RECORD, dict(RECORD, record_key='k2', data_kind='real')))
        self.assertEqual([e.code for e in mixed.errors], ['mixed_data_kinds'])

    def test_supplied_bundles_import_and_unredacted_ones_are_refused(self):
        demo = (ROOT / 'examples/demo/offers.jsonl').read_bytes()
        source = parse_offers(demo.decode())[0].observations[0].source_id
        policy = plan(jsonl(RECORD)).policies[0]
        from dataclasses import replace
        result = plan(demo, policies={source: replace(policy, source_id=source)})
        self.assertEqual(result.errors, ())
        self.assertEqual([b.offer_id for b in result.bundles], ['A', 'B', 'C'])

        bundle = plan(jsonl(RECORD)).bundles[0].to_dict()
        bundle['property']['area'] = 'WA 081234567890'
        refused = plan(jsonl(bundle))
        self.assertEqual([(e.path, e.code) for e in refused.errors],
                         [('line[1].property.area', 'private_data')])

    def test_a_contact_link_is_refused_as_source_url_on_both_paths(self):
        for url in ('https://wa.me/6281234567890', 'https://api.whatsapp.com/send?phone=6281234567890'):
            with self.subTest(url=url):
                row = plan(jsonl(dict(RECORD, source_url=url)))
                self.assertEqual([(e.path, e.code) for e in row.errors],
                                 [('line[1].source_url', 'private_data')])
                self.assertEqual(row.bundles, ())

                bundle = plan(jsonl(RECORD)).bundles[0].to_dict()
                bundle['observations'][0]['canonical_url'] = url
                full = plan(jsonl(bundle))
                self.assertEqual([(e.path, e.code) for e in full.errors],
                                 [('line[1].observations[0].canonical_url', 'private_data')])
                self.assertEqual(full.bundles, ())

    def test_a_bundle_with_two_rents_cannot_call_the_charge_observed(self):
        bundle = plan(jsonl(RECORD)).bundles[0].to_dict()
        first = next(c for c in bundle['claims'] if c['field'] == 'rent_ordinary')
        bundle['claims'].append(dict(first, claim_id='clm-second-rent', normalized_value=2900000,
                                     raw_value='2900000', subject_id=bundle['room_type']['room_type_id']))
        index, rent = next((i, c) for i, c in enumerate(bundle['offer']['charges']) if c['category'] == 'rent')
        refused = plan(jsonl(bundle))
        self.assertEqual([(e.path, e.code) for e in refused.errors],
                         [(f'line[1].offer.charges[{index}].status', 'conflicting_evidence')])
        self.assertEqual(refused.bundles, ())

        rent.update(status='conflicting', amount_idr=None)
        self.assertEqual(plan(jsonl(bundle)).errors, ())

    def test_manual_entry_takes_an_annual_price_as_an_upfront_interval(self):
        result = manual_entry({'record_key': 'tahunan', 'data_kind': 'synthetic',
                               'rent_interval_idr': 18000000, 'billing_months': 12}, now=NOW)
        self.assertEqual(result.errors, ())
        rent = result.bundles[0].offer.charges[0]
        self.assertEqual((rent.cadence, rent.due_at, rent.amount_idr), ('per_interval', 'signing', 18000000))

    def test_size_limit_and_blank_templates(self):
        big = plan(b'x' * 2_000_001)
        self.assertEqual([e.code for e in big.errors], ['too_large'])
        for fmt in ('csv', 'jsonl'):
            with self.subTest(fmt=fmt):
                result = plan((ROOT / f'examples/import-template.{fmt}').read_bytes(), fmt)
                self.assertEqual((result.rows, result.errors, result.bundles), (0, (), ()))


if __name__ == '__main__':
    unittest.main()
