"""Tests for Phase 4 live spatial search, H3 routing/caching, PostGIS catalog, and POST /api/search."""

from __future__ import annotations

from datetime import datetime, timezone
from math import ceil
import unittest
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kost_compass.contracts.base import CONTRACT_VERSION, ContractError, text_digest
from kost_compass.contracts.enums import (
    AssessmentStatus,
    DataKind,
    Facility,
    Objective,
    ReasonCode,
    RouteQuality,
    TravelMode,
)
from kost_compass.contracts.offers import OfferBundle
from kost_compass.contracts.scenarios import Destination, Scenario
from kost_compass.contracts.spatial import (
    DestinationPin,
    LocationConfidence,
    PropertySurroundings,
    SpatialFilters,
)
from kost_compass.geo import haversine_km
from kost_compass.routing import (
    HexRoute,
    InMemoryHexRouteCache,
    OsrmTableClient,
    PostgresHexRouteCache,
    attach_office_routes,
    cell_to_latlng,
    estimate_leg_fare_idr,
    latlng_to_res9_cell,
)
from kost_compass.web.spatial import (
    POSTGIS_CANDIDATE_QUERY,
    POSTGIS_NO_DESTINATION_QUERY,
    InMemorySpatialCatalog,
    PoiPoint,
    PostGISSpatialCatalog,
    SpatialOfferEntry,
    SpatialSearchService,
    create_spatial_router,
)

NOW = datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc)
SCBD_PIN = DestinationPin(
    label='Pacific Century Place SCBD',
    lat=-6.22541,
    lon=106.80962,
    modes=(TravelMode.RIDE_HAILING,),
)


