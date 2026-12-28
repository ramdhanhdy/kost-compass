"""A release stops before the deploy when the list shrank, and checks the site after it."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kost_compass import release as module


class ReleaseTests(unittest.TestCase):
    def release(self, new: int, before: int, after: int | None = None):
        ran, answers = [], [before, new if after is None else after]

        def write(_conn, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({'buildings': [0] * new}), encoding='utf-8')
            return {'buildings': new}

        with tempfile.TemporaryDirectory() as folder, patch.object(module, 'publish', write), patch.dict(os.environ, {'VERCEL_TOKEN': 'x'}):
            try:
                result = module.release(None, app=Path(folder), execute=lambda command, _: ran.append(command[0]),
                                        live=lambda: {'buildings': [0] * answers.pop(0)})
            except ValueError as error:
                result = str(error)
        return result, ran

    def test_a_normal_week_is_deployed(self):
        self.assertEqual(self.release(95, 100), ({'buildings': 95, 'before': 100}, ['pnpm', 'pnpm', 'pnpm', 'vercel']))

    def test_a_much_shorter_list_is_not_deployed(self):
        result, ran = self.release(60, 100)
        self.assertIn('not deployed', result)
        self.assertEqual(ran, [])

    def test_a_site_that_kept_the_old_list_is_an_error(self):
        self.assertIn('does not show', self.release(95, 100, after=100)[0])

    def test_without_a_token_nothing_is_written(self):
        with patch.dict(os.environ, clear=True), self.assertRaises(OSError):
            module.release(None)


if __name__ == '__main__':
    unittest.main()
