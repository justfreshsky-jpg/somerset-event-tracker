"""Synthetic store responses. Tests never contact a store or publish."""
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import mobile_releases as m


def apple(**overrides):
    listing = dict(kind='software', trackId=6846975780, bundleId='com.ummahnear.mobile',
                   sellerName='FRESH SKY LLC', price=0, currency='USD', version='1.1.10',
                   currentVersionReleaseDate='2025-01-01T00:00:00Z',
                   trackViewUrl='https://apps.apple.com/us/app/name/id6846975780?uo=4')
    return json.dumps(dict(resultCount=1, results=[{**listing, **overrides}])).encode()


def play(version='1.2.0', package='com.ummahnear.mobile', **overrides):
    meta = {'@type': 'SoftwareApplication', 'name': 'UmmahNear - Find Muslim Events',
            'operatingSystem': 'ANDROID', 'author': {'name': 'Fresh Sky LLC'},
            'url': 'https://play.google.com/store/apps/details/name?id=com.ummahnear.mobile&hl=en_US',
            'offers': [{'price': '0', 'priceCurrency': 'USD', 'availability': 'https://schema.org/InStock'}],
            'description': 'New version 9.9.9 in review', **overrides}
    app = [None] * 113
    app[0], app[37], app[77] = [meta['name']], ['Fresh Sky LLC'], [package]
    app[112] = {'141': [[[version]], []]}
    data = [None, [None, None, app]]
    return (f'<script type="application/ld+json">{json.dumps(meta)}</script>'
            f"<script>AF_initDataCallback({{key: 'ds:5', hash: '10', data:{json.dumps(data)}, "
            "sideChannel: {}});</script>").encode()


