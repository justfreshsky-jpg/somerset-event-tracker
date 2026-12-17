"""Public-only fixture checks. No network, deployment or clock operations."""
from datetime import datetime, timedelta, timezone
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import public_sources as src
from refresh import build_catalog

NOW = datetime(2026, 12, 12, 9, tzinfo=timezone.utc)
IDS = ('mcmc', 'mcmc-jummah', 'icna-national', 'tawheed-edison')
SOURCES = [next(s for s in src.SOURCES if s['id'] == key) for key in IDS]
PAGE = SOURCES[-1]['url']
POLICY = PAGE + 'robots.txt'


class DeferredSourceTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(src._robots.clear)
        src._robots.clear()
        sleep = patch.object(src.time, 'sleep')
        self.addCleanup(sleep.stop)
        self.sleep = sleep.start()

    def test_policy_denial_honored_by_audit_adapter_and_discovery_until_next_run(self):
        import cloud_discovery as cloud
        cloud.read_page.cache_clear()
        self.addCleanup(cloud.read_page.cache_clear)
        for status in (401, 403, 429):
            src._robots.clear()
            with src.publication_access(), patch.object(src, '_read', side_effect=HTTPError(POLICY, status, '', {}, None)) as read, \
                 patch.object(cloud, 'read') as discovery:
                for url in (PAGE, PAGE+'second'):
                    with self.assertRaises(HTTPError):
                        src.read_public(url)
                with self.assertRaises(HTTPError):
                    cloud.read_page(PAGE+'third')
                self.assertEqual(read.call_count, 1)
                discovery.assert_not_called()
        src._robots.clear()
        with patch.object(src, '_read', side_effect=['User-agent: *\\nAllow: /', 'recovered']):
            self.assertEqual(src.read_public(PAGE), 'recovered')

    def test_rate_limit_respected_across_calendar_and_website_readers(self):
        import cloud_collect
        import nbic_source
        url = nbic_source.URL
        with src.publication_access(), patch.object(nbic_source, 'read') as calendar, \
             patch('cloud_discovery.public_host'), patch.object(cloud_collect, 'build_opener') as network:
            with self.assertRaises(HTTPError):
                src.guarded_get(url, Mock(side_effect=HTTPError(url, 429, '', {}, None)))
            with self.assertRaises(HTTPError):
                nbic_source.fetch_nbic(NOW)
            with self.assertRaises(HTTPError):
                cloud_collect.scan(url, time.monotonic()+60)
            calendar.assert_not_called()
            network.assert_not_called()

    def test_page_denial_is_narrow_but_rate_limit_stops_whole_origin(self):
        from unittest.mock import Mock
        with src.publication_access():
            self.check_stops()

    def check_stops(self):
        for code in (401, 403, 429):
            src._stops.clear()
            get = Mock(side_effect=[HTTPError(PAGE, code, '', {}, None), 'other'])
            for _ in range(2):
                with self.assertRaises(HTTPError):
                    src.guarded_get(PAGE, get)
            if code == 429:
                with self.assertRaises(HTTPError):
                    src.guarded_get(PAGE+'other', get)
                self.assertEqual(src.guarded_get('https://another.example/', get), 'other')
            else:
                self.assertEqual(src.guarded_get(PAGE+'other', get), 'other')
            self.assertEqual(get.call_count, 2)

    def test_four_gaps_recover_in_order_without_repeating_discovery(self):
        calls = []

        def fetch(key, now):
            calls.append(key)
            if key in IDS and calls.count(key) == 1:
                if key == IDS[-1]:
                    raise src.InconclusivePolicy('Unreadable robots policy')
                raise URLError(TimeoutError())
            return []

        reader = src.collect_direct(SOURCES + [{'id': 'daily-discovery'}], NOW, fetch, time.monotonic()+90)
        catalog = build_catalog(SOURCES, reader, [], NOW)
        self.assertEqual([s['status'] for s in catalog['sources']], ['ok'] * 4)
        self.assertEqual(reader('daily-discovery', NOW), [])
        self.assertEqual(calls[:4], list(IDS))
        self.assertCountEqual(calls[4:-1], IDS)
        self.assertEqual(calls[-1], 'daily-discovery')
        self.assertLess(calls.index('mcmc', 4), calls.index('mcmc-jummah', 4))
        self.sleep.assert_called()
        self.assertIsNone(src._recovery_deadline.get())

    def test_policy_must_be_read_again_before_any_page_access(self):
        missing = HTTPError(POLICY, 404, 'missing', {}, None)
        for second in ['User-agent: *\nAllow: /', 'User-agent: *\nDisallow: /', 'Bad Gateway', missing]:
            src._robots.clear()
            with self.subTest(second=str(second)), patch.object(src, '_read', side_effect=['Bad Gateway', second, 'page']) as read:
                reader = src.collect_direct(SOURCES[-1:], NOW, lambda *_: src.read_public(PAGE), time.monotonic()+90)
                allowed = second == 'User-agent: *\nAllow: /'
                if allowed:
                    self.assertEqual(reader(IDS[-1], NOW), 'page')
                else:
                    with self.assertRaises((ValueError, HTTPError)):
                        reader(IDS[-1], NOW)
                self.assertEqual([call.args[0] for call in read.call_args_list], [POLICY, POLICY] + ([PAGE] if allowed else []))

    def test_denials_and_challenges_never_retried(self):
        for first in ['User-agent: *\nDisallow: /', '<html>Access denied</html>', 'Please verify you are human',
                      '{"error":"blocked"}', HTTPError(POLICY, 429, 'slow down', {}, None)]:
            src._robots.clear()
            with self.subTest(first=str(first)), patch.object(src, '_read', side_effect=[first]) as read:
                reader = src.collect_direct(SOURCES[-1:], NOW, lambda *_: src.read_public(PAGE), time.monotonic()+90)
                with self.assertRaises((ValueError, HTTPError)):
                    reader(IDS[-1], NOW)
                read.assert_called_once_with(POLICY)

    def test_no_renewal_after_failure_or_budget_exhaustion(self):
        old = build_catalog(SOURCES, lambda *_: [], [], NOW-timedelta(days=1))
        for cutoff, attempts in [(0, 1), (time.monotonic()+90, 2)]:
            fetch = Mock(side_effect=URLError(TimeoutError()))
            reader = src.collect_direct(SOURCES, NOW, fetch, cutoff)
            catalog = build_catalog(SOURCES, reader, [old], NOW)
            self.assertEqual(fetch.call_count, attempts * 4)
            for record in catalog['sources']:
                self.assertEqual(record['status'], 'error')
                self.assertEqual(record['last_success'], old['generated_at'])
            self.assertIsNone(src._recovery_deadline.get())

    def test_widespread_outage_caps_recovery_and_never_repeats_held_sources(self):
        sources = SOURCES + [{'id': 'iceb-jummah'}, {'id': 'icna-georgia'}]
        calls = []

        def fetch(key, now):
            calls.append(key)
            if key == 'icna-georgia':
                raise ValueError('Organizer approval unavailable')
            raise TimeoutError()

        reader = src.collect_direct(sources, NOW, fetch, time.monotonic()+90)
        for item in sources:
            with self.assertRaises((ValueError, TimeoutError)):
                reader(item['id'], NOW)
        self.assertEqual(calls[:len(sources)], [s['id'] for s in sources])
        self.assertCountEqual(calls[len(sources):], [*IDS, 'iceb-jummah'])
        self.assertIsNone(src._recovery_deadline.get())

    def test_late_read_has_one_short_attempt_and_no_nested_retry(self):
        with patch.object(src, 'build_opener') as builder:
            builder.return_value.open.side_effect = URLError(TimeoutError())
            reader = src.collect_direct(SOURCES[:1], NOW, lambda *_: src._read(PAGE), time.monotonic()+90)
            with self.assertRaises(URLError):
                reader(IDS[0], NOW)
            self.assertEqual([c.kwargs['timeout'] for c in builder.return_value.open.call_args_list], [15, 15, 10])

    def test_directory_timeout_recovers_but_denial_never_retries(self):
        source = next(s for s in src.SOURCES if s['id'] == 'mcnj-website')
        for error, attempts in [(src.socket.timeout(), 2), (HTTPError(source['url'],403,'blocked',{},None),1)]:
            fetch = Mock(side_effect=[error, []])
            reader = src.collect_direct([source], NOW, fetch, time.monotonic()+90)
            result = build_catalog([source], reader, [], NOW)
            self.assertEqual(fetch.call_count, attempts)
            self.assertEqual(result['sources'][0]['status'], 'ok' if attempts == 2 else 'error')
