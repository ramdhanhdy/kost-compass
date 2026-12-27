"""When a collection ends by itself."""

import unittest
from unittest.mock import MagicMock, patch

from kost_compass.refresh import OUTDATED_ROW, collect


def run(source, days, **options):
    rows = [{'extracted_json': {'building': {'changed_on': day}}} for day in days]
    with patch('kost_compass.refresh.iter_captures', return_value=iter(rows)), patch('kost_compass.refresh.load_captures', return_value=1), \
            patch('kost_compass.refresh._recent', return_value=set()):
        return collect(MagicMock(), source, **{'max_listings': 1000} | options)


class CollectTests(unittest.TestCase):
    def test_a_row_of_outdated_ads_ends_a_site_that_lists_new_ones_first(self):
        old = ['2015-01-01'] * (OUTDATED_ROW - 1)
        result = run('sewakost', [*old, None, *old, '2015-01-01', '2015-01-01'])
        self.assertEqual((result['pages'], result['ended']), (2 * OUTDATED_ROW, 'only outdated ads follow'))
        self.assertNotIn('ended', run('pinhome', ['2015-01-01'] * 100))

    def test_reaching_the_limit_is_said(self):
        self.assertIn('limit of 3', run('sewakost', [None] * 9, max_listings=3)['ended'])


if __name__ == '__main__':
    unittest.main()
