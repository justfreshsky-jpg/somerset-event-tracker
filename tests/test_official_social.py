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


@patch('source_policy.SOCIAL_READS', True)  # Offline legacy account fixtures.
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

    def test_ordinary_official_icons_need_reciprocal_proof_at_both_reads(self):
        scan = social.DailyPosts({'example'})
        site = '<h1>Example Center</h1><footer><a href="'+OWNER+'">Facebook</a></footer>'
        pages = {SITE:site, OWNER:'<a href="'+POST+'">post</a>', POST:page()}
        scan.observe(SITE, SITE, site, PROFILE)
        self.assertEqual(scan.collect(NOW, pages.__getitem__, cloud.event_records)[1]['accounts_unconfirmed'], 1)
        pages[OWNER] += '<article><a href="'+SITE+'">Website</a></article>'
        self.assertEqual(scan.collect(NOW, pages.__getitem__, cloud.event_records)[1]['accounts_unconfirmed'], 1)
        pages[OWNER] += '<header><a href="'+SITE+'">Website</a></header>'
        rows, counts = scan.collect(NOW, pages.__getitem__, cloud.event_records)
        self.assertEqual(counts['posts_with_facts'],1)
        with patch.object(cloud, 'reviewed_identity', return_value=PROFILE):
            self.assertEqual(cloud.verify(rows[0], NOW, pages.__getitem__)[0]['url'],POST)
            pages[OWNER] = '<a href="https://other.org/">Website</a>'
            with self.assertRaisesRegex(ValueError, 'author'):
                cloud.verify(rows[0], NOW, pages.__getitem__)

    def test_only_unambiguous_first_person_navigation(self):
        anchor = '<a aria-label="Follow us on Facebook" href="'+OWNER+'">link</a>'
        self.assertEqual(social.official_accounts('<nav>'+anchor+'</nav>', PROFILE), [OWNER])
        for html in [anchor, '<article><footer>'+anchor+'</footer></article>',
                     '<footer hidden>'+anchor+'</footer>', '<footer>'+anchor+anchor.replace('ExampleCenter','Guest')+'</footer>',
                     '<nav>'+anchor.replace('Facebook','Instagram')+'</nav>']:
            self.assertEqual(social.official_accounts(html, PROFILE), [])
        self.assertIsNone(social.account('https://facebook.com/sharer.php'))

    def test_read_sixth_post_and_isolate_malformed_href(self):
        scan = social.DailyPosts({'example'})
        scan.observe(SITE, SITE, IDENTITY, PROFILE)
        pages = {OWNER:'<a href="https://[bad">x</a>'+''.join('<a href="'+OWNER+'/posts/'+str(i)+'">post</a>' for i in range(118,124)),POST:page()}
        rows, counts = scan.collect(NOW, pages.__getitem__, cloud.event_records)
        self.assertEqual((counts['posts_skipped'],rows[0]['url']),(5,POST))

    def test_same_path_redirect_must_pass_policy_again(self):
        with patch.object(cloud,'read_robots') as rules, patch.object(cloud,'read') as fetch:
            rules.return_value.can_fetch.side_effect = [True,True,True]
            fetch.side_effect = [cloud.OrganizerRedirect(OWNER+'/'),'ok',cloud.OrganizerRedirect(OWNER+'/login')]
            self.assertEqual(cloud.read_social(OWNER),'ok')
            self.assertEqual(rules.call_count,2)
            with self.assertRaises(ValueError):
                cloud.read_social(OWNER)

    def test_add_missing_approved_homepage_once_and_preserve_skips(self):
        profile = dict(PROFILE, identity_url=SITE, official_host='example.org',approval_state='approved',
                       reviewed_at='2026-12-01',expires_at='2027-01-01T00:00:00Z')
        with patch('mosque_affiliations.REGISTRY',{'mosques':[profile]}), patch.object(cloud,'SKIPPED_MOSQUE_SOURCES',set()):
            extra = list(cloud.supplemental_pages(NOW, [({'source_url':SITE,'url':SITE+'calendar'},NOW)]))
            self.assertEqual(extra,[({'source_url':SITE,'url':SITE},NOW)])
            self.assertFalse(list(cloud.supplemental_pages(NOW,extra)))
            self.assertFalse(list(cloud.supplemental_pages(NOW,[({'source_url':SITE,'url':'https://www.example.org/'},NOW)])))
            cloud.SKIPPED_MOSQUE_SOURCES.add(SITE+'calendar')
            self.assertFalse(list(cloud.supplemental_pages(NOW,[])))
            cloud.SKIPPED_MOSQUE_SOURCES.clear()
            profile['_approval_hold'] = True
            self.assertFalse(list(cloud.supplemental_pages(NOW,[])))

    def test_approved_spelling_is_not_substring_identity(self):
        named = dict(PROFILE,name='Example Mosque Centre (EMC)',_directory_profile=True)
        self.assertTrue(cloud.organizer_named(named,'Welcome to Example Masjid Center'))
        self.assertFalse(cloud.organizer_named(named,'AnotherExample Masjid Center'))
        self.assertFalse(cloud.organizer_named(named,'EMC'))

    def test_social_tracking_parameters_removed_before_reads(self):
        self.assertEqual(social.account(OWNER+'?mibextid=example'),OWNER)
        self.assertEqual(social.account('https://instagram.com/example/?igsh=xyz'),'https://instagram.com/example')
        self.assertFalse(social.account(OWNER+'?redirect=private'))
        self.assertFalse(social.account(OWNER+'?other=unknown'))
        scan = social.DailyPosts({'example'})
        scan.observe(SITE,SITE,IDENTITY,PROFILE)
        rows, _ = scan.collect(NOW, {OWNER:'<a href="'+POST+'?mibextid=example">post</a>',POST:page()}.__getitem__,cloud.event_records)
        self.assertEqual(rows[0]['url'],POST)

    def test_mixed_roster_accounts_first_even_when_one_post_feed_is_busy(self):
        accounts = {OWNER+str(i) for i in range(575)}
        scan = social.DailyPosts({'example'})
        reads = []
        for owner in accounts:
            scan.observe(SITE,SITE,IDENTITY.replace(OWNER,owner),PROFILE)
        def read(url):
            reads.append(url)
            if url == OWNER+'0':
                return 'Log in to continue'
            if url == OWNER+'1':
                raise TimeoutError()
            if url == OWNER+'2':
                return ''.join('<a href="'+url+'/posts/'+str(i)+'">link</a>' for i in range(21))
            return '<p>No current events</p>'
        rows, counts = scan.collect(NOW,read,cloud.event_records)
        self.assertEqual(rows,[])
        self.assertEqual(set(reads[:575]),accounts)
        self.assertEqual((counts['accounts_known'],counts['accounts_read'],counts['accounts_skipped']), (575,573,2))
        self.assertEqual((counts['posts_deferred'],counts['posts_skipped']),(1,20))
