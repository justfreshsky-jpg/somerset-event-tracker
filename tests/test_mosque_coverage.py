import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from central_mosques import fetch_mosque
from mosque_coverage import review, inspect, shared_mosque_reader

NOW=datetime(2026,11,30,12,tzinfo=timezone.utc)
RULE={'title':'Lesson','url':'https://example.org/programs/','pattern':'Lesson Mondays 7 PM 2026', 'weekdays':[0], 'time':'7 PM','first':'2026-11-30','last':'2026-12-07'}
M={'id':'example','name':'Example mosque','url':'https://example.org/','city':'Edison','address':'1 Main Street','identity':'Example mosque','program_rules':[RULE]}
class CoverageTests(unittest.TestCase):
 def test_rechecks_dates_and_preserves_exact_source_link(self):
  pages={M['url']:'Example mosque',RULE['url']:'Lesson Mondays 7 PM 2026'}
  with patch('central_mosques.MOSQUES',[M]):
   rows=fetch_mosque('example',NOW,pages.__getitem__)
   self.assertEqual([r['start'] for r in rows],['2026-11-30','2026-12-07'])
   self.assertTrue(all(r['url']==RULE['url'] and 'projection' in r['note'] for r in rows))
   pages[RULE['url']]='Lesson Tuesdays 6 PM'
   with self.assertRaises(ValueError):fetch_mosque('example',NOW,pages.__getitem__)
 def test_cancelled_schedule_not_projected(self):
  m=dict(M,program_rules=[dict(RULE,pattern='Lesson.*?2026')])
  with patch('central_mosques.MOSQUES',[m]):
   self.assertEqual(fetch_mosque('example',NOW,lambda u:'Example mosque Lesson cancelled Mondays 7 PM 2026'),[])
 def test_social_login_is_not_complete_coverage(self):
  result=inspect('https://www.facebook.com/example',lambda u:'Log in to Facebook')
  self.assertEqual(result['status'],'limited_social_access')
 def test_approved_roster_receipts_do_not_make_directory_verified(self):
  m=dict(M,url='https://www.zabihah.com/mosques/example',program_rules=[])
  profile={'id':'example','approval_state':'approved','reviewed_at':'2026-11-30','expires_at':'2027-02-28T00:00:00Z'}
  with patch('mosque_coverage.MOSQUES',[m]), patch('mosque_affiliations.REGISTRY',{'mosques':[profile]}):
   result=review(NOW,lambda u:'Mosque directory')
  self.assertEqual(result['mosques_reviewed'],1)
  self.assertFalse(result['mosques'][0]['official_site_identified'])
 def test_failure_does_not_leak_exception_body(self):
  def read(u):raise ValueError('private diagnostic')
  self.assertEqual(inspect('https://example.org/',read)['reason'],'ValueError')
 def test_link_discovery_rejects_credentials_and_other_hosts(self):
  result=inspect('https://example.org/',lambda u:'<a href="https://user:password@example.org/events/new">bad</a><a href="https://other.org/events/new">other</a><a href="/events/new">new</a>')
  self.assertEqual(result['discovered_links'],['https://example.org/events/new'])

 def test_rss_exposes_same_host_review_links_without_importing_post_dates(self):
  result=inspect('https://example.org/feed/',lambda _: '<rss><channel><item><link>https://example.org/new-announcement/</link><pubDate>Mon, 30 Nov 2026</pubDate></item><item><link>https://other.org/event</link></item></channel></rss>')
  self.assertEqual(result['discovered_links'],['https://example.org/new-announcement/'])
  self.assertEqual(result['event_coverage'],'not_established_by_page_access')


class PublicationPageTests(unittest.TestCase):
    def test_adapter_recovers_one_failed_page_without_refetching_good_page(self):
        from unittest.mock import Mock
        program = RULE['url']
        pages = {M['url']: 'Example mosque', program: 'Lesson Mondays 7 PM 2026'}
        def fetch(url):
            if url == program and len(read.call_args_list) == 2:
                raise TimeoutError()
            return pages[url]

        read = Mock(side_effect=fetch)
        current = shared_mosque_reader([M], read)
        inspect(M['url'], current)
        self.assertEqual(inspect(program, current)['status'], 'unavailable')
        with patch('central_mosques.MOSQUES', [M]):
            rows = fetch_mosque('example', NOW, current)
        self.assertEqual(len(rows), 2)
        self.assertEqual([call.args[0] for call in read.call_args_list],
                         [M['url'], program, program])

    def test_successful_page_read_never_substitutes_for_a_verified_schedule(self):
        pages = {M['url']: 'Example mosque', RULE['url']: 'No published time'}
        current = shared_mosque_reader([M], pages.__getitem__)
        inspect(RULE['url'], current)
        with patch('central_mosques.MOSQUES', [M]), self.assertRaisesRegex(ValueError, 'schedule changed'):
            fetch_mosque('example', NOW, current)
        pages[RULE['url']] = 'Lesson Mondays 7 PM 2026'
        next_build = shared_mosque_reader([M], pages.__getitem__)
        self.assertEqual(next_build(RULE['url']), pages[RULE['url']])

    def test_persistent_policy_failure_stays_unavailable(self):
        def read(url):
            if url == RULE['url']:
                raise ValueError('Unreadable robots policy')
            return 'Example mosque'

        current = shared_mosque_reader([M], read)
        self.assertEqual(inspect(RULE['url'], current)['reason'], 'ValueError; Unreadable robots policy')
        with patch('central_mosques.MOSQUES', [M]), self.assertRaisesRegex(ValueError, 'Unreadable robots'):
            fetch_mosque('example', NOW, current)
