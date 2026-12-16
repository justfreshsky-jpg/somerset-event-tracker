"""Current production policy. All I/O is synthetic."""
from unittest import TestCase
from unittest.mock import Mock, patch
import time

import cloud_collect as collector
import cloud_discovery as cloud
import directory_discovery as directory
import dynamic_organizers
import mosque_affiliations as registry
import mosque_coverage
import official_social
import public_sources
import refresh
import source_policy
from test_directory_discovery import URL, html, archive, sitemap
from test_dynamic_organizers import NOW, profile
from test_cloud_discovery import EVENT
from test_discovery import rows, NOW as VERIFIED_DAY

HOME = 'https://example.org/'
OWNER = 'https://www.facebook.com/ExampleMosque'
POST = OWNER + '/posts/123'


class WebsiteOnly(TestCase):
    def setUp(self):
        self.assertFalse(source_policy.SOCIAL_READS)
        self.office = profile()
        self.legacy = dict(profile(), id='directory-'+'e'*20, official_host='facebook.com', source_urls=[OWNER])
        roster = dynamic_organizers.profiles([self.office, self.legacy])
        for name, value in [('REGISTRY', {'mosques':roster}), ('ORGANIZERS', [])]:
            replacement = patch.object(registry, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)

    def test_only_websites_have_daily_obligations(self):
        self.assertEqual(collector.seeds(NOW), [HOME+'events'])
        self.assertEqual(collector.identity_roles(NOW), {'required':1, 'successful':1})
        tracker = official_social.DailyPosts.from_roster(NOW)
        self.assertEqual(tracker.mosque_ids, {self.office['id']})
        body = '<a rel="me" href="'+OWNER+'">Follow</a>'
        with patch.object(official_social, 'account_links') as accounts:
            for url in [HOME, HOME+'events']:
                tracker.observe(HOME, url, body, self.office)
            accounts.assert_not_called()
        self.assertEqual(tracker.observed, {self.office['id']})
        self.assertEqual(tracker.accounts, {})
        reader = Mock()
        events, counts = tracker.collect(NOW, reader, self.fail)
        self.assertEqual(events, [])
        self.assertEqual(counts['accounts_read'], 0)
        self.assertFalse(counts['enabled'])
        reader.assert_not_called()

    def test_no_outbound_requests_even_for_aliases_or_legacy_seeds(self):
        with patch('socket.getaddrinfo') as dns, patch.object(cloud,'read_robots') as robots, \
                patch.object(cloud,'read') as read, patch.object(collector,'build_opener') as opener:
            for url in [OWNER, POST, 'https://m.facebook.com/example', 'https://youtu.be/example',
                        'https://www.instagram.com/p/abc', 'https://x.com/example', 'https://bsky.app/profile/user']:
                self.assertIsNone(directory.website(url))
                for fetch in (cloud.public_host, cloud.read_page, cloud.read_social, public_sources.read_public):
                    with self.subTest(url=url, reader=fetch), self.assertRaises(ValueError):
                        fetch(url)
                with self.assertRaises(ValueError):
                    collector.scan(url, time.monotonic()+10)
            for io in (dns, robots, read, opener):
                io.assert_not_called()
        self.assertEqual(directory.website('https://example.org/facebook/events'), HOME+'facebook/events')

    def test_directory_only_emits_website_leads(self):
        pages = {directory.SITEMAP:sitemap([URL]), directory.DOWNLOAD:archive(),
                 URL:html(website=None, facebook=OWNER)}
        reader = Mock()
        with patch.object(directory, 'profile_accounts') as lookup:
            result = directory.collect(0, NOW, pages.__getitem__, social_readers=(reader,reader))
            lookup.assert_not_called()
        reader.assert_not_called()
        self.assertEqual(result['social_leads'], {})
        self.assertEqual(result['social_counts'], {})
        self.assertEqual(result['profile_checks'], {'required':1, 'successful':1})
        self.assertTrue(result['website_leads'])

    def test_audit_does_not_expose_or_fetch_account_links(self):
        fixture = dict(id=self.office['id'], name='Example', url=HOME,
                       public_social_urls=[OWNER], audit_pages=[POST, HOME+'events'])
        reader = Mock(return_value='<a href="'+OWNER+'">Follow</a>')
        with patch.object(mosque_coverage, 'MOSQUES', [fixture]):
            report = mosque_coverage.review(NOW, reader)
        self.assertEqual({c.args[0] for c in reader.call_args_list}, {HOME, HOME+'events'})
        self.assertNotIn('facebook.com', str(report))

    def test_previous_and_pending_posts_cannot_bypass_website_policy(self):
        reader = Mock()
        with self.assertRaisesRegex(ValueError,'Website source required'):
            cloud.verify(dict(EVENT, url=POST, evidence_url=POST), NOW, reader)
        reader.assert_not_called()
        good, = rows()
        with patch.object(cloud,'REPORT',{}):
            old = refresh.build_catalog([refresh.discovery.SOURCE], lambda *_:[good], [], VERIFIED_DAY)
            self.assertEqual(len(old['events']), 1)
            prior = old['events'][0]
            prior.update(url=POST, evidence_url=POST)
            with patch.object(cloud,'UNAVAILABLE_URLS',{POST}):
                output = refresh.build_catalog([refresh.discovery.SOURCE], lambda *_:[], [old], VERIFIED_DAY)
            self.assertEqual(output['events'], [])
