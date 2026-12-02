from datetime import datetime, timezone
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

import cloud_discovery
import nbic_source
import public_sources
from source_policy import RejectRedirect, robots_policy


class SourcePolicyTests(unittest.TestCase):
    def tearDown(self):
        public_sources._robots.clear()
        cloud_discovery.read_page.cache_clear()

    def test_valid_empty_comments_extensions_and_captcha_paths(self):
        for text in ('', '# No restrictions', '\ufeff# Empty rules\n', 'Sitemap: https://example.org/sitemap.xml'):
            self.assertTrue(robots_policy(text).can_fetch('FreshSkyEventTracker', 'https://example.org/events'))
        rules = robots_policy('User-agent: *\nDisallow: /captcha/\nAllow: /events/\nCustom-rule: value')
        self.assertTrue(rules.can_fetch('FreshSkyEventTracker', 'https://example.org/events/'))
        self.assertFalse(rules.can_fetch('FreshSkyEventTracker', 'https://example.org/captcha/'))

    def test_unreadable_policy_never_means_allow_all(self):
        for text in ('<html><title>Just a moment</title></html>', 'Verify you are human',
                     '{"error":"denied"}', 'Captcha: complete the test', 'unrecognized page prose',
                     'User-agent: *\n' + ' ' * 128001):
            with self.subTest(text=text[:30]), self.assertRaisesRegex(ValueError, 'robots policy'):
                robots_policy(text)

    def test_all_existing_source_readers_stop_before_event_page(self):
        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        readers = [
            (public_sources, '_read', lambda: public_sources.read_public('https://mcmcnj.org/wp-json/mcmc/v1/events')),
            (nbic_source, 'read', lambda: nbic_source.fetch_nbic(now)),
            (cloud_discovery, 'read', lambda: cloud_discovery.read_page('https://mcmcnj.org/events-calendar/')),
        ]
        for module, method, invoke in readers:
            for body in ('<html>Access denied</html>', 'Please verify you are human', '{"error":"blocked"}'):
                public_sources._robots.clear()
                cloud_discovery.read_page.cache_clear()
                with patch.object(module, method, return_value=body) as read, self.assertRaises(ValueError):
                    invoke()
                self.assertEqual(read.call_count, 1)

    def test_nbic_missing_policy_allows_page_but_denials_and_failures_stop(self):
        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        for code in (404, 410):
            with patch.object(nbic_source, 'read', side_effect=[HTTPError(nbic_source.URL+'robots.txt',code,'',{},None),'page']) as read, \
                 patch.object(nbic_source, 'parse_nbic', return_value=[]) as parse:
                self.assertEqual(nbic_source.fetch_nbic(now), [])
                self.assertEqual(read.call_count, 2)
                parse.assert_called_once_with('page', now)
        for code in (401, 403, 429, 500, 503):
            with patch.object(nbic_source, 'read', side_effect=HTTPError(nbic_source.URL+'robots.txt',code,'',{},None)) as read, self.assertRaises(HTTPError):
                nbic_source.fetch_nbic(now)
            self.assertEqual(read.call_count, 1)

    def test_direct_readers_install_redirect_guard_and_never_follow_unchecked_target(self):
        for module, invoke in [(public_sources, lambda: public_sources._read('https://mcmcnj.org/events-calendar/')),
                               (nbic_source, lambda: nbic_source.read(nbic_source.URL))]:
            with patch.object(module, 'build_opener') as opener:
                opener.return_value.open.side_effect = ValueError('stop before network')
                with self.assertRaises(ValueError):
                    invoke()
                handler = opener.call_args.args[0]
                self.assertIsInstance(handler, RejectRedirect)
                for target in ('https://example.org/blocked', 'https://elsewhere.org/'):
                    with self.assertRaisesRegex(ValueError, 'renewed access review'):
                        handler.redirect_request(Request('https://example.org/allowed'), None, 302, '', {}, target)


if __name__ == '__main__':
    unittest.main()