def _make_bundle(
    offer_id: str,
    *,
    name: str,
    area: str,
    lat: float | None,
    lon: float | None,
    rent_idr: int,
    minimum_months: int = 1,
    gender_label: str = 'Kost campur',
    precision: str = 'property',
    facilities: tuple[str, ...] = ('air_conditioning', 'private_bathroom', 'internet'),
    data_kind: str = 'synthetic',
) -> OfferBundle:
    text = f'Harga sewa Rp{rent_idr:,}/bulan termasuk listrik, tanpa deposit, min {minimum_months} bulan.'
    sha = text_digest(text)
    obs_id = f'obs-{offer_id}'
    txt_id = f'txt-{offer_id}'
    span = {'kind': 'text_span', 'sha256': sha, 'text_id': txt_id, 'start': 0, 'end': 10, 'quote': text[:10]}

    claims: list[dict[str, Any]] = [
        {
            'claim_id': f'{offer_id}-c-rent',
            'observation_id': obs_id,
            'subject_id': offer_id,
            'field': 'rent_ordinary',
            'raw_value': text[:10],
            'normalized_value': rent_idr,
            'unit': 'idr_per_month',
            'status': 'observed',
            'method': 'rule',
            'evidence_ref': span,
        },
        {
            'claim_id': f'{offer_id}-c-elec',
            'observation_id': obs_id,
            'subject_id': offer_id,
            'field': 'electricity_billing',
            'raw_value': text[:10],
            'normalized_value': 'included',
            'unit': 'label',
            'status': 'observed',
            'method': 'rule',
            'evidence_ref': span,
        },
        {
            'claim_id': f'{offer_id}-c-dep',
            'observation_id': obs_id,
            'subject_id': offer_id,
            'field': 'deposit',
            'raw_value': text[:10],
            'normalized_value': 0,
            'unit': 'idr',
            'status': 'observed',
            'method': 'rule',
            'evidence_ref': span,
        },
        {
            'claim_id': f'{offer_id}-c-min',
            'observation_id': obs_id,
            'subject_id': offer_id,
            'field': 'minimum_commitment',
            'raw_value': text[:10],
            'normalized_value': minimum_months,
            'unit': 'months',
            'status': 'observed',
            'method': 'rule',
            'evidence_ref': span,
        },
    ]

    facility_facts: list[dict[str, Any]] = []
    for fac in facilities:
        cid = f'{offer_id}-c-fac-{fac}'
        claims.append(
            {
                'claim_id': cid,
                'observation_id': obs_id,
                'subject_id': f'room-{offer_id}',
                'field': 'facility',
                'raw_value': text[:10],
                'normalized_value': True,
                'unit': 'boolean',
                'status': 'observed',
                'method': 'rule',
                'evidence_ref': span,
            }
        )
        facility_facts.append(
            {'facility': fac, 'present': True, 'status': 'observed', 'claim_ids': [cid]}
        )

    loc_id = f'loc-{offer_id}' if lat is not None and lon is not None else None
    return OfferBundle.from_dict(
        {
            'contract_version': CONTRACT_VERSION,
            'data_kind': data_kind,
            'offer': {
                'offer_id': offer_id,
                'version': 1,
                'room_type_id': f'room-{offer_id}',
                'observation_id': obs_id,
                'source_offer_key': f'https://example.test/{offer_id}',
                'billing_interval': {'months': 1, 'status': 'observed', 'claim_ids': [f'{offer_id}-c-rent']},
                'charges': [
                    {
                        'charge_id': f'{offer_id}-rent',
                        'offer_version': 1,
                        'category': 'rent',
                        'treatment': 'payable',
                        'amount_idr': rent_idr,
                        'cadence': 'monthly',
                        'due_at': 'signing',
                        'status': 'observed',
                        'claim_ids': [f'{offer_id}-c-rent'],
                    },
                    {
                        'charge_id': f'{offer_id}-elec',
                        'offer_version': 1,
                        'category': 'electricity',
                        'treatment': 'included',
                        'amount_idr': None,
                        'cadence': 'monthly',
                        'due_at': 'during_month',
                        'status': 'observed',
                        'included_in': f'{offer_id}-rent',
                        'claim_ids': [f'{offer_id}-c-elec'],
                    },
                    {
                        'charge_id': f'{offer_id}-dep',
                        'offer_version': 1,
                        'category': 'deposit',
                        'treatment': 'free',
                        'amount_idr': 0,
                        'cadence': 'one_time',
                        'due_at': 'signing',
                        'status': 'observed',
                        'claim_ids': [f'{offer_id}-c-dep'],
                    },
                    {
                        'charge_id': f'{offer_id}-other',
                        'offer_version': 1,
                        'category': 'other',
                        'treatment': 'not_applicable',
                        'amount_idr': None,
                        'cadence': 'monthly',
                        'due_at': 'during_month',
                        'status': 'not_applicable',
                    },
                ],
                'minimum_commitment': {
                    'months': minimum_months,
                    'status': 'observed',
                    'claim_ids': [f'{offer_id}-c-min'],
                },
                'availability': {'state': 'unknown', 'status': 'unknown'},
            },
            'observations': [
                {
                    'observation_id': obs_id,
                    'source_id': 'test-source',
                    'source_record_key': f'rec-{offer_id}',
                    'canonical_url': f'https://example.test/{offer_id}',
                    'observed_at': NOW.isoformat(),
                    'content_digest': sha,
                    'parser_version': 'test-1',
                    'language': 'id',
                    'data_kind': data_kind,
                    'private_artifact_ref': None,
                    'policy_version': 'local-1',
                }
            ],
            'property': {
                'property_id': f'prop-{offer_id}',
                'display_name': name,
                'area': area,
                'location_id': loc_id,
                'resolution_status': 'confirmed',
            },
            'room_type': {
                'room_type_id': f'room-{offer_id}',
                'property_id': f'prop-{offer_id}',
                'room_label': gender_label,
                'facilities': facility_facts,
            },
            'location': (
                {
                    'location_id': loc_id,
                    'lat': lat,
                    'lon': lon,
                    'precision': precision,
                    'source': 'verified',
                }
                if loc_id is not None
                else None
            ),
            'routes': [],
            'claims': claims,
            'texts': [
                {
                    'text_id': txt_id,
                    'observation_id': obs_id,
                    'language': 'id',
                    'text': text,
                    'sha256': sha,
                }
            ],
        }
    )


def _make_scenario(
    *,
    stay_months: int = 3,
    office_days_per_month: int = 20,
    recurring_budget_idr: int | None = 4_000_000,
    move_in_limit_idr: int | None = 5_000_000,
    max_roundtrip_minutes: int | None = 90,
    max_commitment_months: int | None = None,
    mode: TravelMode = TravelMode.RIDE_HAILING,
    objective: Objective = Objective.HORIZON_AVERAGE,
    must_have: tuple[Facility, ...] = (
        Facility.AIR_CONDITIONING,
        Facility.PRIVATE_BATHROOM,
        Facility.INTERNET,
    ),
) -> Scenario:
    return Scenario(
        contract_version=CONTRACT_VERSION,
        scenario_id='contract-3mo-scbd',
        version=1,
        data_kind=DataKind.SYNTHETIC,
        as_of=NOW,
        stay_months=stay_months,
        office_days_per_month=office_days_per_month,
        destination=Destination(destination_id='user-office', label=SCBD_PIN.label),
        mode=mode,
        recurring_budget_idr=recurring_budget_idr,
        move_in_limit_idr=move_in_limit_idr,
        max_roundtrip_minutes=max_roundtrip_minutes,
        max_commitment_months=max_commitment_months,
        must_have=must_have,
        objective=objective,
    )


