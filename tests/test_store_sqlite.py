"""Store behavior. All offers, prices and results here are invented test data."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from kost_compass.contracts import (
    Assumption, Classification, ContractError, DataKind, EvidenceResult, OfferBundle, ReplayMissError,
    ReviewDecision, Run, StaleVersionError, TaskRequest, ProviderInfo, WorkState, read_offers, read_scenario,
    replay_key,
)
from kost_compass.store import migrations, open_store

DEMO = Path(__file__).resolve().parents[1] / 'examples' / 'demo'
NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)


def demo() -> dict[str, OfferBundle]:
    return {b.offer_id: b for b in read_offers(DEMO / 'offers.jsonl')}


def resighted(bundle: OfferBundle, days: int = 1) -> OfferBundle:
    """The same listing seen again later, under a new observation ID."""
    old = bundle.offer.observation_id
    data = OfferBundle.from_json(bundle.to_json().replace(f'"{old}"', f'"{old}-again{days}"'))
    return replace(data, observations=tuple(
        replace(o, observed_at=o.observed_at + timedelta(days=days)) for o in data.observations))


def repriced(bundle: OfferBundle, amount: int) -> OfferBundle:
    charges = tuple(replace(c, amount_idr=amount) if c.category == 'rent' else c for c in bundle.offer.charges)
    return replace(bundle, offer=replace(bundle.offer, charges=charges))


def review(decision_id: str, version: int) -> ReviewDecision:
    return ReviewDecision(decision_id=decision_id, claim_id='clm-C-rent', claim_version=version,
                          action='accept', before_value=2100000, after_value=2100000,
                          reason='simulated', reviewer='tester', decided_at=NOW)


def cached_result(bundle: OfferBundle) -> EvidenceResult:
    provider = ProviderInfo(provider='rules', model=None, model_version=None, endpoint=None,
                            prompt_version='rules-1', prompt_digest='sha256:' + '1' * 64,
                            schema_digest='sha256:' + '2' * 64, settings={})
    request = TaskRequest(task='extract', input_id=bundle.texts[0].text_id, policy_scope='test',
                          text=bundle.texts[0], fields=('rent_ordinary',))
    return EvidenceResult(
        contract_version='1.0', task='extract', input_id=request.input_id,
        input_digest=request.input_digest, replay_key=replay_key(request, provider), provider=provider,
        status='succeeded', delivery='local', attempts=1, started_at=NOW, elapsed_ms=1,
        usage={'input_tokens': None, 'output_tokens': None, 'cost': '0', 'currency': 'USD',
               'cost_basis': 'local'})


class FileStoreCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'store.sqlite3'


class OfferTests(FileStoreCase):
    def test_repeat_sighting_adds_no_second_offer(self):
        bundle = demo()['C']
        with open_store() as store:
            self.assertEqual(store.record_sighting(bundle).outcome, 'created')
            rerun = store.record_sighting(bundle)
            self.assertEqual((rerun.outcome, rerun.version, rerun.observation_added), ('unchanged', 1, False))
            later = store.record_sighting(resighted(bundle))
            self.assertEqual((later.outcome, later.version, later.observation_added), ('unchanged', 1, True))
            self.assertEqual(len(store.list_offers()), 1)
            self.assertEqual(len(store.offer_history('C')), 1)
            # The newer evidence is current, so freshness does not go stale.
            self.assertEqual(store.get_offer('C').offer.observation_id, 'obs-C-1-again1')

    def test_changed_price_creates_a_version_and_keeps_the_old_one(self):
        first = demo()['C']
        changed = repriced(resighted(first), 2_200_000)
        with open_store() as store:
            store.record_sighting(first)
            sighting = store.record_sighting(changed)
            self.assertEqual((sighting.outcome, sighting.version), ('new_version', 2))
            old, new = store.offer_history('C')
            self.assertEqual(old, first)
            self.assertEqual((new.offer.version, new.offer.supersedes), (2, 1))
            self.assertEqual({c.offer_version for c in new.offer.charges}, {2})
            self.assertEqual(store.list_offers(), (new,))
            self.assertEqual(store.get_offer('C', 1), first)
            # A price that returns is a third version, not a rewrite of the first.
            back = store.record_sighting(resighted(first, days=2))
            self.assertEqual((back.outcome, back.version), ('new_version', 3))

    def test_room_types_of_one_property_stay_separate(self):
        with open_store() as store:
            for bundle in demo().values():
                store.record_sighting(bundle)
            self.assertEqual([b.offer_id for b in store.list_offers()], ['A', 'B', 'C'])
            self.assertEqual(len(store.list_offers(data_kind=DataKind.SYNTHETIC)), 3)
            self.assertEqual(store.list_offers(data_kind=DataKind.REAL), ())

    def test_identity_and_observation_conflicts_are_rejected_without_a_trace(self):
        bundle = demo()['C']
        stolen = replace(bundle, offer=replace(bundle.offer, offer_id='Z'))
        moved = replace(bundle, offer=replace(bundle.offer, source_offer_key='other-key'))
        edited = replace(bundle, observations=(replace(bundle.observations[0], language='en'),))
        with open_store() as store:
            store.record_sighting(bundle)
            for wrong, code in ((stolen, 'identity_conflict'), (moved, 'identity_conflict'),
                                (edited, 'immutable_observation')):
                with self.subTest(code=code), self.assertRaises(ContractError) as caught:
                    store.record_sighting(wrong)
                self.assertEqual(caught.exception.errors[0].code, code)
            self.assertEqual(store.list_offers(), (bundle,))

    def test_interrupted_write_leaves_nothing_and_a_resumed_batch_has_no_duplicates(self):
        first, other = demo()['C'], demo()['A']
        batch = (first, repriced(resighted(first), 2_200_000), other)
        with open_store(self.path) as store:
            store.record_sighting(first)
        breaker = sqlite3.connect(self.path)
        breaker.execute("CREATE TRIGGER interrupt BEFORE INSERT ON sightings BEGIN SELECT RAISE(ABORT, 'x'); END")
        breaker.commit()
        with open_store(self.path) as store, self.assertRaises(sqlite3.IntegrityError):
            store.record_sighting(batch[1])
        # The observation inserted before the failure was rolled back with it.
        stored = breaker.execute('SELECT observation_id FROM observations').fetchall()
        self.assertEqual(stored, [('obs-C-1',)])
        breaker.execute('DROP TRIGGER interrupt')
        breaker.commit()
        breaker.close()
        for _ in range(2):  # resume, then run the whole batch once more
            with open_store(self.path) as store:
                for bundle in batch:
                    store.record_sighting(bundle)
        with open_store(self.path) as store:
            self.assertEqual([b.offer.version for b in store.offer_history('C')], [1, 2])
            self.assertEqual([b.offer_id for b in store.list_offers()], ['A', 'C'])

    def test_purge_removes_the_observation_and_what_was_derived_from_it(self):
        first = demo()['C']
        second = repriced(resighted(first), 2_200_000)
        result = cached_result(first)
        with open_store(self.path) as store:
            store.record_sighting(first)
            store.record_sighting(second)
            store.put_replay(result)
            store.add_review(review('rev-1', 1))
            counts = store.purge_observation('obs-C-1')
            self.assertEqual(
                {k: counts[k] for k in ('observations', 'offer_versions', 'replays', 'reviews')},
                {'observations': 1, 'offer_versions': 1, 'replays': 1, 'reviews': 1})
            self.assertEqual([b.offer.version for b in store.offer_history('C')], [2])
            self.assertEqual(store.list_reviews('clm-C-rent'), ())
            with self.assertRaises(ReplayMissError):
                store.get_replay(result.replay_key)
            self.assertEqual(store.purge_observation('obs-C-1')['sightings'], 0)

    def test_purge_finds_a_classification_under_another_input_id(self):
        bundles = demo()

        def classified(bundle, *questions):
            request = TaskRequest(task='classify', input_id=f'request-{bundle.offer_id}', policy_scope='test',
                                  text=bundle.texts[0], questions=questions)
            base = cached_result(bundle)
            return replace(base, task='classify', input_id=request.input_id,
                           input_digest=request.input_digest, replay_key=replay_key(request, base.provider),
                           classifications=tuple(
                               Classification(field=q, label='unknown', confidence=None, probabilities=None,
                                              review_required=True) for q in questions),
                           review_required=True)

        # A subset of the questions, not in their declared order.
        purged = classified(bundles['C'], 'bathroom', 'electricity')
        kept = classified(bundles['A'], 'bathroom', 'electricity')
        with open_store() as store:
            for bundle in (bundles['A'], bundles['C']):
                store.record_sighting(bundle)
            store.put_replay(purged)
            store.put_replay(kept)
            self.assertEqual(store.purge_observation('obs-C-1')['replays'], 1)
            with self.assertRaises(ReplayMissError):
                store.get_replay(purged.replay_key)
            self.assertEqual(store.get_replay(kept.replay_key), kept)


class UserStateTests(FileStoreCase):
    def test_override_replaces_by_target_and_reset_restores_without_touching_the_offer(self):
        bundle = demo()['C']

        def guess(assumption_id, value):
            return Assumption(assumption_id=assumption_id, offer_id='C', field='charge.amount_idr',
                              key='electricity', value=value, created_at=NOW)

        with open_store() as store:
            store.record_sighting(bundle)
            store.set_override('s', guess('one', 100000))
            store.set_override('s', guess('two', 150000))
            self.assertEqual([a.value for a in store.list_overrides('s')], [150000])
            self.assertEqual(store.list_overrides('another-scenario'), ())
            self.assertFalse(store.reset_override('s', 'one', at=NOW))
            self.assertTrue(store.reset_override('s', 'two', at=NOW))
            self.assertFalse(store.reset_override('s', 'two', at=NOW))
            self.assertEqual(store.list_overrides('s'), ())
            self.assertEqual(store.get_offer('C'), bundle)

    def test_stale_writes_are_rejected(self):
        scenario = read_scenario(DEMO / 'office20.json')
        with open_store() as store:
            self.assertEqual(store.add_review(review('rev-1', 1)), 2)
            with self.assertRaises(StaleVersionError):
                store.add_review(review('rev-2', 1))
            self.assertEqual([d.decision_id for d in store.list_reviews('clm-C-rent')], ['rev-1'])

            store.save_scenario(scenario)
            store.save_scenario(scenario)
            with self.assertRaises(StaleVersionError):
                store.save_scenario(replace(scenario, stay_months=12))
            self.assertEqual(store.get_scenario(scenario.scenario_id), scenario)

    def test_replay_hits_exactly_and_a_miss_raises(self):
        result = cached_result(demo()['C'])
        with open_store(self.path) as store:
            store.put_replay(result)
        with open_store(self.path) as store, mock.patch('socket.socket', side_effect=AssertionError('network')):
            self.assertEqual(store.get_replay(result.replay_key), result)
            with self.assertRaises(ReplayMissError):
                store.get_replay('sha256:' + '0' * 64)

    def test_work_is_claimed_once_and_recovered_after_the_lease_expires(self):
        with open_store(self.path) as store:
            self.assertEqual(store.enqueue_work('run', ['k1', 'k2', 'k1']), 2)
            self.assertEqual(store.claim_work('run', now=NOW, lease_seconds=60).key, 'k1')
            self.assertEqual(store.claim_work('run', now=NOW, lease_seconds=60).key, 'k2')
            store.finish_work('run', 'k2', WorkState.SUCCEEDED)
            self.assertIsNone(store.claim_work('run', now=NOW + timedelta(seconds=59), lease_seconds=60))
        with open_store(self.path) as store:  # restart after a crash
            self.assertEqual(store.enqueue_work('run', ['k1', 'k2']), 0)
            item = store.claim_work('run', now=NOW + timedelta(seconds=60), lease_seconds=60)
            self.assertEqual((item.key, item.attempts), ('k1', 2))
            self.assertEqual([w.state for w in store.list_work('run')], ['running', 'succeeded'])


class MigrationTests(FileStoreCase):
    def test_failed_migration_rolls_back_and_keeps_the_data(self):
        with open_store(self.path) as store:
            store.record_sighting(demo()['C'])
        number = migrations.MIGRATIONS[-1][0] + 1
        broken = migrations.MIGRATIONS + ((number, ('CREATE TABLE half (x)', 'NOT SQL')),)
        with mock.patch('kost_compass.store.sqlite.MIGRATIONS', broken), self.assertRaises(sqlite3.Error):
            open_store(self.path)
        with open_store(self.path) as store:
            self.assertEqual(store.schema_version(), number - 1)
            self.assertEqual(len(store.list_offers()), 1)
        db = sqlite3.connect(self.path)
        self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name = 'half'").fetchone())
        db.close()

    def test_database_from_a_newer_build_is_refused(self):
        open_store(self.path).close()
        db = sqlite3.connect(self.path)
        db.execute('PRAGMA user_version = 999')
        db.close()
        with self.assertRaises(ContractError):
            open_store(self.path)


if __name__ == '__main__':
    unittest.main()
