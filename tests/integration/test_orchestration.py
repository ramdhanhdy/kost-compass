"""The Dagster graph loads and runs its steps in order."""

import unittest


class OrchestrationTests(unittest.TestCase):
    def test_every_step_waits_for_the_one_before(self):
        try:
            import dagster as dg
        except ImportError:
            self.skipTest('pipeline extra not installed')
        from kost_compass.refresh import FETCHED_SOURCES
        from orchestration.definitions import defs

        graph = defs.resolve_asset_graph()
        parents = {key.to_user_string(): {p.to_user_string() for p in graph.get(key).parent_keys}
                   for key in graph.get_all_asset_keys()}
        self.assertEqual(parents['staging'], {f'raw_{s}_captures' for s in FETCHED_SOURCES})
        self.assertEqual((parents['evidence'], parents['marts']), ({'staging'}, {'evidence'}))
        self.assertEqual((parents['places'], parents['site']), ({'marts'}, {'places'}))
        self.assertEqual([s.cron_schedule for s in defs.schedules], ['0 2 * * 1'])
        self.assertIsNotNone(dg)


if __name__ == '__main__':
    unittest.main()