class _FakeCursor:
    def __init__(self, rows: list[tuple[Any, ...]], columns: list[str] | None = None):
        self._rows = rows
        self.description = [(col,) for col in columns] if columns else None
        self.executed: list[tuple[str, Any]] = []
        self.executed_many: list[tuple[str, list[Any]]] = []
        self.closed = False

    def execute(self, sql: str, params: Any = None) -> None:
        self.executed.append((sql, params))

    def executemany(self, sql: str, seq_of_params: Any) -> None:
        self.executed_many.append((sql, list(seq_of_params)))

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    def close(self) -> None:
        self.closed = True


class _FakeConnection:
    def __init__(self, cursors: list[_FakeCursor]):
        self._cursors = list(cursors)
        self.commits = 0

    def cursor(self) -> _FakeCursor:
        return self._cursors.pop(0)

    def commit(self) -> None:
        self.commits += 1


class SpatialContractsTests(unittest.TestCase):
    def test_destination_pin_and_filters_validation(self) -> None:
        pin = DestinationPin.from_dict(
            {'label': 'SCBD', 'lat': -6.22541, 'lon': 106.80962, 'modes': ['ride_hailing', 'motorcycle']}
        )
        self.assertEqual(pin.modes, (TravelMode.RIDE_HAILING, TravelMode.MOTORCYCLE))

        for bad in (
            {'label': 'Bad Lat', 'lat': 95.0, 'lon': 106.8},
            {'label': 'Bad Lon', 'lat': -6.2, 'lon': -185.0},
            {'label': 'Empty Modes', 'lat': -6.2, 'lon': 106.8, 'modes': []},
            {'label': 'Unknown Mode', 'lat': -6.2, 'lon': 106.8, 'modes': ['teleport']},
        ):
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                DestinationPin.from_dict(bad)

        filters = SpatialFilters.from_dict(
            {
                'max_search_radius_m': 5000,
                'include_unpinned_in_districts': ['Kebayoran Baru'],
                'gender_policy': ['putra', 'campur'],
                'max_rail_distance_m': 800,
                'max_gym_distance_m': 1000,
                'max_minimarket_distance_m': 500,
            }
        )
        self.assertEqual(filters.max_rail_distance_m, 800)
        with self.assertRaises(ContractError):
            SpatialFilters.from_dict({'max_search_radius_m': 0})

        surr = PropertySurroundings.from_dict(
            {
                'nearest_rail_stop_name': 'MRT Istora Mandiri',
                'nearest_rail_network': 'MRT',
                'nearest_rail_distance_m': 450,
                'food_places_within_300m': 18,
            }
        )
        self.assertEqual(PropertySurroundings.from_dict(surr.to_dict()), surr)


