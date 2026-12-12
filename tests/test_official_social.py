from datetime import datetime, timezone
from html import escape
import json
import unittest
from unittest.mock import patch

import cloud_discovery as cloud
import official_social as social

NOW = datetime(2026, 12, 12, 8, tzinfo=timezone.utc)
SITE = 'https://example.org/'
OWNER = 'https://www.facebook.com/ExampleCenter'
POST = OWNER + '/posts/123'
IDENTITY = '<h1>Example Center</h1><a rel="me" href="'+OWNER+'">Facebook</a>'
CAPTION = 'Family Night\nDecember 15, 2026 at 6:00 PM\n10 Main St, Edison, NJ'
PROFILE = dict(id='example', name='Example Center', tz='America/New_York',
               source_ids=[], address='10 Main St', city='Edison', state='NJ')


def page(caption=CAPTION):
    return '<link rel="canonical" href="'+POST+'"><meta property="og:description" content="'+escape(caption)+'">'


class SocialTests(unittest.TestCase):
    def test_daily_read_verification_and_source_link(self):
        batch = social.DailyPosts({'example'})
        pages = {SITE:IDENTITY, OWNER:'<a href="'+POST+'">New</a>', POST:page()}
        with patch.object(cloud, 'reviewed_identity', return_value=PROFILE):
            self.assertEqual(cloud.structured_candidates({'source_url':SITE,'url':SITE}, pages.__getitem__, NOW, batch), [])
            rows, counts = batch.collect(NOW, pages.__getitem__, cloud.event_records)
            self.assertEqual(counts, {'accounts_known':1,'accounts_read':1,'posts_with_facts':1})
            event, = cloud.verify(rows[0], NOW, pages.__getitem__)
            self.assertEqual((event['url'],event['source_url'],event['time']), (POST,SITE,'6:00 PM'))
            self.assertEqual(event['start'], '2026-12-15')
            pages[SITE] = '<h1>Example Center</h1>'
            with self.assertRaises(ValueError):
                cloud.verify(rows[0], NOW, pages.__getitem__)

    def test_reviewed_account_checked_even_when_calendar_has_no_html_leads(self):
        active = dict(PROFILE, source_ids=['example-calendar'], official_host='example.org',
                      approval_state='approved', reviewed_at='2026-12-01',expires_at='2027-01-01T00:00:00Z')
        roster = [{'id':'example-calendar','url':SITE,'public_social_urls':[OWNER]}]
        with patch('central_mosques.MOSQUES',roster), patch('mosque_affiliations.REGISTRY',{'mosques':[active]}):
            scan = social.DailyPosts.from_roster(NOW)
            self.assertEqual(list(scan.accounts), [('example',OWNER)])
            pages = {OWNER:'<a href="'+POST+'">New</a>', POST:page()}
            self.assertEqual(len(scan.collect(NOW,pages.__getitem__,cloud.event_records)[0]),1)
            active['_approval_hold'] = True
            self.assertFalse(social.DailyPosts.from_roster(NOW).accounts)

    def test_skips_are_isolated_and_next_scan_reads_again(self):
        scan = social.DailyPosts({'example'})
        scan.observe(SITE, SITE, IDENTITY, PROFILE)
        pages = {OWNER:'Log in to continue'}
        self.assertEqual(scan.collect(NOW, pages.__getitem__, cloud.event_records)[1]['accounts_skipped'], 1)
        pages.update({OWNER:'<a href="'+POST+'">post</a>', POST:page()})
        self.assertEqual(len(scan.collect(NOW, pages.__getitem__, cloud.event_records)[0]), 1)
        self.assertEqual(scan.collect(NOW, pages.__getitem__, cloud.event_records, seconds=0)[1]['deferred'],1)
        with patch.object(cloud, 'read_robots') as policy, patch.object(cloud, 'read') as transport:
            policy.return_value.can_fetch.return_value=False
            with self.assertRaises(ValueError): cloud.read_social(POST)
            transport.assert_not_called()

    def test_hold_wrong_account_date_venue_permalink_and_gates(self):
        self.assertFalse(social.post_for('https://www.facebook.com/someone/posts/123', OWNER))
        self.assertIsNone(social.account('https://www.facebook.com/groups/123'))
        for value in [page().replace(POST,OWNER), page('image only'), page().replace('Edison','Trenton'),
                      page()+' Log in to continue', page(CAPTION+'\nDecember 16, 2026')]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                social.document(POST,value,[OWNER],PROFILE)
        instagram='https://www.instagram.com/p/abc'
        account='https://www.instagram.com/example'
        with self.assertRaises(ValueError):
            social.document(instagram,page().replace(POST,instagram),[account],PROFILE)

    def test_cancellation_must_match_specific_official_post(self):
        scan = social.DailyPosts({'example'})
        scan.observe(SITE,SITE,IDENTITY,PROFILE)
        pages={SITE:IDENTITY,OWNER:'<a href="'+POST+'">post</a>',POST:page()}
        candidate=scan.collect(NOW,pages.__getitem__,cloud.event_records)[0][0]
        obj=social.text_event(CAPTION,PROFILE,POST)
        obj['eventStatus']='https://schema.org/EventCancelled'
        pages[POST]=page()+'<script type="application/ld+json">'+json.dumps(obj)+'</script>'
        with patch.object(cloud,'reviewed_identity',return_value=PROFILE), self.assertRaises(cloud.VerifiedCancellation):
            cloud.verify(candidate,NOW,pages.__getitem__)
