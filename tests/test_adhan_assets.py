"""Offline fixture for full calls stored outside mobile packages."""
import json
import unittest
from unittest.mock import patch

from hosting import verify_root

DIGEST = 'b' * 64


class AudioManifest(unittest.TestCase):
    @staticmethod
    def manifest(audio=50, ordinary=69):
        files = {path: DIGEST for path in verify_root.REQUIRED}
        files.update({f'prayer-assets/photo-{i}.json': DIGEST
                      for i in range(ordinary-len(files))})
        files.update({f'audio/call{i}.mp3': DIGEST for i in range(audio)})
        return files

    def check(self, files):
        def read(path, digest):
            self.assertEqual(digest, DIGEST)
            if path == 'unified-release.json':
                return json.dumps(files).encode()
            return b''
        with patch.object(verify_root, 'read', side_effect=read) as fetch:
            verify_root.verify(DIGEST)
            self.assertEqual(fetch.call_count, len(files)+1)
            for name in files:
                fetch.assert_any_call(name.removesuffix('index.html'), DIGEST)

    def test_each_track_still_checked(self):
        for count in (0, 5, 9, 50):
            self.check(self.manifest(audio=count))

    def test_no_unbounded_assets(self):
        for files in (self.manifest(audio=51), self.manifest(ordinary=81),
                      {**self.manifest(), 'audio/../other.mp3': DIGEST},
                      {**self.manifest(), 'audio/bad.mp3': 'bad'},
                      {**self.manifest(ordinary=80), 'other/test.mp3': DIGEST}):
            with self.assertRaises(ValueError):
                self.check(files)