class H3CellsAndRoutingTests(unittest.TestCase):
    def test_same_block_snaps_to_one_cell_and_roundtrips(self) -> None:
        # Pick a cell centroid near Senopati, then place two kosts ~50m apart inside that same block.
        base_cell = latlng_to_res9_cell(-6.2310, 106.8110)
        center_lat, center_lon = cell_to_latlng(base_cell)
        kost_a = (center_lat + 0.00018, center_lon + 0.00010)
        kost_b = (center_lat - 0.00018, center_lon - 0.00010)

        separation_m = haversine_km(*kost_a, *kost_b) * 1000.0
        self.assertGreater(separation_m, 35.0)
        self.assertLess(separation_m, 65.0)

        cell_a = latlng_to_res9_cell(*kost_a)
        cell_b = latlng_to_res9_cell(*kost_b)
        self.assertEqual(cell_a, cell_b)
        self.assertEqual(latlng_to_res9_cell(*cell_to_latlng(cell_a)), cell_a)

        far_cell = latlng_to_res9_cell(-6.2900, 106.8030)
        self.assertNotEqual(cell_a, far_cell)

        with self.assertRaises(ValueError):
            latlng_to_res9_cell(91.0, 106.8)

    def test_osrm_rush_hour_multipliers_and_offline_fallback(self) -> None:
        orig_cell = latlng_to_res9_cell(-6.2350, 106.8120)
        dest_cell = latlng_to_res9_cell(SCBD_PIN.lat, SCBD_PIN.lon)

        # Free-flow 600s (10 min), 4200 m -> motorcycle 1.35x = 14 min; ride_hailing 1.75x = 18 min.
        seen_urls: list[str] = []

        def fake_osrm(url: str) -> dict[str, Any]:
            seen_urls.append(url)
            return {'code': 'Ok', 'durations': [[600.0]], 'distances': [[4200.0]]}

        client = OsrmTableClient('http://osrm.local:5000', send=fake_osrm)
        moto = client.table_to_destination([orig_cell], dest_cell, (SCBD_PIN.lat, SCBD_PIN.lon), TravelMode.MOTORCYCLE)[0]
        ride = client.table_to_destination([orig_cell], dest_cell, (SCBD_PIN.lat, SCBD_PIN.lon), TravelMode.RIDE_HAILING)[0]

        self.assertEqual(moto.road_distance_km, 4.2)
        self.assertEqual(moto.outbound_minutes, ceil(600.0 * 1.35 / 60.0))
        self.assertEqual(ride.outbound_minutes, ceil(600.0 * 1.75 / 60.0))
        self.assertEqual(ride.route_source, 'osrm-id-v1')
        self.assertIn('/table/v1/driving/', seen_urls[0])

        # Failing OSRM automatically degrades to geodesic-1.3x-fallback.
        failing_client = OsrmTableClient('http://osrm.local:5000', send=lambda _u: (_ for _ in ()).throw(TimeoutError()))
        fallback = failing_client.table_to_destination(
            [orig_cell], dest_cell, (SCBD_PIN.lat, SCBD_PIN.lon), TravelMode.RIDE_HAILING
        )[0]
        self.assertEqual(fallback.route_source, 'geodesic-1.3x-fallback')
        expected_km = round(haversine_km(*cell_to_latlng(orig_cell), SCBD_PIN.lat, SCBD_PIN.lon) * 1.3, 2)
        self.assertEqual(fallback.road_distance_km, expected_km)
        self.assertEqual(fallback.outbound_minutes, ceil(5 + expected_km * 3))

        # Attach route and verify RouteQuality switches cleanly between network_estimate & user_estimate.
        bundle = _make_bundle('k-attach', name='Kost Attach', area='Setiabudi', lat=-6.2350, lon=106.8120, rent_idr=2_500_000)
        with_osrm = attach_office_routes(bundle, SCBD_PIN, {TravelMode.RIDE_HAILING: ride}, NOW, straight_line_km=1.2)
        self.assertEqual(with_osrm.routes[0].destination_id, 'user-office')
        self.assertEqual(with_osrm.routes[0].quality, RouteQuality.NETWORK_ESTIMATE)
        self.assertEqual(with_osrm.routes[0].outbound_cost_idr, estimate_leg_fare_idr(4.2, TravelMode.RIDE_HAILING))

        with_fb = attach_office_routes(with_osrm, SCBD_PIN, {TravelMode.RIDE_HAILING: fallback}, NOW)
        self.assertEqual(len(with_fb.routes), 1)
        self.assertEqual(with_fb.routes[0].quality, RouteQuality.USER_ESTIMATE)

    def test_postgres_hex_route_cache_sql(self) -> None:
        select_cur = _FakeCursor(
            rows=[('hex9:1:2', 'hex9:3:4', 'ride_hailing', 4.5, 16, 16, 'osrm-id-v1')],
            columns=['origin_h3', 'dest_h3', 'mode', 'road_distance_km', 'outbound_minutes', 'return_minutes', 'route_source'],
        )
        upsert_cur = _FakeCursor(rows=[])
        conn = _FakeConnection([select_cur, upsert_cur])
        cache = PostgresHexRouteCache(conn)

        found = cache.get_many([('hex9:1:2', 'hex9:3:4', TravelMode.RIDE_HAILING)])
        self.assertEqual(len(found), 1)
        self.assertIn('FROM cache.hex_routes', select_cur.executed[0][0])
        self.assertEqual(found[('hex9:1:2', 'hex9:3:4', TravelMode.RIDE_HAILING)].outbound_minutes, 16)

        cache.put_many([HexRoute('hex9:5:6', 'hex9:3:4', TravelMode.MOTORCYCLE, 3.2, 11, 11, 'osrm-id-v1')])
        self.assertIn('ON CONFLICT (origin_h3, dest_h3, mode) DO UPDATE', upsert_cur.executed_many[0][0])
        self.assertEqual(conn.commits, 1)


