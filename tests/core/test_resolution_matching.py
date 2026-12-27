"""Entity matching. Every listing, place and price here is invented test data."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

from kost_compass.contracts import (
    ContractError, Location, OfferBundle, Relationship, ResolutionDecision, read_offers,
)
from kost_compass.resolution import (
    build_records, candidate_pairs, group, merge, revert, split, suggest_edges,
)
from kost_compass.store import open_store

DEMO = Path(__file__).resolve().parents[2] / 'examples' / 'demo'
NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
LAT, LON = -6.2400, 106.8000
REVIEW = {'reviewer': 'tester', 'rationale': 'simulated review', 'now': NOW}


def listing(obs: str, *, name: str = 'Kost Melati Contoh', room: str = 'Standar', source: str = 'sim-one',
            key: str | None = None, area: str = 'Contoh Barat', lat: float | None = LAT, lon: float | None = LON,
            rent: int = 1800000) -> OfferBundle:
    """A simulated listing built from demo offer A. Property and room IDs are per listing, as on import."""
    base = read_offers(DEMO / 'offers.jsonl')[0]
    key = key or obs
    observation = replace(base.observations[0], observation_id=obs, source_id=source, source_record_key=key,
                          content_digest='sha256:' + obs.encode().hex().ljust(64, '0'), canonical_url=None)
    location = None if lat is None else Location(location_id=f'loc-{obs}', lat=lat, lon=lon,
                                                 precision='property', source='simulated')
    prop = replace(base.property, property_id=f'prop-{obs}', display_name=name, area=area,
                   location_id=location.location_id if location else None)
    room_type = replace(base.room_type, room_type_id=f'room-{obs}', property_id=prop.property_id,
                        room_label=room, facilities=())
    charges = tuple(replace(c, amount_idr=rent) if c.category == 'rent' else c
                    for c in base.offer.charges)
    offer = replace(base.offer, offer_id=f'offer-{source}-{key}', room_type_id=room_type.room_type_id,
                    observation_id=obs, source_offer_key=key, charges=charges)
    # Demo claims point at the demo observation; they move with it.
    claims = tuple(replace(c, observation_id=obs) for c in base.claims)
    return replace(base, offer=offer, observations=(observation,), property=prop, room_type=room_type,
                   location=location, claims=claims, texts=(), routes=())


def suggested(*bundles: OfferBundle) -> dict:
    return {(e.left_observation_id, e.right_observation_id): e for e in suggest_edges(bundles, now=NOW)}


class SuggestionTests(unittest.TestCase):
    def one(self, left: OfferBundle, right: OfferBundle):
        edges = suggested(left, right)
        self.assertEqual(len(edges), 1)
        return next(iter(edges.values()))

    def test_same_building_different_rooms_stay_different_rooms(self):
        edge = self.one(listing('o1'), listing('o2', room='Deluxe', source='sim-two'))
        self.assertEqual(edge.relationship, Relationship.SAME_PROPERTY)
        self.assertEqual(edge.decision, ResolutionDecision.DEFER)

    def test_same_room_across_sources(self):
        edge = self.one(listing('o1'), listing('o2', name='Kos Melati Contoh', source='sim-two'))
        self.assertEqual(edge.relationship, Relationship.SAME_ROOM_TYPE)

    def test_same_brand_at_different_sites_is_distinct(self):
        edge = self.one(listing('o1'), listing('o2', lat=LAT + 0.02))
        self.assertEqual(edge.relationship, Relationship.DISTINCT)
        self.assertEqual(edge.decision, ResolutionDecision.KEEP_SEPARATE)

    def test_same_brand_without_a_location_is_not_a_match(self):
        edge = self.one(listing('o1', lat=None, lon=None), listing('o2', lat=None, lon=None))
        self.assertEqual(edge.relationship, Relationship.INSUFFICIENT_EVIDENCE)

    def test_same_point_with_another_name_or_number_is_not_a_match(self):
        for name in ('Kost Anggrek Simulasi', 'Kost Melati Contoh 2'):
            with self.subTest(name=name):
                edge = self.one(listing('o1'), listing('o2', name=name))
                self.assertEqual(edge.relationship, Relationship.INSUFFICIENT_EVIDENCE)

    def test_repeat_and_price_change_are_one_offer_with_both_versions_kept(self):
        for rent in (1800000, 2400000):
            with self.subTest(rent=rent):
                first = listing('o1', key='k1')
                later = listing('o2', key='k1', rent=rent)
                edge = self.one(first, later)
                self.assertEqual(edge.relationship, Relationship.SAME_OFFER)
                self.assertEqual(edge.decision, ResolutionDecision.DEFER)
                self.assertEqual(edge.features['rent_differs'], rent != 1800000)
                self.assertEqual(set(build_records([first, later])), {'o1', 'o2'})

    def test_reused_source_key_for_another_room_is_not_the_same_offer(self):
        edge = self.one(listing('o1', key='k1'), listing('o2', key='k1', room='Deluxe'))
        self.assertEqual(edge.relationship, Relationship.INSUFFICIENT_EVIDENCE)

    def test_spatial_block_finds_neighbours_across_a_cell_edge(self):
        records = build_records([listing('o1', name='Kost Satu', area='Utara', lat=-6.24001),
                                 listing('o2', name='Kost Dua', area='Selatan', lat=-6.23999)])
        self.assertEqual(candidate_pairs(records), {('o1', 'o2'): ('spatial',)})

    def test_rules_never_merge_on_their_own(self):
        edges = suggest_edges([listing('o1', key='k1'), listing('o2', key='k1'), listing('o3')], now=NOW)
        self.assertNotIn(ResolutionDecision.MERGE, {e.decision for e in edges})
        for level in (Relationship.SAME_PROPERTY, Relationship.SAME_ROOM_TYPE, Relationship.SAME_OFFER):
            self.assertEqual(group(['o1', 'o2', 'o3'], edges, level).groups, (('o1',), ('o2',), ('o3',)))

    def test_synthetic_and_real_records_are_not_matched(self):
        fake = listing('o2')
        real = replace(fake, data_kind='real',
                       observations=tuple(replace(o, data_kind='real') for o in fake.observations))
        with self.assertRaises(ContractError) as caught:
            suggest_edges([listing('o1'), real], now=NOW)
        self.assertEqual(caught.exception.errors[0].code, 'mixed_data_kinds')


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.store = open_store()
        self.addCleanup(self.store.close)

    def add(self, edge):
        self.store.add_edge(edge)
        return edge

    def history(self):
        return self.store.list_edges(include_superseded=True)

    def room_groups(self, *ids):
        return group(ids, self.history(), Relationship.SAME_ROOM_TYPE)

    def test_contradictory_triangle_groups_nothing_and_says_why(self):
        for edge in suggest_edges([listing('a'), listing('b'), listing('c', room='Deluxe')], now=NOW):
            self.add(edge)
        self.add(merge(self.history(), 'a', 'b', Relationship.SAME_ROOM_TYPE, **REVIEW))
        self.add(merge(self.history(), 'b', 'c', Relationship.SAME_ROOM_TYPE, **REVIEW))
        result = self.room_groups('a', 'b', 'c')
        self.assertEqual(result.groups, (('a',), ('b',), ('c',)))
        self.assertEqual(result.conflicts[0].apart, (('a', 'c'),))
        # One building all the same: the contradiction is about the room.
        building = group(['a', 'b', 'c'], self.history(), Relationship.SAME_PROPERTY)
        self.assertEqual(building.groups, (('a', 'b', 'c'),))

    def test_split_holds_against_an_indirect_link(self):
        for left, right in (('a', 'b'), ('b', 'c'), ('a', 'c')):
            self.add(merge(self.history(), left, right, Relationship.SAME_ROOM_TYPE, **REVIEW))
        self.add(split(self.history(), 'a', 'c', **REVIEW))
        result = self.room_groups('a', 'b', 'c')
        self.assertEqual(result.groups, (('a',), ('b',), ('c',)))
        self.assertEqual(len(result.conflicts), 1)

    def test_merge_split_and_undo_keep_every_step(self):
        later = dict(REVIEW, now=NOW + timedelta(minutes=1))
        self.add(merge(self.history(), 'b', 'a', Relationship.SAME_ROOM_TYPE, **REVIEW))
        self.assertEqual(self.room_groups('a', 'b').groups, (('a', 'b'),))
        self.add(split(self.history(), 'a', 'b', relationship=Relationship.SAME_PROPERTY, **REVIEW))
        self.assertEqual(self.room_groups('a', 'b').groups, (('a',), ('b',)))
        self.add(revert(self.history(), 'a', 'b', **later))
        self.assertEqual(self.room_groups('a', 'b').groups, (('a', 'b'),))
        self.assertEqual(len(self.history()), 3)
        self.assertEqual(len(self.store.list_edges()), 1)

    def test_undoing_the_first_merge_unmerges(self):
        self.add(merge(self.history(), 'a', 'b', Relationship.SAME_OFFER, **REVIEW))
        self.add(revert(self.history(), 'a', 'b', **REVIEW))
        self.assertEqual(self.room_groups('a', 'b').groups, (('a',), ('b',)))

    def test_invalid_manual_decisions_are_refused(self):
        with self.assertRaises(ContractError):
            split(self.history(), 'a', 'b', **REVIEW)
        with self.assertRaises(ContractError):
            merge(self.history(), 'a', 'b', Relationship.DISTINCT, **REVIEW)
        with self.assertRaises(ContractError):
            merge(self.history(), 'a', 'b', Relationship.SAME_OFFER, **dict(REVIEW, reviewer=' '))

    def test_rerunning_the_rules_adds_nothing_and_respects_the_reviewer(self):
        bundles = [listing('o1'), listing('o2')]
        for edge in suggest_edges(bundles, now=NOW):
            self.add(edge)
        self.assertEqual(suggest_edges(bundles, now=NOW + timedelta(days=1), history=self.history()), ())
        self.add(merge(self.history(), 'o1', 'o2', Relationship.SAME_ROOM_TYPE, **REVIEW))
        moved = [listing('o1'), listing('o2', lat=LAT + 0.02)]
        self.assertEqual(suggest_edges(moved, now=NOW, history=self.history()), ())


if __name__ == '__main__':
    unittest.main()
