from datetime import datetime, timezone
import hashlib
import io
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

import cloud_discovery
import cloud_collect
import nbic_source
import public_sources
import source_policy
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

    def empty_shell_fixture(self):
        # Synthetic reviewed shell, not a live website export. Only nonce bytes vary.
        normalized = '<html><body><div id="root"></div>' + ''.join(
            '<script type="NONCE-module" src="/assets/app.js"></script>' for _ in range(6))
        normalized += '<script data-cf-settings="NONCE-|49"></script></body></html>'
        return normalized.replace('NONCE', 'a' * 24), hashlib.sha256(normalized.encode()).hexdigest()

    def test_reviewed_isna_shell_is_url_and_exact_content_bound(self):
        body, digest = self.empty_shell_fixture()
        url = 'https://isna.net/robots.txt'
        with patch.object(source_policy, 'ISNA_EMPTY_ROBOTS_SHA256', digest):
            for shell in (body, body.replace('a' * 24, 'b' * 24)):
                self.assertTrue(robots_policy(shell, url).can_fetch('FreshSkyEventTracker', 'https://isna.net/upcoming-events'))
            for other in (None, 'https://example.org/robots.txt', 'https://www.isna.net/robots.txt',
                          'http://isna.net/robots.txt', url + '?different=1'):
                with self.assertRaises(ValueError): robots_policy(body, other)
            for changed in (body.replace('app.js', 'changed.js'), body + '\nUser-agent: *\nDisallow: /',
                            body.replace('<div id="root"></div>', 'Verify you are human'),
                            body.replace('a' * 24, 'b' * 24, 1), body + 'a' * 24):
                with self.assertRaises(ValueError): robots_policy(changed, url)
            denied = robots_policy('User-agent: *\nDisallow: /', url)
            self.assertFalse(denied.can_fetch('FreshSkyEventTracker', 'https://isna.net/upcoming-events'))

    def test_reviewed_asset_fingerprints_change_without_accepting_other_markup(self):
        body, _ = self.empty_shell_fixture()
        body = body.replace('/assets/app.js', '/assets/index-AbCd1234.js', 1)
        body += '<link href="/assets/index-ZyXw9876.css">'
        normalized = body.replace('a' * 24, 'NONCE').replace('AbCd1234', 'ASSET').replace('ZyXw9876', 'ASSET')
        with patch.object(source_policy, 'ISNA_EMPTY_ROBOTS_SHA256', hashlib.sha256(normalized.encode()).hexdigest()):
            self.assertTrue(source_policy.reviewed_empty_robots(body, 'https://isna.net/robots.txt'))
            self.assertTrue(source_policy.reviewed_empty_robots(body.replace('AbCd1234', 'New_1234'), 'https://isna.net/robots.txt'))
            for changed in (body + 'User-agent: *\nDisallow: /', body.replace('root', 'challenge'),
                            body.replace('/assets/index-', 'https://other.example/index-'),
                            body.replace('AbCd1234', 'invalid.long')):
                self.assertFalse(source_policy.reviewed_empty_robots(changed, 'https://isna.net/robots.txt'))

    def test_reviewed_isna_policy_is_shared_by_all_three_event_readers(self):
        body, digest = self.empty_shell_fixture()
        url = 'https://isna.net/events/'
        page = '<html><body>Official event announcements are listed here for public visitors.</body></html>'
        class Response(io.BytesIO):
            headers = type('Headers', (), {'get_content_charset': lambda self: 'utf-8'})()
            def __init__(self, value, address):
                super().__init__(value.encode())
                self.address = address
            def geturl(self): return self.address
        def open_response(request, **kwargs):
            return Response(body if request.full_url.endswith('/robots.txt') else page, request.full_url)
        with patch.object(source_policy, 'ISNA_EMPTY_ROBOTS_SHA256', digest):
            with patch.object(public_sources, '_read', side_effect=[body, page]):
                self.assertEqual(public_sources.read_public(url), page)
            with patch.object(cloud_discovery, 'read', side_effect=[body, page]):
                self.assertEqual(cloud_discovery.read_page(url), page)
            with patch.object(cloud_collect, 'build_opener') as opener, patch.object(cloud_discovery, 'public_host'):
                opener.return_value.open.side_effect = open_response
                self.assertEqual(cloud_collect.scan(url, time.monotonic() + 5), [{'source_url': url, 'url': url}])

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

    def test_collector_uses_final_robots_url_for_reviewed_exception(self):
        body, digest = self.empty_shell_fixture()
        url = 'https://isna.net/events/'
        page = '<html><body>Official event announcements are listed here for public visitors.</body></html>'
        class Response(io.BytesIO):
            headers = type('Headers', (), {'get_content_charset': lambda self: 'utf-8'})()
            def __init__(self, value, address):
                super().__init__(value.encode())
                self.address = address
            def geturl(self): return self.address
        for target in ('https://isna.net/', 'https://www.isna.net/robots.txt'):
            for policy, allowed in ((body, False), ('User-agent: *\nAllow: /', True)):
                def open_response(request, **kwargs):
                    if request.full_url == 'https://isna.net/robots.txt':
                        raise HTTPError(request.full_url, 302, '', {'Location': target}, None)
                    return Response(policy if request.full_url == target else page, request.full_url)
                with patch.object(source_policy, 'ISNA_EMPTY_ROBOTS_SHA256', digest), \
                     patch.object(cloud_collect, 'build_opener') as opener, patch.object(cloud_discovery, 'public_host'):
                    opener.return_value.open.side_effect = open_response
                    if allowed:
                        self.assertEqual(cloud_collect.scan(url, time.monotonic() + 5), [{'source_url': url, 'url': url}])
                    else:
                        with self.assertRaisesRegex(ValueError, 'Unreadable robots policy'):
                            cloud_collect.scan(url, time.monotonic() + 5)
                    self.assertEqual(opener.return_value.open.call_count, 3 if allowed else 2)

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

