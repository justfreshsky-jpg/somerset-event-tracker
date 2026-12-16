"""Offline checks for the single granted account of a mosque without a site."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from html import escape
import json
import os
import time
import unittest
from unittest.mock import patch

import cloud_collect as collect
import cloud_discovery as cloud
import discovery_state
import mosque_affiliations as affiliations
import official_social as social

NOW = datetime(2026, 12, 13, 9, tzinfo=timezone.utc)
OWNER = 'https://www.facebook.com/ExampleCenter'
OTHER = 'https://www.facebook.com/AnotherCenter'
POST = OWNER + '/posts/123'
CAPTION = 'Family Night\nDecember 15, 2026 at 6:00 PM\n10 Main St, Edison, NJ'
PROFILE = dict(id='directory-' + '1'*20, name='Example Center', address='10 Main St, Edison, NJ',
               city='Edison', state='NJ', tz='America/New_York', coords=[40.5, -74.4],
               identity_url=OWNER, source_urls=[OWNER], official_host='facebook.com',
               source_ids=[], _directory_profile=True, approval_state='approved',
               reviewed_at='2026-12-12T12:00:00Z', expires_at='2027-01-12T12:00:00Z')


def account_page(owner=OWNER, post=POST):
    return (f'<link rel="canonical" href="{owner}/">'
            '<meta property="og:title" content="Example Center">'
            '<meta property="og:description" content="10 Main Street, Edison, NJ">'
            f'<a rel="me" href="{OTHER}">Other</a><a href="{OTHER}/posts/123">Other</a>'
            f'<article><a href="{post}">Program</a></article>')


def post_page(url=POST, author=None):
    return (f'<meta property="og:url" content="{url}">'
            f'<meta property="og:description" content="{escape(CAPTION)}">'
            + (f'<meta property="article:author" content="{author}">' if author else ''))


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.profile = PROFILE.copy()
        self.registry = {'mosques': [self.profile]}
        self.pages = {OWNER: account_page(), POST: post_page()}
        # Exercise the historical grant contract with synthetic data only.
        stack = ExitStack()
        stack.enter_context(patch('source_policy.SOCIAL_READS', True))
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(affiliations, 'REGISTRY', self.registry))
        stack.enter_context(patch.object(affiliations, 'ORGANIZERS', []))
        stack.enter_context(patch('socket.getaddrinfo', side_effect=AssertionError('Offline test')))
        stack.enter_context(patch.object(cloud, 'SKIPPED_MOSQUE_SOURCES', set()))
        stack.enter_context(patch.object(cloud, 'REPORT', {}))

    def test_exact_grant(self):
        self.assertEqual(social.granted_account(self.profile), OWNER)
        for fields in [dict(_directory_profile=False), dict(identity_url=OTHER), dict(source_urls=[OWNER, OTHER]),
                       dict(official_host='example.org'), dict(identity_url=POST, source_urls=[POST])]:
            self.assertIsNone(social.granted_account(dict(self.profile, **fields)))

    def test_profile_must_confirm_account_name_and_full_local_address(self):
        key = f'<meta property="og:url" content="{OWNER}">'
        text = 'Example Center, 10 Main St, Edison NJ'
        self.assertTrue(social.confirmed_account(OWNER, key + text, self.profile))
        self.assertTrue(social.confirmed_account(OWNER, account_page(), self.profile))
        for body in [text, account_page(OTHER), key + 'Log in to continue ' + text,
                     key + text.replace('10', '110'), key + text.replace('Edison', 'Metuchen'),
                     key + text.replace('NJ', 'NY'), key + text.replace('Example', 'Another'),
                     key + account_page(OTHER), key + '<div role="article">' + text + '</div>',
                     key + '<div hidden>' + text + '</div>', key + '<blockquote>' + text + '</blockquote>',
                     key + '<article>' + text + '</article>', key + '<script>' + text + '</script>']:
            with self.subTest(body=body):
                self.assertFalse(social.confirmed_account(OWNER, body, self.profile))

    def test_mandatory_seed_has_coverage_and_never_probes_site_navigation(self):
        self.assertEqual(collect.seeds(NOW), [OWNER])
        original = affiliations.approved
        with patch.object(affiliations, 'approved', side_effect=lambda profile, now=NOW: original(profile, now)), \
             patch.object(cloud, 'read_social', side_effect=self.pages.__getitem__) as read, \
             patch.object(collect, 'build_opener') as website:
            result = collect.collect([OWNER])
            self.assertEqual(result['coverage'], {'required': 1, 'successful': 1})
            seed, = result['batch']['candidates']
            self.assertEqual(seed, {'source_url': OWNER, 'url': OWNER})
            self.assertEqual(cloud.structured_candidates(seed, self.fail, NOW), [])
            self.assertEqual(list(cloud.supplemental_pages(NOW, [])), [])
            with self.assertRaises(ValueError):
                cloud.structured_candidates(dict(seed, url=OTHER), self.fail, NOW)
            with self.assertRaises(ValueError):
                collect.scan(OTHER, time.monotonic()+20)
            read.assert_called_once_with(OWNER)
            self.pages[OWNER] = account_page(OTHER)
            changed = collect.collect([OWNER])
            collect.mark_mosque_skips(changed, NOW)
            self.assertEqual(changed['coverage']['successful'], 0)
            self.assertTrue(changed['batch']['gaps'][0].startswith('source_changed:'))
            self.pages[OWNER] = 'Log in to continue'
            blocked = collect.collect([OWNER])
            collect.mark_mosque_skips(blocked, NOW)
            self.assertEqual(collect.skipped_sources(blocked['batch']), {OWNER})
            website.assert_not_called()

    def test_publisher_reads_pinned_account_and_permalink_twice(self):
        intake = [({'source_url': OWNER, 'url': OWNER}, NOW)]
        checks = []
        def read(url, *, verification=False):
            checks.append((url, verification))
            return self.pages[url]
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(cloud, 'native_intake', return_value=(intake, NOW, {})), \
             patch.object(cloud, 'read_social', side_effect=read), \
             patch.object(discovery_state, 'load', return_value=[]), patch.object(discovery_state, 'save'):
            event, = cloud.load(NOW)
            self.assertEqual(checks, [(OWNER, False), (POST, False), (OWNER, True), (POST, True)])
            self.assertEqual((event['url'], event['source_url'], event['coords']), (POST, OWNER, PROFILE['coords']))
            self.assertEqual(cloud.REPORT['official_social']['granted_accounts_read'], 1)
            self.assertEqual(cloud.REPORT['mosque_pages']['observed'], 1)
            self.assertEqual(affiliations.evidence(dict(event, source_id='daily-discovery'), NOW), PROFILE['id'])

    def test_publication_rechecks_identity_even_when_initial_body_was_cached(self):
        self.addCleanup(cloud.read.cache_clear)
        cloud.read.cache_clear()
        with patch.object(cloud, 'public_host'), patch.object(cloud, 'build_opener') as opener, \
             patch.object(cloud, 'read_robots') as robots:
            robots.return_value.can_fetch.return_value = True
            response = opener.return_value.open.return_value.__enter__.return_value
            response.headers.get_content_charset.return_value = 'utf-8'
            response.read.side_effect = [account_page().encode(), post_page().encode(), account_page(OTHER).encode()]
            scan = social.DailyPosts.from_roster(NOW)
            item, = scan.collect(NOW, cloud.read_social, cloud.event_records)[0]
            with self.assertRaisesRegex(ValueError, 'identity'):
                cloud.verify(item, NOW)
            self.assertEqual(response.read.call_count, 3)

    def test_other_mosque_on_same_platform_and_gates(self):
        peer = dict(PROFILE, source_urls=[OTHER], identity_url=OTHER, id='directory-' + '2'*20)
        self.registry['mosques'].insert(0, peer)
        scan = social.DailyPosts.from_roster(NOW)
        self.assertEqual(len(scan.accounts), 2)
        rows, counts = scan.collect(NOW, self.pages.__getitem__, cloud.event_records, skipped={OTHER})
        self.assertEqual(counts['granted_accounts_protected'], 1)
        self.assertEqual(cloud.reviewed_identity(rows[0], NOW)['id'], self.profile['id'])
        self.assertEqual(scan.collect(NOW, self.fail, cloud.event_records, seconds=0)[1]['granted_accounts_deferred'], 2)
        self.profile['_approval_hold'] = True
        self.assertIsNone(cloud.reviewed_identity(rows[0], NOW))
        self.assertEqual(collect.seeds(NOW), [OTHER])
        self.assertFalse(social.DailyPosts.from_roster(NOW + timedelta(days=40)).accounts)

    def test_recheck_rejects_changed_account_or_post_and_preserves_cancellation(self):
        scan = social.DailyPosts.from_roster(NOW)
        rows, _ = scan.collect(NOW, self.pages.__getitem__, cloud.event_records)
        item, = rows
        for fields in [dict(source_url=OTHER), dict(identity_url=OTHER), dict(url=OWNER),
                       dict(evidence_url=OTHER + '/posts/123', url=OTHER + '/posts/123')]:
            with self.assertRaises(ValueError):
                cloud.verify(dict(item, **fields), NOW, self.fail)
        for account, post in [(account_page(OTHER), post_page()), (account_page().replace('10 Main', '11 Main'), post_page()),
                              (account_page(), post_page(author=OTHER)), (account_page(), 'Sign in to continue')]:
            with self.assertRaises(ValueError):
                cloud.verify(item, NOW, {OWNER: account, POST: post}.__getitem__)
        cancelled = social.text_event(CAPTION, PROFILE, POST)
        cancelled['eventStatus'] = 'https://schema.org/EventCancelled'
        self.pages[POST] += '<script type="application/ld+json">' + json.dumps(cancelled) + '</script>'
        with self.assertRaises(cloud.VerifiedCancellation):
            cloud.verify(item, NOW, self.pages.__getitem__)

    def test_unqualified_permalink_needs_exact_author(self):
        owner, post = 'https://www.instagram.com/Example', 'https://www.instagram.com/p/test123'
        self.profile.update(official_host='instagram.com', source_urls=[owner], identity_url=owner)
        pages = {owner: account_page(owner, post), post: post_page(post, owner)}
        scan = social.DailyPosts.from_roster(NOW)
        item, = scan.collect(NOW, pages.__getitem__, cloud.event_records)[0]
        self.assertEqual(cloud.verify(item, NOW, pages.__getitem__)[0]['url'], post)
        for author in [None, 'https://www.instagram.com/Guest']:
            pages[post] = post_page(post, author)
            with self.assertRaises(ValueError):
                cloud.verify(item, NOW, pages.__getitem__)
