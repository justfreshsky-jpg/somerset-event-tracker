"""Offline, synthetic announcements from an approved organizer."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import catalog_export
import cloud_collect as collector
import cloud_discovery as cloud
import discovery
import event_formats as formats
import refresh
from test_announcement_extraction import HOME, INDEX, PROFILE, EVENT, page
from test_discovery import rows, EVENT as FACT, NOW

TODAY = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
DETAIL = HOME+'event/0'
LONG = '<html><body>Community programs and announcements for the whole community.'
ICS = HOME+'calendar.ics'


def calendar_entry(name, status='CONFIRMED', date='20261229', extra=''):
    return (f'BEGIN:VEVENT\r\nSUMMARY:{name}\r\nDTSTART:{date}T190000Z\r\n'
            f'LOCATION:12 Main St, Edison, NJ\r\nSTATUS:{status}\r\n{extra}END:VEVENT\r\n')


def calendar(*events):
    return 'BEGIN:VCALENDAR\r\n' + ''.join(events) + 'END:VCALENDAR\r\n'


class NationwideYield(unittest.TestCase):
    def scan(self, links, *, unavailable=None, when=TODAY):
        calls = []
        def read(request, **kwargs):
            url = request.full_url
            calls.append(url)
            if url == unavailable:
                raise HTTPError(url, 410, 'Removed', {}, None)
            body = ('User-agent: *\nAllow: /' if url.endswith('/robots.txt')
                    else LONG + (links if url == INDEX else '') + '</body></html>')
            response = MagicMock()
            response.geturl.return_value = url
            response.headers.get_content_charset.return_value = 'utf-8'
            response.read.side_effect = [body.encode(), b'']
            return response
        with patch.object(cloud, 'public_host'), patch.object(collector, 'build_opener') as opener, \
                patch.object(collector, 'datetime') as clock:
            clock.now.return_value = when
            opener.return_value.open.side_effect = read
            result = collector.validate_result(collector.collect([INDEX]))
        self.assertEqual(result['coverage'], {'required':1, 'successful':1})
        return [item['url'] for item in result['batch']['candidates']], calls

    def test_oversized_calendar_can_use_only_a_complete_linked_feed(self):
        from email.message import Message
        import io
        index = HOME+'calendar'
        ok = ('valid', 'redirected', 'export', 'metadata', 'slash', 'ics-slash')
        broken = ('duration', 'padding', 'component', 'feed-redirect', 'charset', 'chunked', 'lowercase', 'recurring', 'underflow', 'truncated', 'unrelated', 'mixed', 'nested', 'duplicate', 'unsupported', 'trailing')
        for case in (*ok, 'filtered-index', 'old-export', 'category', 'filtered', 'denied', 'huge-home', 'foreign', 'blocked-feed', 'timeout', *broken):
            calls = []
            alternate = {'ics-slash':ICS+'/', 'slash':index+'/?ical=1','redirected':index+'/2027.ics','category':HOME+'youth.ics', 'filtered':ICS+'?category=youth',
                         'export':index+'/export'}.get(case,ICS)
            def read(request, **kwargs):
                url = request.full_url
                calls.append(url)
                huge = b'x' * 2_000_001
                feed = 'https://other.example.org/p.ics' if case == 'foreign' else alternate
                if url.endswith('/robots.txt'):
                    body = b'User-agent: *\nDisallow: /calendar.ics' if case=='blocked-feed' else b'User-agent: *\nAllow: /'
                elif url == HOME:
                    link = (f'<link rel="alternate" type="text/calendar" href="{feed}">' if case == 'export'
                            else f'<a href="{feed}">Feed</a>')
                    body = huge if case=='huge-home' else (LONG+f'<a href="{index}">Calendar</a>'+link+'</body></html>').encode()
                elif url == index:
                    if case == 'filtered-index':
                        raise HTTPError(url,302,'Moved',{'Location':index+'?group=youth'},None)
                    if case in ('redirected','old-export'):
                        raise HTTPError(url,302,'Moved',{'Location':index+'/2027'},None)
                    if case=='denied':
                        raise HTTPError(url,403,'Denied',{},None)
                    body = huge
                elif url in (index+'/2027',index+'?group=youth'):
                    body = huge
                elif url == alternate:
                    if case == 'feed-redirect':
                        raise HTTPError(url,302,'Moved',{'Location':url+'/'},None)
                    if case == 'charset':
                        raise LookupError('Unknown charset')
                    if case == 'chunked':
                        raise collector.http.client.IncompleteRead(b'')
                    if case == 'timeout':
                        raise TimeoutError('Feed timeout')
                    body = calendar(calendar_entry('Workshop')).encode()
                    if case == 'duration':
                        body = calendar(calendar_entry('Retreat',extra='DURATION:P2D\r\n')).encode()
                    if case == 'padding':
                        body = b'\n'*1000 + body
                    if case == 'component':
                        body = body.replace(b'DTSTART:',b'BEGIN:X-DETAIL\nDTSTART:').replace(b'LOCATION:',b'END:X-DETAIL\nLOCATION:')
                    if case == 'metadata':
                        body = calendar(calendar_entry('One',extra='uid:ignored@example.org\r\n')).encode()
                    if case == 'lowercase':
                        body = calendar(calendar_entry('One'), calendar_entry('Two').lower()).encode()
                    if case == 'recurring':
                        body = calendar(calendar_entry('One',extra='rrule:FREQ=DAILY\r\n')).encode()
                    if case == 'underflow':
                        body = calendar(calendar_entry('One',extra='DTEND:00010101\r\n')).encode()
                    if case == 'mixed':
                        body = calendar(calendar_entry('One'), 'BEGIN:VEVENT\r\nSUMMARY:Two\r\n').encode()
                    if case == 'nested':
                        body = calendar(calendar_entry('One'),calendar(calendar_entry('Two'))).encode()
                    if case == 'duplicate':
                        body += body
                    if case == 'unsupported':
                        body = calendar(calendar_entry('One'),calendar_entry('Two',extra='RRULE:FREQ=DAILY\r\n')).encode()
                    if case == 'trailing':
                        body = body.replace(b'BEGIN:VCALENDAR',b'BEGIN:VCALENDAR-UNRELATED')
                    if case=='truncated':
                        body = body[:-10]
                    if case=='unrelated':
                        body = (LONG+'</body></html>').encode()
                elif url == ICS+'/':
                    body = calendar(calendar_entry('Different')).encode()
                else:
                    raise AssertionError()
                result = io.BytesIO(body)
                result.geturl = lambda: url
                result.headers = Message()
                return result
            with self.subTest(case=case), patch.object(cloud,'public_host'), patch.object(collector,'build_opener') as opener:
                opener.return_value.open.side_effect = read
                result = collector.collect([HOME])
                self.assertEqual(result['coverage']['successful'], int(case in ok))
                self.assertEqual(alternate in calls, case in (*ok, 'timeout', *broken))
                urls = [r['url'] for r in result['batch']['candidates']]
                self.assertEqual(urls, [HOME,alternate] if case in ok else [HOME])
                if case in ok:
                    self.assertEqual(cloud.clean_url(urls[1]),alternate)
                if case != 'ics-slash':
                    self.assertNotIn(ICS+'/',calls)
                if case in ('old-export','filtered-index','category','filtered','foreign', 'huge-home', 'blocked-feed', 'timeout', *broken):
                    self.assertTrue(result['batch']['gaps'][0].startswith('size_limit:'))
                if case == 'denied':
                    self.assertTrue(result['batch']['gaps'][0].startswith('access_blocked:'))

    def test_seed_calendar_keeps_siblings_and_rotates_only_extras(self):
        links = ''.join(f'<a href="/event/{n}">Workshop</a>' for n in range(10))
        today, calls = self.scan(links)
        self.assertEqual(calls, [HOME+'robots.txt', INDEX, DETAIL])
        self.assertEqual(today[:2], [INDEX, DETAIL])
        self.assertEqual(len(set(today)), 7)
        tomorrow, _ = self.scan(links, when=TODAY.replace(day=17))
        self.assertEqual(today[:3], tomorrow[:3])
        self.assertNotEqual(today[3:], tomorrow[3:])
        recovered, calls = self.scan(links, unavailable=DETAIL)
        self.assertEqual(len(recovered), 7)
        self.assertNotIn(DETAIL, recovered)
        self.assertEqual(calls[-1], HOME+'event/1')

    def test_literal_feed_slashes_are_preserved(self):
        for path in ('schedule.ics/', 'schedule.ICS/', 'schedule.ics'):
            with self.subTest(path=path):
                self.assertEqual(collector.event_links(f'<a href="/{path}">Download</a>', HOME),[HOME+path])
        self.assertFalse(collector.calendar_feed(HOME+'schedule.ics/child'))
        self.assertFalse(collector.calendar_feed(HOME+'menu?label=schedule.ics'))

    def test_index_wins_over_forty_details_and_explicit_feed_survives(self):
        links = ''.join(f'<a href="/event/{n}">Workshop</a>' for n in range(48))
        links += ('<a href="/calendar">Calendar</a><a href="https://other.example.org/events">Outside</a>'
                  '<link type="text/calendar; charset=utf-8" href="/schedule/export">')
        leads = collector.event_links(links, HOME)
        self.assertEqual(len(leads), 40)
        self.assertIn(HOME+'calendar', leads)
        self.assertIn(HOME+'schedule/export', leads)
        self.assertTrue(all(url.startswith(HOME) for url in leads))
        aliases, _ = self.scan('<a href="https://www.example.org/programs/family">Program</a>')
        self.assertIn('https://www.example.org/programs/family', aliases)
        tenant = 'https://us.mohid.co/nj/edison/one/'
        self.assertFalse(collector.event_links('<a href="/nj/edison/two/events">Calendar</a>', tenant))
        with self.assertRaises(ValueError):
            cloud.checked_redirect(tenant, 'https://us.mohid.co/nj/edison/two/events')

    def test_bad_microdata_and_single_location_array(self):
        body = '<span itemprop></span><span itemscope itemtype></span>'
        body += page({'@type':'Organization','event':[dict(EVENT, location=[EVENT['location']])]})
        verified, = cloud.event_records(HOME, HOME, INDEX, body, PROFILE)
        self.assertEqual(verified['url'], HOME+'event/family')
        self.assertEqual(verified['venue'], '12 Main Street')
        multiple = page(dict(EVENT, location=[EVENT['location'], 'Other']))
        self.assertFalse(cloud.event_records(HOME, HOME, INDEX, multiple, PROFILE))

    def test_heading_cards_do_not_borrow_a_date_or_venue(self):
        body = ('<article><h3>Community Halaqah</h3><p>At the mosque on Tuesday, Dec. 29, 2026.</p></article>'
                '<article><h4>Youth Night</h4><p>At the mosque</p></article>'
                '<footer>December 30, 2026. 12 Main Street Edison NJ 08817</footer>')
        row, = formats.text_events(body, PROFILE)
        self.assertEqual((row['name'],row['startDate']), ('Community Halaqah','2026-12-29'))
        for altered in ('Wednesday, Dec. 29, 2026','Dec 29 to Dec 31, 2026','Dec 29, 2026 and Dec 30',
                        'Dec 29, 2026 postponed','Dec 29','Dec 29, 2026 every week'):
            self.assertFalse(formats.text_events(body.replace('Tuesday, Dec. 29, 2026', altered), PROFILE))
        self.assertFalse(formats.text_events(body.replace('At the mosque','At a hall'), PROFILE))
        self.assertFalse(formats.text_events(body.replace('12 Main Street','112 Main Street'), PROFILE))
        self.assertFalse(formats.text_events(body.replace('Halaqah','Halaqah Dec 30, 2026'), PROFILE))

    def test_independent_calendar_programs_keep_links_and_cancellation_boundaries(self):
        family = calendar_entry('Family workshop')
        youth = calendar_entry('Youth night')
        cancelled = calendar_entry('Community dinner','CANCELLED')
        body = calendar(family, youth, cancelled)
        def read(url):
            return body if url == ICS else 'Example Center'
        with patch.object(cloud, 'reviewed_identity', return_value=PROFILE):
            leads = cloud.structured_candidates({'source_url':HOME, 'url':ICS}, read, TODAY)
            self.assertEqual(len(leads), 3)
            verified = [cloud.verify(row, TODAY, read)[0] for row in leads[:2]]
            with self.assertRaises(ValueError):
                cloud.verify(leads[2], TODAY, read)
            with patch.object(cloud, 'REPORT', {}):
                published = refresh.build_catalog([discovery.SOURCE], lambda *_: verified, [], TODAY)
            self.assertEqual({e['title'] for e in published['events']}, {'Family workshop','Youth night'})
            self.assertTrue(all(e['url'] == ICS for e in published['events']))
            for invalid in (calendar(family, calendar_entry('Family workshop','CANCELLED')),
                            calendar('METHOD:CANCEL\r\n',family),
                            calendar(family,'X-WR-CALDESC:Events postponed\r\n',youth),
                            calendar(calendar_entry('Family workshop', extra='DESCRIPTION:Cancelled\r\n'),youth),
                            body.replace('END:VCALENDAR','')):
                with self.assertRaises(ValueError):
                    cloud.verify(leads[0], TODAY, lambda url: invalid if url == ICS else 'Example Center')

    def test_cancelled_second_date_keeps_first_occurrence_of_same_program(self):
        body = calendar(calendar_entry('Class'), calendar_entry('Class','CANCELLED',date='20261230'))
        def read(url):
            return body if url == ICS else 'Example Center'
        with patch.object(cloud,'reviewed_identity',return_value=PROFILE):
            first,second = cloud.structured_candidates({'source_url':HOME,'url':ICS}, read, TODAY)
            self.assertEqual(cloud.verify(first,TODAY,read)[0]['start'],'2026-12-29')
            with self.assertRaises(ValueError):
                cloud.verify(second,TODAY,read)

    def test_same_named_online_events_from_separate_organizers(self):
        first = rows()[0]
        first.update(kind='online', state='', city='', venue='Online', coords=None)
        other = dict(first, organizer='Other Center', id='other',
                     url='https://other.example.org/live', source_url='https://other.example.org/',
                     identity_url='https://other.example.org/', evidence_url='https://other.example.org/live')
        with patch.object(cloud,'REPORT',{}):
            catalog = refresh.build_catalog([discovery.SOURCE], lambda *_: [first, other], [], NOW)
        self.assertEqual(len(catalog['events']), 2)

    def test_repeated_dates_use_only_their_own_venue(self):
        later = dict(EVENT, startDate='2026-12-30T14:00:00-05:00')
        body = page(EVENT, later)
        item = cloud.event_records(HOME, HOME, INDEX, body, PROFILE)[0]
        self.assertEqual(cloud.official_coordinates(body, item, PROFILE), PROFILE['coords'])
        self.assertIsNone(cloud.official_coordinates(body, dict(item, start='2026-12-31'), PROFILE))

    def test_challenge_cannot_prove_empty_or_renew_verification(self):
        lead = dict(source_url=HOME, url=INDEX)
        with patch.object(cloud,'reviewed_identity',return_value=PROFILE):
            with self.assertRaises(OSError):
                cloud.structured_candidates(lead, lambda _: LONG+'Verify you are human')
            with patch.object(cloud,'structured_candidates',side_effect=RecursionError()):
                self.assertEqual(cloud.expand_observation((lead,TODAY),TODAY), ([],1,{INDEX}))

    def test_unmapped_shard_and_nationwide_totals_survive_local_projection(self):
        a = dict(FACT, state='VA', city='Richmond', coords=None)
        with patch.object(cloud, 'REPORT', {}):
            full = refresh.build_catalog([discovery.SOURCE], lambda *_: rows([a]), [], NOW)
        full['events'][0]['organizer_id'] = 'fixture'
        full.update(state_directory=[], discovery={'checked_at':NOW.isoformat(), 'accepted':1})
        with patch('mosque_affiliations.REGISTRY', {'mosques':[PROFILE]}):
            refresh.coverage(full, [])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'events.json').write_text(json.dumps(full))
            index = catalog_export.export(root)
            main = json.loads((root/'events.json').read_text())
            self.assertEqual(main['events'], [])
            self.assertEqual(main['discovery']['published'], 0)
            counts = main['coverage']['nationwide']
            self.assertEqual((counts['dated_listings'], counts['distinct_programs'], counts['discovery_listings'],
                              counts['mosques_with_listings'], counts['without_coordinates']), (1,1,1,1,1))
            state, = index['states']
            self.assertIsNone(state['bounds'])
            data = (root / state['url']).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), state['sha256'])
            self.assertEqual(json.loads(data)['events'], full['events'])
