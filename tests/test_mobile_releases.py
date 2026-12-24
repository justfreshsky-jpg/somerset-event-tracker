"""Only reviewed public versions belong in the optional mobile update file."""
import json
import unittest
from pathlib import Path


class MobileReleases(unittest.TestCase):
    def test_versions_only(self):
        path = Path(__file__).resolve().parents[1] / 'site' / 'mobile-releases.json'
        data = json.loads(path.read_text())
        self.assertEqual(set(data), {'ios', 'android'})
        for value in data.values():
            self.assertRegex(value, r'^[1-9][0-9]{0,3}(?:\.(?:0|[1-9][0-9]{0,3})){2}\Z')

    def test_published_versions_do_not_regress(self):
        path = Path(__file__).resolve().parents[1] / 'site' / 'mobile-releases.json'
        data = json.loads(path.read_text())
        for system, minimum in [('ios', (1, 1, 2)), ('android', (1, 1, 3))]:
            self.assertGreaterEqual(tuple(map(int, data[system].split('.'))), minimum)
