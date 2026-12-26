"""Pin `geo.haversine_km` as it behaved before Release A."""

import math
import unittest

from kost_compass.geo import haversine_km


class HaversineTests(unittest.TestCase):
    def test_uses_the_mean_earth_radius_and_is_symmetric(self):
        self.assertAlmostEqual(haversine_km(0, 0, 0, 180), math.pi * 6371.0088, places=6)
        self.assertEqual(haversine_km(-6.2, 106.8, -6.3, 106.9),
                         haversine_km(-6.3, 106.9, -6.2, 106.8))

    def test_takes_the_short_way_across_the_antimeridian(self):
        self.assertAlmostEqual(haversine_km(0, 179.5, 0, -179.5), haversine_km(0, 0, 0, 1), places=6)

    def test_accepts_the_geographic_bounds(self):
        self.assertAlmostEqual(haversine_km(-90, -180, 90, 180), math.pi * 6371.0088, places=6)

    def test_rejects_bad_values_in_every_position(self):
        for position, limit in enumerate((90, 180, 90, 180)):
            for bad in (limit + 0.000001, -limit - 0.000001, None, '0', False,
                        math.inf, -math.inf, math.nan):
                arguments = [0, 0, 0, 0]
                arguments[position] = bad
                with self.subTest(position=position, bad=bad), self.assertRaises(ValueError):
                    haversine_km(*arguments)

    def test_rejects_swapped_jakarta_coordinates(self):
        with self.assertRaises(ValueError):
            haversine_km(106.798634, -6.2374409, -6.2374409, 106.798634)


if __name__ == '__main__':
    unittest.main()