class ContractStayAndAmenitySearchTests(unittest.TestCase):
    def test_three_month_contract_flips_with_office_days_and_flags_12_month_lease(self) -> None:
        # Near SCBD (~0.9 km): higher rent, tiny commute.
        near_bundle = _make_bundle(
            'near-scbd',
            name='Kost Senopati Dekat SCBD',
            area='Kebayoran Baru',
            lat=-6.2325,
            lon=106.8105,
            rent_idr=2_900_000,
            minimum_months=1,
        )
        # Farther away (~8.3 km, TB Simatupang): cheaper rent, expensive daily ride-hailing.
        far_bundle = _make_bundle(
            'far-simatupang',
            name='Kost Hemat Simatupang',
            area='Cilandak',
            lat=-6.2995,
            lon=106.8030,
            rent_idr=2_300_000,
            minimum_months=1,
        )
        # Near SCBD with 12-month minimum lease on a 3-month contract.
        long_lease_bundle = _make_bundle(
            'long-lease-scbd',
            name='Kost Kontrak Tahunan SCBD',
            area='Kebayoran Baru',
            lat=-6.2315,
            lon=106.8090,
            rent_idr=2_600_000,
            minimum_months=12,
        )

        catalog = InMemorySpatialCatalog.from_bundles([near_bundle, far_bundle, long_lease_bundle])
        service = SpatialSearchService(catalog, now_fn=lambda: NOW)
        filters = SpatialFilters(max_search_radius_m=12_000)

        # At 20 office days/month, closer kost beats cheaper far kost!
        res_20 = service.search(
            SCBD_PIN,
            filters,
            _make_scenario(stay_months=3, office_days_per_month=20, objective=Objective.HORIZON_AVERAGE),
        )
        self.assertEqual([a.offer_id for a in res_20.comparison.eligible], ['near-scbd', 'far-simatupang'])
        near_20, far_20 = res_20.comparison.eligible
        self.assertLess(near_20.horizon_average_idr or 0, far_20.horizon_average_idr or 0)

        # 12-month minimum lease on a 3-month stay is placed in review with beyond_stay_idr = 9 * rent.
        review_by_id = {a.offer_id: a for a in res_20.comparison.review}
        self.assertIn('long-lease-scbd', review_by_id)
        long_review = review_by_id['long-lease-scbd']
        self.assertEqual(long_review.status, AssessmentStatus.REVIEW)
        self.assertEqual(long_review.beyond_stay_idr, 9 * 2_600_000)
        self.assertIn(ReasonCode.COMMITMENT_BEYOND_STAY, {r.code for r in long_review.reasons})

        # At 4 office days/month, cheaper far kost flips ahead of the closer kost!
        res_4 = service.search(
            SCBD_PIN,
            filters,
            _make_scenario(stay_months=3, office_days_per_month=4, objective=Objective.HORIZON_AVERAGE),
        )
        self.assertEqual([a.offer_id for a in res_4.comparison.eligible], ['far-simatupang', 'near-scbd'])

        # With explicit max_commitment_months=3, the 12-month lease is hard-excluded.
        res_strict = service.search(
            SCBD_PIN,
            filters,
            _make_scenario(stay_months=3, office_days_per_month=20, max_commitment_months=3),
        )
        excluded_by_id = {a.offer_id: a for a in res_strict.comparison.excluded}
        self.assertIn('long-lease-scbd', excluded_by_id)
        self.assertIn(ReasonCode.COMMITMENT_TOO_LONG, {r.code for r in excluded_by_id['long-lease-scbd'].reasons})

    def test_amenity_filters_and_district_mismatch_exclusion_and_opt_in(self) -> None:
        good = _make_bundle('good-mrt', name='Kost MRT Gym', area='Kebayoran Baru', lat=-6.2300, lon=106.8090, rent_idr=2_800_000)
        far_mrt = _make_bundle('far-mrt', name='Kost Jauh MRT', area='Kebayoran Baru', lat=-6.2310, lon=106.8100, rent_idr=2_500_000)
        mismatch = _make_bundle('bad-pin', name='Kost Pin Meleset', area='Kebayoran Baru', lat=-6.2290, lon=106.8095, rent_idr=2_400_000)

        surroundings = {
            'good-mrt': PropertySurroundings(
                nearest_rail_stop_name='MRT Istora',
                nearest_rail_network='MRT',
                nearest_rail_distance_m=550,
                nearest_gym_name='FFX SCBD',
                nearest_gym_m=700,
                nearest_minimarket_m=220,
            ),
            'far-mrt': PropertySurroundings(
                nearest_rail_stop_name='MRT Senayan',
                nearest_rail_network='MRT',
                nearest_rail_distance_m=1_450,
                nearest_gym_name='FFX SCBD',
                nearest_gym_m=600,
                nearest_minimarket_m=180,
            ),
            'bad-pin': PropertySurroundings(
                nearest_rail_stop_name='MRT Istora',
                nearest_rail_network='MRT',
                nearest_rail_distance_m=400,
                nearest_gym_name='FFX SCBD',
                nearest_gym_m=500,
                nearest_minimarket_m=150,
            ),
        }
        catalog = InMemorySpatialCatalog.from_bundles(
            [good, far_mrt, mismatch],
            surroundings_by_offer=surroundings,
            confidence_by_offer={'bad-pin': LocationConfidence.DISTRICT_MISMATCH},
        )
        service = SpatialSearchService(catalog, now_fn=lambda: NOW)

        # Tight radius + rail/gym/minimarket filters exclude both far-mrt and district_mismatch!
        tight_filters = SpatialFilters(
            max_search_radius_m=5_000,
            max_rail_distance_m=800,
            max_gym_distance_m=1_000,
            max_minimarket_distance_m=500,
        )
        res_tight = service.search(SCBD_PIN, tight_filters, _make_scenario())
        self.assertEqual(set(res_tight.pins.keys()), {'good-mrt'})

        # Enabling include_unpinned_in_districts brings district_mismatch back transparently without fabricating a route.
        opt_in_filters = SpatialFilters(
            max_search_radius_m=5_000,
            include_unpinned_in_districts=('Kebayoran Baru',),
            max_rail_distance_m=800,
            max_gym_distance_m=1_000,
            max_minimarket_distance_m=500,
        )
        res_opt_in = service.search(SCBD_PIN, opt_in_filters, _make_scenario())
        self.assertEqual(set(res_opt_in.pins.keys()), {'good-mrt', 'bad-pin'})
        self.assertEqual(res_opt_in.pins['bad-pin']['location_confidence'], 'district_mismatch')
        self.assertIsNone(res_opt_in.pins['bad-pin']['lat'])
        self.assertIn('bad-pin', {a.offer_id for a in res_opt_in.comparison.review})
        bad_feature = next(f for f in res_opt_in.geojson['features'] if f['id'] == 'bad-pin')
        self.assertIsNone(bad_feature['geometry'])

    def test_in_memory_catalog_computes_surroundings_from_pois(self) -> None:
        b = _make_bundle('poi-test', name='Kost POI', area='Setiabudi', lat=-6.2280, lon=106.8100, rent_idr=2_700_000)
        pois = [
            PoiPoint(category='rail', name='MRT Istora Mandiri', network='MRT', lat=-6.2248, lon=106.8090),
            PoiPoint(category='gym', name='Celebrity Fitness', lat=-6.2260, lon=106.8095),
            PoiPoint(category='minimarket', name='Alfamart Senopati', lat=-6.2285, lon=106.8102),
            PoiPoint(category='food', name='Warteg Bahari', lat=-6.2282, lon=106.8101),
        ]
        catalog = InMemorySpatialCatalog.from_bundles([b], pois=pois)
        entry = catalog.entries[0]
        self.assertEqual(entry.surroundings.nearest_rail_stop_name, 'MRT Istora Mandiri')
        self.assertIsNotNone(entry.surroundings.nearest_rail_distance_m)
        self.assertLess(entry.surroundings.nearest_rail_distance_m or 9999, 500)
        self.assertEqual(entry.surroundings.food_places_within_300m, 1)


