import unittest
from datetime import datetime, timezone
from isna_source import parse_isna

class IsnaTests(unittest.TestCase):
    def test_literal_directory_dates_venue_and_expiry(self):
        card = '{buttons:`More Details`,buttonsUrl:`education-forum`,image:`/a.webp`,alt:`ISNA Education Forum`,list:[`Venue: Hilton Orange County/Costa Mesa`,`Address: 3050 Bristol St. Costa Mesa, CA 92626`,`Date: January 15-16, 2027`]}'
        body = 'UpcomingEventsList:['+card+']},next={}'
        row, = parse_isna(body,datetime(2026,11,30,tzinfo=timezone.utc))
        self.assertEqual((row['start'],row['end'],row['city'],row['tz']),('2027-01-15','2027-01-16','Costa Mesa','America/Los_Angeles'))
        self.assertEqual(parse_isna(body,datetime(2027,2,1,tzinfo=timezone.utc)),[])
        for changed in [body.replace(', 2027',''),body.replace(', CA 92626',', XX 92626'), 'changed website']:
            with self.assertRaises(ValueError):parse_isna(changed,datetime(2026,11,30,tzinfo=timezone.utc))

    def test_official_script_and_literal_cards_across_build_formats(self):
        from isna_source import fetch_isna, URL
        stamp = datetime(2026,12,23,tzinfo=timezone.utc)
        ref = '/assets/index-apptest8.js'
        card = ('{buttons:"More Details",buttonsUrl:"education-forum",image:"/images/one.webp",'
                'alt:"Education Forum",list:["Venue: Test Center","Address: 1 Main St. Irvine, CA 92626","Date: Jan 15, 2027"]}')
        bundle = 'UpcomingEventsList:['+card+']},$next=1'
        page = '<script type="module" src = '+repr(ref)+'></script>'
        docs = {URL:page,'https://isna.net'+ref:bundle}
        event, = fetch_isna(stamp,docs.__getitem__)
        self.assertEqual(event['url'],URL+'/education-forum')
        for bad in ('<!--'+page+'-->','<template>'+page+'</template>',page+page,
                    page.replace('src','data-src'),page.replace('/assets/','//invalid.org/assets/')):
            with self.assertRaises(ValueError):
                fetch_isna(stamp,dict(docs,**{URL:bad}).__getitem__)
        registration = card.replace('More Details','Register Here').replace('education-forum','https://isna.tfaforms.net/65')
        self.assertEqual(parse_isna(bundle.replace(card,card+','+registration),stamp),[event])
        for bad in (bundle+bundle, bundle.replace(card,card+','+registration.replace('isna.tfaforms.net','invalid.org')),
                    bundle.replace('More Details','Unknown action'),bundle.replace('Test Center','${x}'),
                    bundle.replace('Jan 15','Jan 35'),bundle.replace('CA 92626','XX 92626')):
            with self.assertRaises(ValueError):
                parse_isna(bad,stamp)

    def test_date_parser_reports_a_safe_specific_failure(self):
        import refresh
        self.assertIn('ISNA full date missing',refresh.failure_details(ValueError('ISNA full date missing')))
        self.assertEqual(refresh.failure_details(ValueError('ISNA untrusted message')),'ValueError')

    def test_isna_gets_one_late_attempt_for_transient_transport_only(self):
        from unittest.mock import Mock,patch
        import public_sources as src
        import time
        from urllib.error import HTTPError
        source = next(s for s in src.SOURCES if s['id']=='isna')
        stamp=datetime(2026,12,23,tzinfo=timezone.utc)
        for failure, retry in [(TimeoutError(),True), (ValueError('malformed'),False),
                               (HTTPError(source['url'],403,'denied',{},None),False)]:
            reader=Mock(side_effect=[failure,['current']])
            with patch.object(src.time,'sleep'):
                get=src.collect_direct([source],stamp,reader,time.monotonic()+20)
                if retry:
                    self.assertEqual(get('isna',stamp),['current'])
                else:
                    with self.assertRaises(type(failure)): get('isna',stamp)
            self.assertEqual(reader.call_count,1+int(retry))

    def test_withdrawn_or_restricted_details_supersede_earlier_cards_and_snapshots(self):
        from datetime import timedelta
        from public_sources import SOURCES
        from refresh import build_catalog
        source = next(s for s in SOURCES if s['id'] == 'isna')
        now = datetime(2026,12,23,tzinfo=timezone.utc)
        card = ('{buttons:"More Details",buttonsUrl:"education-forum",image:"/images/one.webp",'
                'alt:"Education Forum",list:["Venue: Test Center","Address: 1 Main St. Irvine, CA 92626","Date: Jan 15, 2027"]}')
        def fetch(cards):
            return lambda _, stamp: parse_isna('UpcomingEventsList:['+cards+']},next=1',stamp)
        old = build_catalog([source],fetch(card),[],now)
        self.assertEqual(len(old['events']),1)
        for text in ('Status: Cancelled','Postponed','Rescheduled','Members only','Invite-only','Private'):
            with self.subTest(text=text):
                notice = card.replace(']}',',"'+text+'"]}')
                self.assertEqual(fetch(card.replace('Education Forum',text+' - Education Forum'))('',now),[])
                self.assertEqual(fetch(notice.replace('Date: Jan 15, 2027','TBD'))('',now),[])
                current = build_catalog([source],fetch(card+','+notice),[old],now+timedelta(hours=1))
                self.assertEqual(current['sources'][0]['status'],'ok')
                self.assertEqual(current['events'],[])
                outage = build_catalog([source],fetch(''),[old,current],now+timedelta(hours=2))
                self.assertEqual(outage['sources'][0]['status'],'error')
                self.assertEqual(outage['events'],[])

                unaffected = card.replace('education-forum','another-forum').replace('Education Forum','Other forum')
                baseline = build_catalog([source],fetch(card+','+unaffected),[],now)
                broken = unaffected.replace('Date: Jan 15, 2027','Date: TBD')
                partial = build_catalog([source],fetch(broken+','+notice),[baseline],now+timedelta(hours=1))
                self.assertEqual(partial['sources'][0]['status'],'error')
                later = build_catalog([source],fetch(''),[baseline,partial],now+timedelta(hours=2))
                for snapshot in (partial,later):
                    self.assertEqual([(r['title'],r['checked']) for r in snapshot['events']],
                                     [('Other forum',now.isoformat())])
