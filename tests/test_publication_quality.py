import unittest
from datetime import datetime, timezone
from test_community import program, page
import community_sources as programs
import mosque_affiliations as affiliations
import refresh

NOW = datetime(2026, 12, 31, 10, tzinfo=timezone.utc)
SOURCE = dict(programs.SOURCES[1], state='NJ', tz='America/New_York')
DATES = {'event-2efskc':'2027-01-03T18:30:00Z', 'event-gpju10':'2027-01-02T17:00:00Z',
         'event-b7hhwt':'2027-01-06T15:30:00Z'}


def fixture(slug='event-2efskc'):
    title, rule = next((t,r) for t,r in programs.PROGRAMS.items() if r['slug']==slug)
    node = program(title)
    node['props']['schedule'][0]['dates'] = [dict(dt=DATES[slug], duration=rule['duration'])]
    return node, programs.BASE+'/event/'+slug


def occurrence(slug='event-2efskc'):
    node, url = fixture(slug)
    return programs.parse_program(page(dict(node=node)),url,NOW)[0]


def published(slug='event-2efskc'):
    row = refresh.normalize(occurrence(slug),SOURCE,NOW.isoformat())
    catalog = dict(events=[row])
    affiliations.apply(catalog,NOW)
    return catalog['events'][0]