class H3CacheDeduplicationTests(unittest.TestCase):
    def test_same_block_kosts_trigger_one_osrm_lookup_and_second_search_hits_100_percent_cache(self) -> None:
        base_cell = latlng_to_res9_cell(-6.2320, 106.8110)
        c_lat, c_lon = cell_to_latlng(base_cell)
        kost_1 = _make_bundle(
            'block-1', name='Kost Blok A1', area='Kebayoran Baru', lat=c_lat + 0.00015, lon=c_lon + 0.00010, rent_idr=2_800_000
        )
        kost_2 = _make_bundle(
            'block-2', name='Kost Blok A2', area='Kebayoran Baru', lat=c_lat - 0.00015, lon=c_lon - 0.00010, rent_idr=2_900_000
        )
        self.assertEqual(
            latlng_to_res9_cell(kost_1.location.lat, kost_1.location.lon),  # type: ignore[union-attr]
            latlng_to_res9_cell(kost_2.location.lat, kost_2.location.lon),  # type: ignore[union-attr]
        )

        osrm_requests: list[str] = []

        def fake_send(url: str) -> dict[str, Any]:
            osrm_requests.append(url)
            return {'code': 'Ok', 'durations': [[480.0]], 'distances': [[1850.0]]}

        cache = InMemoryHexRouteCache()
        service = SpatialSearchService(
            InMemorySpatialCatalog.from_bundles([kost_1, kost_2]),
            route_cache=cache,
            osrm_client=OsrmTableClient('http://osrm.local:5000', send=fake_send),
            now_fn=lambda: NOW,
        )

        first = service.search(SCBD_PIN, SpatialFilters(), _make_scenario())
        self.assertEqual(len(osrm_requests), 1)
        self.assertIn('sources=0&destinations=1', osrm_requests[0])  # Only 1 unique origin H3 cell!
        self.assertEqual(first.telemetry.routed_offer_count, 2)
        self.assertEqual(first.telemetry.unique_origin_cells, 1)
        self.assertEqual(first.telemetry.osrm_calls, 1)
        self.assertEqual(first.telemetry.cache_hits, 0)
        self.assertEqual(first.telemetry.cache_misses, 1)
        self.assertEqual(len(cache), 1)

        # Second search to the same office tower makes ZERO routing calls (100% hex cache hit!).
        second = service.search(SCBD_PIN, SpatialFilters(), _make_scenario(office_days_per_month=12))
        self.assertEqual(len(osrm_requests), 1)
        self.assertEqual(second.telemetry.osrm_calls, 0)
        self.assertEqual(second.telemetry.cache_hits, 1)
        self.assertEqual(second.telemetry.cache_misses, 0)
        self.assertEqual(second.telemetry.cache_hit_rate, 1.0)