class ConservativeAccessTests(unittest.TestCase):
    def test_root_allow_does_not_hide_a_specific_or_wildcard_denial(self):
        rules=robots_policy('User-agent: *\nAllow: /\nDisallow: /blocked\nDisallow: /*?format=json\nDisallow: /exact$')
        for path in ['/blocked','/blocked/item','/events?format=json','/exact']:
            self.assertFalse(rules.can_fetch('FreshSkyEventTracker','https://example.org'+path))
        for path in ['/events','/exactly']:
            self.assertTrue(rules.can_fetch('FreshSkyEventTracker','https://example.org'+path))

    def test_unrelated_agent_restriction_does_not_become_global(self):
        rules=robots_policy('User-agent: OtherBot\nDisallow: /\n\nUser-agent: *\nDisallow: /private')
        self.assertTrue(rules.can_fetch('FreshSkyEventTracker','https://example.org/events'))
        self.assertFalse(rules.can_fetch('FreshSkyEventTracker','https://example.org/private'))

    def test_explicit_public_form_allow_survives_broad_denial(self):
        rules=robots_policy('User-agent: *\nAllow: /forms\nDisallow: /')
        self.assertTrue(rules.can_fetch('FreshSkyEventTracker','https://docs.google.com/forms/d/e/public/viewform'))
        self.assertFalse(rules.can_fetch('FreshSkyEventTracker','https://docs.google.com/private'))

    def test_shared_host_tenant_boundary(self):
        source='https://us.mohid.co/ny/syracuse/example'
        for url in [source, source+'/', source+'/events', source+'?date=2026']:
            self.assertTrue(source_policy.same_organizer_url(source,url))
        for path in ['/ny/syracuse/other/events','/ny/syracuse/example-other','/ny/syracuse/example/../other','/ny/syracuse/example/%2e%2e/other','/']:
            self.assertFalse(source_policy.same_organizer_url(source,'https://us.mohid.co'+path))