class CommunityIdentity(unittest.TestCase):
    def test_fresh_and_saved_cards_use_individual_organizer(self):
        for slug,owner,label in [('event-2efskc','mcmc','MCMC · Piscataway'),
                                 ('event-gpju10','mcnj','MCNJ · Fords'),
                                 ('event-b7hhwt','mcmc','MCMC')]:
            with self.subTest(slug=slug):
                row=published(slug)
                self.assertEqual((row['organizer_id'],row['organizer']),(owner,label))
                saved=dict(row,organizer='MCMC and MCNJ · reviewed UmmahX programs')
                restored=refresh.normalize(saved,SOURCE,saved['checked'])
                for key in ('id','url','time','venue','organizer','expires_at'):
                    self.assertEqual(row[key],restored[key])
    def test_swapped_host_or_program_or_place_is_held(self):
        e=occurrence()
        other=occurrence('event-gpju10')
        for key in ('url','city','venue','coords','title','time'):
            with self.subTest(key=key):
                self.assertIsNone(refresh.normalize({**e,key:other[key]},SOURCE,NOW.isoformat()))
        for change in [dict(url='https://ummahx.org/event/'),dict(url='https://other.org/event/event-2efskc'),
                       dict(tz='America/Chicago'),dict(organizer_id='mcnj'),dict(kind='online')]:
            with self.subTest(change=change):
                self.assertIsNone(refresh.normalize({**e,**change},SOURCE,NOW.isoformat()))
    def test_conflicting_or_relocated_community_venue_stays_out(self):
        for slug, notice in [('event-2efskc','Now at MCNJ, 15 South 2nd Street, Fords'),
                             ('event-gpju10','1000 Hoes Ln E, Piscataway'),
                             ('event-gpju10','New location: 125 Example Road'),
                             ('event-2efskc','Now online only'),
                             ('event-2efskc','Time changed to 3:00 PM'),
                             ('event-2efskc','Starts 4:45 PM'),
                             ('event-gpju10','Venue: 317 Example Ave, Iselin, NJ.'),
                             ('event-b7hhwt','In person only. No online attendance.')]:
            node, url = fixture(slug)
            node['body'] += ' ' + notice
            with self.subTest(slug=slug,notice=notice), self.assertRaises(ValueError):
                programs.parse_program(page(dict(node=node)),url,NOW)

    def test_other_program_outage_never_restores_an_explicit_conflict(self):
        rows = [published(), published('event-gpju10')]
        original = dict(version=2, events=rows, sources=[dict(SOURCE,last_success=NOW.isoformat())])
        later = NOW.replace(hour=12)
        def read(url):
            if url in {programs.BASE + path for path in programs.DISCOVERY_PAGES}:
                return page(dict(events=[]))
            if url.endswith('gpju10'):
                raise TimeoutError()
            node, _ = fixture()
            if url.endswith('2efskc'):
                node['body'] += ' New location: MCNJ, 15 South 2nd Street, Fords'
            else:
                node['status'] = 'cancelled'
            return page(dict(node=node))
        result = refresh.build_catalog([SOURCE],lambda key,now:programs.discover_programs(now, read),
                                       [original], later)
        self.assertEqual(result['sources'][0]['status'],'partial')
        self.assertEqual([e['id'] for e in result['events']], [rows[1]['id']])
        for key in ('checked','verified_at','expires_at'):
            self.assertEqual(result['events'][0][key], rows[1][key])

    def test_occurrence_withdrawn_or_conflicting_live_address(self):
        node,url=fixture()
        node['props']['schedule'][0]['dates'][0]['status']='cancelled'
        self.assertEqual(programs.parse_program(page(dict(node=node)), url, NOW),[])
        for change in [dict(formatted_address='317 Example Ave, Iselin NJ, 08830'),
                       dict(lat=40.5298305, lng=-74.3151899),
                       dict(display_label='Muslim Community of New Jersey Masjid')]:
            node,url=fixture()
            node['address']={**node.get('address',{}),**change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                programs.parse_program(page(dict(node=node)),url,NOW)

    def test_withdrawn_sessions_cannot_return_after_a_second_outage(self):
        from http.client import IncompleteRead
        rows = [published(),published('event-gpju10')]
        old = dict(version=2,generated_at=NOW.isoformat(),events=rows,
                   sources=[dict(SOURCE,last_success=NOW.isoformat())])
        def outage(*args):
            raise IncompleteRead(b'')
        for empty in (False, True):
            def read(url):
                if url in {programs.BASE + path for path in programs.DISCOVERY_PAGES}:
                    return page(dict(events=[]))
                if url.endswith('gpju10') and not empty or url.endswith('b7hhwt'):
                    return outage()
                node,_ = fixture()
                node['status']='cancelled'
                return page(dict(node=node))
            withdrawn = refresh.build_catalog([SOURCE],lambda key,now:programs.discover_programs(now,read),
                                              [old],NOW.replace(hour=12))
            self.assertEqual(withdrawn['sources'][0]['status'],'partial')
            self.assertEqual(withdrawn['sources'][0]['last_success'],NOW.isoformat())
            for baselines in ([old,withdrawn],[withdrawn,old]):
                result=refresh.build_catalog([SOURCE],outage,baselines,NOW.replace(hour=13))
                self.assertEqual([e['id'] for e in result['events']], [] if empty else [rows[1]['id']])

    def test_zoom_may_repeat_the_matching_organizer_address_but_never_publishes_it(self):
        node,url=fixture('event-b7hhwt')
        node['address']=fixture()[0]['address']
        row,=programs.parse_program(page(dict(node=node)),url,NOW)
        self.assertEqual((row['kind'],row['city'],row['state'],row['coords']),('online','','',None))
        node['address']=fixture('event-gpju10')[0]['address']
        with self.assertRaises(ValueError):
            programs.parse_program(page(dict(node=node)),url,NOW)

    def test_changed_meeting_format_cannot_inherit_physical_address(self):
        node,url=fixture()
        node['props']['presence']='online'
        with self.assertRaises(ValueError):
            programs.parse_program(page(dict(node=node)),url,NOW)


class Quality(unittest.TestCase):
    def setUp(self):
        self.good = published()
        self.school = dict(self.good, source_id='daily-discovery', id='daily-discovery:1',
                           organizer='ICPC Clifton', organizer_id='example', state='NJ', city='Clifton',
                           venue='259 Pershing Road', coords=[40.8597,-74.17018], title='Test program',
                           time='8:00 PM – 9:30 PM', source_url='https://icpcnj.org/',
                           url='https://icpcnj.org/events/test', evidence_url='https://icpcnj.org/events/test')

    def screen(self,*rows, cancel=None):
        sources=[dict(SOURCE,status='ok'), dict(id='daily-discovery',url='https://example.org/',status='ok')]
        catalog=dict(sources=sources,events=list(rows),generated_at=NOW.isoformat(),
                     cancellations=[dict(key=cancel)] if cancel else [])
        refresh.check_publication(catalog)
        return catalog

    def test_bad_rows_do_not_block_an_unrelated_event(self):
        for change in [dict(organizer='Masjid Younis'),dict(city='Paterson'),
                       dict(state='NY'),dict(coords=[0,0]),dict(coords=[40.91756,-74.13988]),
                       dict(status='postponed'),dict(status='cancelled'),dict(time='25:70 PM'),dict(time='14 PM'),
                       dict(kind='jummah',start='2027-01-01',end='2027-01-01',validUntil='2026-12-31'),
                       dict(venue='259 Pershing Road, Clifton, NJ',coords=[40.91756,-74.13988],
                            organizer='Islamic Center of Passaic County (ICPC)'),
                       dict(time='8:00 PM EST (PST)'),dict(tz='America/Chicago'),
                       dict(start='2027-02-29'),dict(end='2026-12-02'),dict(url='https://127.0.0.1/x'),
                       dict(url='https://script.google.com/a'),dict(url='https://example.org/path?token=x'),
                       dict(expires_at=NOW.isoformat()),dict(expires_at='2027-05-10T12:00:00Z'),
                       dict(verified_at='2027-01-03T12:00:00Z')]:
            with self.subTest(change=change):
                catalog=self.screen(self.good,dict(self.school,**change))
                self.assertEqual(catalog['events'],[self.good])
                self.assertEqual([s['event_count'] for s in catalog['sources']],[1,0])
                self.assertEqual([s['status'] for s in catalog['sources']],['ok','partial'])

    def test_explicit_cancellation_still_wins(self):
        marker=refresh.cancellation_key(self.school,{})
        self.assertTrue(marker)
        self.assertEqual(self.screen(self.school,cancel=marker)['events'],[])

    def test_exact_duplicate_collapses_conflicting_ids_are_held(self):
        a=self.school
        self.assertEqual(self.screen(a,dict(a,id='alternate'))['events'],[a])
        self.assertEqual(self.screen(a,dict(a,time='9:30 PM'))['events'],[])
        self.assertEqual(self.screen(a,dict(a,venue='10 Park Road',id='b',organizer='Islamic Center of Passaic County (ICPC)'))['events'],[])
        tomorrow=dict(a,id='tomorrow',start='2027-01-04',end='2027-01-04',expires_at='2027-01-05T05:00:00Z')
        self.assertEqual(self.screen(a,tomorrow)['events'],[a,tomorrow])

    def test_online_needs_online_venue_and_no_physical_facts(self):
        a=published('event-b7hhwt')
        self.assertEqual(self.screen(a)['events'],[a])
        for change in [dict(city='Fords'),dict(coords=self.good['coords']),dict(venue='Register online'),
                       dict(venue='Room 4'),dict(organizer_id='mcnj')]:
            with self.subTest(change=change):
                self.assertEqual(self.screen(dict(a,**change))['events'],[])

    def test_explicit_cancellation_survives_mixed_attendance_metadata(self):
        import cloud_discovery as cloud
        import json
        record = {'@type':'Event','name':'Test lecture','startDate':'2027-01-05T16:00:00-05:00',
                  'location':{'@type':'VirtualLocation'},'eventStatus':'https://schema.org/EventCancelled',
                  'eventAttendanceMode':'https://schema.org/MixedEventAttendanceMode'}
        body = '<script type="application/ld+json">' + json.dumps(record) + '</script>'
        self.assertEqual(cloud.event_objects(body,{'official_host':'example.org'}),[record])

    def test_virtual_metadata_with_explicit_physical_attendance_cannot_publish(self):
        import cloud_discovery as cloud
        import json
        for change in [dict(eventAttendanceMode='https://schema.org/OfflineEventAttendanceMode'),
                       dict(description='In person only. Register online.'),
                       dict(location={'@type':'VirtualLocation','address':'1 Main St'})]:
            obj={'@type':'Event','name':'Test lecture','startDate':'2027-01-05T16:00:00-05:00',
                 'location':{'@type':'VirtualLocation'}, **change}
            body='<script type="application/ld+json">'+json.dumps(obj)+'</script>'
            with self.subTest(change=change):
                self.assertEqual(cloud.event_objects(body,{'official_host':'example.org'}),[])