class StoreNotices(unittest.TestCase):
    base = {'ios': '1.1.5', 'android': '1.1.7'}
    prior = {'ios': '1.1.9', 'android': '1.1.8'}

    def collect(self, ios=None, android=None, served=None, cache=None, pins=None):
        replies = {m.APPLE: ios, m.PLAY: android, m.LIVE: served}

        def read(url):
            if replies[url] is None:
                raise TimeoutError
            return replies[url]

        return m.refresh(self.base.copy(), cache, pins or {}, read)

    def test_numeric_independent_releases_and_both_outages(self):
        live = json.dumps(self.prior).encode()
        self.assertEqual(self.collect(apple(), play(), live), {'ios': '1.1.10', 'android': '1.2.0'})
        self.assertEqual(self.collect(apple(), None, live), dict(self.prior, ios='1.1.10'))
        self.assertEqual(self.collect(None, play(), live), dict(self.prior, android='1.2.0'))
        self.assertEqual(self.collect(served=live), self.prior)
        self.assertEqual(self.collect(apple(version='1.1.8'), play('1.1.7'), b'bad', self.prior), self.prior)
        self.assertEqual(self.collect(), self.base)

    def test_us_apple_lookup_lag_and_hold(self):
        other = 'https://itunes.apple.com/lookup?bundleId=com.ummahnear.mobile&country=us'
        for primary, fallback, expected in [
            (apple(version='1.1.5'), apple(version='1.1.6'), '1.1.6'),
            (None, apple(version='1.1.6'), '1.1.6'),
            (apple(version='1.1.5'), apple(trackId=99), '1.1.5'),
            (apple(version='1.1.5'), apple(bundleId='another'), '1.1.5'),
            (apple(version='1.1.5'), apple(version='1.1.5-beta'), '1.1.5'),
            (apple(version='1.1.5'), apple(currentVersionReleaseDate='2999-01-01T00:00:00Z'), '1.1.5'),
            (apple(version='1.1.6'), None, '1.1.6'),
        ]:
            calls = []
            def fetch(url):
                calls.append(url)
                reply = {m.LIVE: json.dumps(self.base).encode(), m.APPLE: primary,
                         other: fallback, m.PLAY: play()}[url]
                if reply is None:
                    raise TimeoutError
                return reply
            actual = m.refresh(self.base, {}, {}, fetch)
            self.assertEqual(actual, {'ios': expected, 'android': '1.2.0'})
            self.assertLessEqual(len(calls), 4)
            calls.clear()
            self.assertEqual(m.refresh(self.base, {}, {'ios': 'hold'}, fetch)['ios'], '1.1.5')
            self.assertEqual(calls, [m.LIVE, m.PLAY])

    def test_apple_rejects_unconfirmed_versions(self):
        for bad in [apple(bundleId='other'), apple(sellerName='other'), apple(trackId=1),
                    apple(currentVersionReleaseDate='2999-01-01T00:00:00Z'),
                    apple(trackViewUrl='https://apps.apple.com/gb/app/id6846975780'),
                    apple(version='2.0.0-beta'), apple(price=1), b'{"resultCount":0,"results":[]}']:
            self.assertEqual(self.collect(ios=bad), self.base)

    def test_play_rejects_ambiguous_or_wrong_offers(self):
        for bad in [play('varies'), play(package='another'), play(offers=[]), play(author={}),
                    play(url='https://example.org'), play(softwareVersion='2.3.4'),
                    play().replace(b'InStock', b'PreOrder'), play().replace(b'USD', b'CAD'),
                    play() + play('9.1.0'), b'captcha 4.5.6', play().replace(b'"141"', b'"999"')]:
            self.assertEqual(self.collect(android=bad), self.base)

    def test_limited_rollout_hold_and_explicit_withdrawal(self):
        self.assertEqual(self.collect(apple(), play(), cache=self.prior, pins={'android': 'hold'}),
                         dict(self.prior, ios='1.1.10'))
        self.assertEqual(self.collect(apple(), play(), cache=self.prior, pins={'ios': '1.1.5'}),
                         dict(self.base, android='1.2.0'))
        self.assertEqual(self.collect(apple(), play(), pins={'ios': 'typo', 'android': '9.9.9'}), self.base)

    def test_withdrawn_versions_are_not_restored_from_an_older_cache(self):
        live = json.dumps(self.base).encode()
        for pins in [{}, {'android': 'hold'}, {'android': self.prior['android']}]:
            self.assertEqual(self.collect(served=live, cache=self.prior, pins=pins), self.base)
        ambiguous = b'{"ios":"1.1.5","ios":"9.9.9","android":"1.1.7"}'
        self.assertEqual(self.collect(served=ambiguous, cache=self.prior), self.prior)
        with self.assertRaises(ValueError):
            m.decode(ambiguous)

    def test_version_file_and_destination(self):
        for bad in [b'{}', b'x'*129, b'{"ios":"1.2.3","android":"1.1.1","id":1}',
                    b'{"ios":"1.2","android":"1.2.3"}', b'{"ios":"1.2.3","android":"2.03.0"}']:
            with self.assertRaises(ValueError):
                m.decode(bad)
        with TemporaryDirectory() as root:
            path = Path(root)/'notice.json'
            m.save(path, self.base)
            self.assertEqual(m.decode(path.read_bytes()), self.base)
            with patch.object(m, 'read', return_value=path.read_bytes()):
                self.assertTrue(m.verify(path.read_bytes()))
                self.assertFalse(m.verify(json.dumps(self.prior).encode()))

    def test_compact_artifact_on_clean_runner_and_on_store_outage(self):
        with TemporaryDirectory() as root, patch.dict(os.environ, {}, clear=True), \
                patch.object(sys, 'argv', ['notices', '--refresh']), \
                patch.object(m, 'SITE', Path(root)/'site/notice.json'), \
                patch.object(m, 'CACHE', Path(root)/'cache/notice.json'):
            out = Path(root)/'output'
            os.environ['GITHUB_OUTPUT'] = str(out)
            m.save(m.SITE, self.base)
            payloads = {m.PLAY: play(), m.APPLE: apple(), m.LIVE: m.SITE.read_bytes()}
            with patch.object(m, 'read', side_effect=payloads.__getitem__):
                m.main()
            expected = b'{"ios":"1.1.10","android":"1.2.0"}\n'
            self.assertEqual(m.SITE.read_bytes(), expected)
            self.assertEqual(m.CACHE.read_bytes(), expected)
            self.assertEqual(out.read_text(), 'changed=true\n')
            out.write_text('')
            m.save(m.SITE, self.base)
            with patch.object(m, 'read', side_effect=TimeoutError):
                m.main()
            self.assertEqual(m.SITE.read_bytes(), expected)
            self.assertEqual(out.read_text(), '')

    def test_interrupted_refresh_preserves_live_hold_and_withdrawal(self):
        with TemporaryDirectory() as root, patch.dict(os.environ, {'IOS_NOTICE_PIN': 'hold',
                'ANDROID_NOTICE_PIN': '1.1.5'}, clear=True), \
                patch.object(sys, 'argv', ['notices', '--refresh']), \
                patch.object(m, 'SITE', Path(root)/'site/notice.json'), \
                patch.object(m, 'CACHE', Path(root)/'cache/notice.json'):
            m.save(m.SITE, self.prior)
            m.save(m.CACHE, self.prior)
            with patch.object(m, 'read', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                m.main()
            self.assertEqual(m.decode(m.SITE.read_bytes()), dict(self.prior, android='1.1.5'))
            m.save(m.SITE, self.prior)
            del os.environ['ANDROID_NOTICE_PIN']
            def stalled(url):
                if url == m.LIVE:
                    return json.dumps(self.base).encode()
                m.stop_lookup(None, None)
            with patch.object(m, 'read', side_effect=stalled):
                m.main()
            self.assertEqual(m.decode(m.SITE.read_bytes()), self.base)
            m.save(m.SITE, self.prior)
            with patch.object(m, 'read', side_effect=[json.dumps(self.base).encode(), KeyboardInterrupt]), \
                    self.assertRaises(KeyboardInterrupt):
                m.main()
            self.assertEqual(m.decode(m.SITE.read_bytes()), self.base)
            self.assertEqual(m.decode(m.CACHE.read_bytes()), self.prior)

    def test_publication_order(self):
        workflow = (Path(__file__).resolve().parents[1]/'.github/workflows/pages.yml').read_text()
        body = workflow.split('\n  publish:')[1].split('\n  receipt:')[0]
        self.assertLess(body.index('mobile_releases.py --refresh'), body.index('- id: upload'))
        self.assertLess(body.index('- id: deploy'), body.index('mobile_releases.py --verify'))
