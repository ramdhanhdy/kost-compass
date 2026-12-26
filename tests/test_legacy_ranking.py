"""Pin `ranking.assess_listing` as it behaved before Release A. All records are invented."""

import copy
import unittest

from kost_compass.ranking import assess_listing

TARGET = (0.0, 0.0)


def assess(listing: dict, radius: float | None = None) -> dict:
    return assess_listing(listing, TARGET, 2400000, radius)


class UnknownPriceTests(unittest.TestCase):
    def test_anything_but_a_positive_integer_monthly_rent_stays_unknown(self):
        for price in [None, 0, -1, True, False, 2000000.0, '2000000', 'Rp2jt']:
            with self.subTest(price=price):
                result = assess({'price_idr': price, 'price_period': 'month'})
                self.assertEqual(result['budget_status'], 'unknown')
                self.assertIs(result['price_idr'], price)

    def test_non_monthly_or_unstated_period_is_never_converted(self):
        for listing in [{'price_idr': 12000000, 'price_period': 'year'},
                        {'price_idr': 100000, 'price_period': 'day'},
                        {'price_idr': 2000000, 'price_period': 'unknown'},
                        {'price_idr': 2000000, 'price_period': None},
                        {'price_idr': 2000000},
                        {'promo_price_idr': 2000000, 'price_period': 'month'}]:
            with self.subTest(listing=listing):
                self.assertEqual(assess(listing)['budget_status'], 'unknown')

    def test_missing_price_is_not_filled_in(self):
        self.assertNotIn('price_idr', assess({}))


class CoordinateTests(unittest.TestCase):
    def test_partial_coordinates_give_no_distance_or_proximity(self):
        for coordinates in [{}, {'latitude': 0.0}, {'longitude': 0.01},
                            {'latitude': 0.0, 'longitude': None},
                            {'latitude': None, 'longitude': 0.01}]:
            with self.subTest(coordinates=coordinates):
                result = assess({**coordinates, 'coordinate_precision': 'property'}, 3.0)
                self.assertIsNone(result['distance_km'])
                self.assertEqual(result['proximity_status'], 'unknown')
                self.assertEqual(result['distance_kind'], 'straight_line')

    def test_zero_coordinates_are_a_real_point(self):
        result = assess({'latitude': 0, 'longitude': 0, 'coordinate_precision': 'address'}, 0)
        self.assertEqual(result['distance_km'], 0)
        self.assertEqual(result['proximity_status'], 'within_radius')

    def test_swapped_coordinates_are_rejected(self):
        with self.assertRaises(ValueError):
            assess_listing({'latitude': 106.798634, 'longitude': -6.2374409},
                           (-6.2374409, 106.798634), 2400000)


class StraightLineLabelTests(unittest.TestCase):
    def test_input_cannot_relabel_the_distance_or_preset_the_flags(self):
        result = assess({'distance_kind': 'walking', 'distance_km': 0.1,
                         'proximity_status': 'within_radius', 'budget_status': 'within_budget'}, 3.0)
        self.assertEqual(
            {key: result[key] for key in ('distance_kind', 'distance_km',
                                          'proximity_status', 'budget_status')},
            {'distance_kind': 'straight_line', 'distance_km': None,
             'proximity_status': 'unknown', 'budget_status': 'unknown'})

    def test_imprecise_point_reports_distance_without_a_radius_verdict(self):
        for precision in [None, 'area', 'unknown', 'district', 'Property']:
            for radius in [None, 3.0]:
                with self.subTest(precision=precision, radius=radius):
                    result = assess({'latitude': 0, 'longitude': 0.01,
                                     'coordinate_precision': precision}, radius)
                    self.assertIsNotNone(result['distance_km'])
                    self.assertEqual(result['distance_kind'], 'straight_line')
                    self.assertEqual(result['proximity_status'], 'unknown')

    def test_radius_is_inclusive(self):
        row = {'latitude': 0, 'longitude': 0.01, 'coordinate_precision': 'property'}
        distance = assess(row)['distance_km']
        self.assertEqual(assess(row, distance)['proximity_status'], 'within_radius')
        self.assertEqual(assess(row, distance - 1e-9)['proximity_status'], 'outside_radius')


class PassThroughTests(unittest.TestCase):
    def test_source_fields_are_preserved_and_the_input_is_not_mutated(self):
        listing = {'name': 'invented', 'room_text': 'Kamar contoh', 'extra': {'nested': [None]},
                   'price_idr': 2000000, 'price_period': 'month'}
        original = copy.deepcopy(listing)
        result = assess(listing)
        self.assertEqual(listing, original)
        self.assertEqual({key: result[key] for key in original}, original)


if __name__ == '__main__':
    unittest.main()