class PostGISCatalogTests(unittest.TestCase):
    def test_postgis_query_generation_and_row_hydration(self) -> None:
        bundle = _make_bundle(
            'pg-1', name='Kost PostGIS Setiabudi', area='Setiabudi', lat=-6.2200, lon=106.8200, rent_idr=2_750_000
        )
        origin_h3 = latlng_to_res9_cell(-6.2200, 106.8200)
        columns = [
            'offer_id', 'lat', 'lon', 'h3_res9_index', 'location_confidence', 'kecamatan_name',
            'gender_policy', 'straight_line_km', 'nearest_rail_stop_name', 'nearest_rail_network',
            'nearest_rail_distance_m', 'nearest_brt_stop_name', 'nearest_brt_distance_m',
            'nearest_gym_name', 'nearest_gym_m', 'nearest_minimarket_m', 'nearest_supermarket_m',
            'nearest_mall_name', 'nearest_mall_m', 'nearest_laundry_m', 'nearest_healthcare_m',
            'food_places_within_300m', 'offer_bundle_base', 'outbound_minutes', 'return_minutes',
            'road_distance_km', 'route_source',
        ]
        row = (
            'pg-1', -6.2200, 106.8200, origin_h3, 'verified_point', 'Setiabudi',
            'campur', 1.32, 'LRT Kuningan', 'LRT',
            620, 'Halte Karet', 380,
            'Fitness First', 750, 180, 900,
            'Setiabudi One', 850, 200, 1100,
            14, bundle.to_json(), 15, 17,
            2.45, 'osrm-id-v1',
        )
        cur = _FakeCursor([row], columns)
        conn = _FakeConnection([cur])
        catalog = PostGISSpatialCatalog(conn)

        osrm_called = False

        def fail_if_called(_url: str) -> dict[str, Any]:
            nonlocal osrm_called
            osrm_called = True
            raise AssertionError('OSRM should not be called when PostGIS LEFT JOIN already returned a hit')

        service = SpatialSearchService(
            catalog,
            osrm_client=OsrmTableClient('http://osrm.local:5000', send=fail_if_called),
            now_fn=lambda: NOW,
        )
        filters = SpatialFilters(
            max_search_radius_m=8_000,
            include_unpinned_in_districts=('Setiabudi',),
            gender_policy=('campur',),
            max_rail_distance_m=800,
            max_gym_distance_m=1_000,
        )
        result = service.search(SCBD_PIN, filters, _make_scenario())

        sql, params = cur.executed[0]
        self.assertEqual(sql, POSTGIS_CANDIDATE_QUERY)
        self.assertIn('ST_DWithin(o.serving_geom, office.geom, %(max_search_radius_m)s)', sql)
        self.assertIn('ORDER BY o.serving_geom <-> office.geom NULLS LAST', sql)
        self.assertIn('LEFT JOIN cache.hex_routes AS hr', sql)
        self.assertEqual(params['office_lat'], SCBD_PIN.lat)
        self.assertEqual(params['office_lon'], SCBD_PIN.lon)
        self.assertEqual(params['max_rail_m'], 800)
        self.assertEqual(params['gender_filter'], ['campur'])

        self.assertFalse(osrm_called)
        self.assertEqual(result.telemetry.osrm_calls, 0)
        self.assertEqual(result.telemetry.cache_hits, 1)
        self.assertEqual(result.pins['pg-1']['surroundings']['nearest_rail_stop_name'], 'LRT Kuningan')
        self.assertEqual(result.comparison.eligible[0].commute.roundtrip_minutes, 32)

        # Verify no-destination query branch.
        no_dest_sql, no_dest_params = catalog.build_query(None, filters)
        self.assertEqual(no_dest_sql, POSTGIS_NO_DESTINATION_QUERY)
        self.assertEqual(no_dest_params['district_filter'], ['Setiabudi'])


class SpatialSearchEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        near = _make_bundle(
            'api-near', name='Kost Senopati API', area='Kebayoran Baru', lat=-6.2310, lon=106.8100, rent_idr=2_850_000
        )
        far = _make_bundle(
            'api-far', name='Kost Tebet API', area='Tebet', lat=-6.2260, lon=106.8550, rent_idr=2_650_000
        )
        surroundings = {
            'api-near': PropertySurroundings(
                nearest_rail_stop_name='MRT Istora Mandiri',
                nearest_rail_network='MRT',
                nearest_rail_distance_m=520,
                nearest_gym_name='FFX SCBD',
                nearest_gym_m=750,
                nearest_minimarket_m=190,
            ),
            'api-far': PropertySurroundings(
                nearest_rail_stop_name='Stasiun Tebet',
                nearest_rail_network='KRL',
                nearest_rail_distance_m=640,
                nearest_gym_name='Gold Gym Tebet',
                nearest_gym_m=900,
                nearest_minimarket_m=210,
            ),
        }
        catalog = InMemorySpatialCatalog.from_bundles([near, far], surroundings_by_offer=surroundings)
        service = SpatialSearchService(catalog, now_fn=lambda: NOW)
        app = FastAPI()
        app.include_router(
            create_spatial_router(service, default_as_of=lambda: NOW, default_data_kind=DataKind.SYNTHETIC)
        )
        self.client = TestClient(app)

    def test_post_search_returns_ranked_geojson_pins_and_surroundings(self) -> None:
        response = self.client.post(
            '/api/search',
            json={
                'destination': {
                    'label': 'Pacific Century Place SCBD',
                    'lat': -6.22541,
                    'lon': 106.80962,
                    'modes': ['ride_hailing', 'motorcycle'],
                },
                'spatial_filters': {
                    'max_search_radius_m': 10_000,
                    'gender_policy': ['campur'],
                    'max_rail_distance_m': 1_000,
                    'max_gym_distance_m': 1_200,
                    'max_minimarket_distance_m': 500,
                },
                'scenario': {
                    'scenario_id': 'contract-3mo-scbd',
                    'stay_months': 3,
                    'office_days_per_month': 20,
                    'recurring_budget_idr': 4_000_000,
                    'move_in_limit_idr': 5_000_000,
                    'max_roundtrip_minutes': 60,
                    'must_have': ['air_conditioning', 'private_bathroom', 'internet'],
                    'objective': 'horizon_average',
                },
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['geojson']['type'], 'FeatureCollection')
        self.assertEqual(len(data['geojson']['features']), 2)
        self.assertEqual(data['comparison']['eligible'][0]['offer_id'], 'api-near')
        self.assertEqual(data['pins']['api-near']['surroundings']['nearest_rail_stop_name'], 'MRT Istora Mandiri')
        self.assertEqual(data['geojson']['features'][0]['geometry']['type'], 'Point')
        self.assertEqual(data['telemetry']['routed_offer_count'], 2)

    def test_post_search_with_null_destination_runs_zero_travel_district_search(self) -> None:
        response = self.client.post(
            '/api/search',
            json={
                'destination': None,
                'spatial_filters': {
                    'include_unpinned_in_districts': ['Tebet'],
                    'max_rail_distance_m': 800,
                },
                'scenario': {
                    'scenario_id': 'browse-tebet',
                    'stay_months': 3,
                    'office_days_per_month': 20,
                    'recurring_budget_idr': 3_000_000,
                    'objective': 'recurring',
                },
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertIsNone(data['destination'])
        self.assertIsNone(data['telemetry']['dest_h3'])
        self.assertEqual(data['telemetry']['osrm_calls'], 0)
        self.assertEqual([a['offer_id'] for a in data['comparison']['eligible']], ['api-far'])
        self.assertEqual(data['comparison']['eligible'][0]['commute']['monthly_cost_idr'], 0)
        self.assertEqual(data['comparison']['eligible'][0]['recurring_idr'], 2_650_000)

    def test_post_search_returns_422_for_invalid_coordinates_and_scenarios(self) -> None:
        invalid_payloads = [
            # Out-of-bounds latitude
            {
                'destination': {'label': 'Mars', 'lat': 99.0, 'lon': 106.8},
                'scenario': {'scenario_id': 's1', 'stay_months': 3, 'office_days_per_month': 20},
            },
            # Invalid scenario stay_months = 0
            {
                'destination': None,
                'scenario': {'scenario_id': 's2', 'stay_months': 0, 'office_days_per_month': 10},
            },
            # Unknown top-level field
            {
                'destination': None,
                'bogus': True,
                'scenario': {'scenario_id': 's3', 'stay_months': 3, 'office_days_per_month': 10},
            },
            # Missing scenario
            {'destination': None},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                resp = self.client.post('/api/search', json=payload)
                self.assertEqual(resp.status_code, 422, resp.text)
                self.assertEqual(resp.json()['error']['code'], 'invalid_request')

        # Malformed JSON also returns 422
        bad_json = self.client.post('/api/search', content=b'{not valid json', headers={'Content-Type': 'application/json'})
        self.assertEqual(bad_json.status_code, 422)


if __name__ == '__main__':
    unittest.main()
