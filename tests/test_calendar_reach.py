"""No external requests. One approved fixture and separate announcement formats."""
import json
import unittest
from datetime import timedelta
from unittest.mock import patch

import cloud_collect as collector
import cloud_discovery as cloud
import event_formats as formats
from test_discovery import NOW, EVENT, rows

HOME = 'https://example.org/'
PAGE = HOME + 'community-calendar'
PROFILE = dict(id='east', name='Example Center', city='Edison', state='NJ',
               tz='America/New_York', official_host='example.org', source_ids=[],
               coords=[40.5, -74.5], address='12 Main Street, Edison, NJ 08817, US',
               _directory_profile=True)


def checked(body):
    with patch.object(cloud, 'reviewed_identity', return_value=PROFILE):
        fetch = lambda u: 'Example Center' if u == HOME else body
        discovered = cloud.structured_candidates(dict(source_url=HOME, url=PAGE), fetch)
        events = []
        for c in discovered:
            try:
                events.extend(cloud.verify(c, NOW, fetch))
            except ValueError:
                pass  # The live reader holds rejected candidates.
        return events


class CalendarReach(unittest.TestCase):
    def test_full_quarter_keeps_expiry(self):
        for offset, expected in [(89, 1), (90, 0)]:
            day = (NOW + timedelta(days=offset)).date().isoformat()
            result = rows([dict(EVENT, start=day, end=day)])
            self.assertEqual(len(result), expected)
            if result:
                self.assertEqual(result[0]['expires_at'], (NOW + timedelta(days=7, hours=-2)).isoformat())

    def test_calendar_graph_local_references_and_exact_zip(self):
        def body(**changes):
            addr = dict(streetAddress='12 Main St', postalCode='08817', **changes)
            graph = [{'@type':'Event', 'name':'Youth Night', 'startDate':'2026-12-05',
                      'location':{'@id':'#hall'}},
                     {'@type':'Place', '@id':'#hall', 'address':addr}]
            return '<script type="application/ld+json">'+json.dumps({'@graph':graph})+'</script>'
        self.assertEqual([r['city'] for r in checked(body())], ['Edison'])
        for bad in [body().replace('08817','08815'), body(addressRegion='MD'),
                    body(addressLocality='Elsewhere'), body().replace('12 Main','112 Main'),
                    body().replace('"#hall"', '"https://other.org/hall"'),
                    body().replace('}]}</script>', '},{"@id":"#hall","name":"Hall"}]}</script>')]:
            self.assertEqual(checked(bad), [])

    def test_advertised_address_and_ordinal_date_in_one_card(self):
        body = ('<article><h3>Quran Study Circle</h3><p>Saturday, Dec 5th, 2026</p>'
                '<p>Location: 12 Main St, Edison, NJ 08817</p></article>')
        self.assertEqual([r['start'] for r in checked(body)], ['2026-12-05'])
        for a,b in [('5th','5st'),('Saturday','Sunday'),('Dec','Cancelled Dec'),
                    ('2026','2026 or Jan 9, 2027'), ('2026','2026 – 7'),('12 Main','112 Main'),
                    ('08817','08815'),('Location:', '</article><footer>Location:'),
                    ('Location:', 'Not at this location:'), ('Location:', 'Online only. Location:')]:
            self.assertEqual(checked(body.replace(a,b)), [], (a,b))

    def test_accessible_flyer_and_same_site_embed(self):
        card = '<img alt="Youth Workshop | December 5, 2026 | 12 Main Street, Edison, NJ 08817">'
        self.assertEqual([r['title'] for r in checked(card)], ['Youth Workshop'])
        self.assertFalse(checked(card.replace('Workshop','Workshop cancelled')))
        self.assertFalse(checked(card.replace('08817','08818')))
        self.assertFalse(checked('<p>Postponed</p>' + card))
        self.assertFalse(checked(card.replace('Youth', 'private@example.org Youth')))
        links = ('<iframe src="/community-calendar"></iframe><a href="/gather">Upcoming Events</a>'
                 '<iframe src="https://other.org/events"></iframe><a href="/files/lecture.pdf">Lecture</a>'
                 '<a href="/uploads/annual-report.pdf">Report</a><img src="/a.jpg">')
        primary = '<a href="/events">Calendar</a><iframe src="/events"></iframe>'
        optional = set()
        self.assertEqual(collector.event_links(primary, HOME, optional=optional), [HOME+'events'])
        self.assertFalse(optional)
        unsafe = '<a href="/logout">Events</a><iframe src="/delete/events"></iframe>'
        self.assertEqual(collector.event_links(unsafe, HOME), [])
        self.assertEqual(set(collector.event_links(links, HOME)), {PAGE, HOME+'gather', HOME+'files/lecture.pdf'})


def pdf_fixture(lines):
    content = 'BT /F1 12 Tf 20 700 Td ' + ' '.join('('+line+') Tj 0 -18 Td' for line in lines) + ' ET'
    objects = ['<< /Type /Catalog /Pages 2 0 R >>',
               '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               f'<< /Length {len(content)} >>\nstream\n{content}\nendstream']
    raw = '%PDF-1.4\n'
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(raw))
        raw += f'{i} 0 obj\n{obj}\nendobj\n'
    start = len(raw)
    raw += 'xref\n0 6\n0000000000 65535 f \n'
    raw += ''.join(f'{offset:010d} 00000 n \n' for offset in offsets)
    return (raw + 'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + str(start) + '\n%%EOF\n').encode()


class DocumentTests(unittest.TestCase):
    def test_one_flyer_keeps_the_original_link_and_rejects_uncertain_text(self):
        import os
        if not os.environ.get('EVENT_PDF_LIB'):
            self.skipTest('Optional local PDF reader is absent')
        from unittest.mock import MagicMock
        path = HOME+'event/family-event.pdf'
        parent = 'Example Center <a href="/event/family-event.pdf">Family Night</a>'
        def read(lines, announcement=parent):
            cloud.read.cache_clear()
            response = MagicMock()
            response.read.return_value = pdf_fixture(lines)
            response.__enter__.return_value = response
            response.headers.get_content_type.return_value = 'application/pdf'
            response.headers.get_content_charset.return_value = None
            with patch.object(cloud, 'public_host'), patch.object(cloud, 'build_opener') as opener:
                opener.return_value.open.return_value = response
                doc = cloud.read(path)
            with patch.object(cloud, 'reviewed_identity', return_value=PROFILE):
                fetch = lambda u: announcement if u == HOME else doc
                return [r for item in cloud.structured_candidates(dict(source_url=HOME,url=path),fetch)
                        for r in cloud.verify(item, NOW, fetch)]
        self.addCleanup(cloud.read.cache_clear)
        lines = ['Family Night', 'December 5, 2026', 'Location: 12 Main Street, Edison, NJ 08817']
        self.assertEqual([r['url'] for r in read(lines)], [path])
        for bad in [parent.replace('Family Night', 'Cancelled'), 'Postponed ' + parent, 'Example Center']:
            with self.assertRaises(ValueError):
                read(lines, bad)
        for change in [lines + ['Postponed'], lines+['Other event January 3, 2027'], [], ['private@example.org'] + lines]:
            with self.assertRaises(OSError):
                read(change)

    def test_pdf_redirects_cannot_bypass_parent_status(self):
        pdf = HOME+'youth-event.pdf'
        page = HOME+'events/youth'
        self.addCleanup(cloud.read_page.cache_clear)
        for src, dest in [(page,pdf), (pdf,page), (pdf,HOME+'old-event.pdf')]:
            cloud.read_page.cache_clear()
            with patch.object(cloud,'read_robots') as policy, patch.object(
                    cloud,'read', side_effect=[cloud.OrganizerRedirect(dest), 'unexpected']) as fetch:
                policy.return_value.can_fetch.return_value = True
                with self.assertRaisesRegex(ValueError, 'Unexpected organizer redirect'):
                    cloud.read_page(src)
                fetch.assert_called_once_with(src)

    def test_public_pdf_without_reader_is_unavailable_not_empty(self):
        from unittest.mock import MagicMock
        import os
        self.addCleanup(cloud.read.cache_clear)
        mock = MagicMock()
        mock.__enter__.return_value = mock
        mock.read.return_value = b'%PDF-1.4 invalid'
        mock.headers.get_content_type.return_value = 'application/pdf'
        mock.headers.get_content_charset.return_value = None
        with patch.dict(os.environ, {'EVENT_PDF_LIB':''}), patch.object(cloud,'public_host'), \
                patch.object(cloud,'build_opener') as opener:
            opener.return_value.open.return_value = mock
            with self.assertRaises(OSError) as failure:
                cloud.read(HOME + 'workshop.pdf')
            self.assertFalse(cloud.website_outage(failure.exception))

    def test_reader_timeout_and_missing_install_are_not_organizer_outages(self):
        import flyer_pdf
        import os
        from subprocess import TimeoutExpired, CalledProcessError
        with patch.dict(os.environ, {'EVENT_PDF_LIB':'/fixture'}):
            for error in [TimeoutExpired('reader',4), CalledProcessError(1,'reader')]:
                with patch.object(flyer_pdf.subprocess,'run',side_effect=error), self.assertRaises(OSError) as failure:
                    flyer_pdf.document(b'%PDF-1.4')
                self.assertFalse(cloud.website_outage(failure.exception))


class DiscoveryQuality(unittest.TestCase):
    def test_same_host_sequential_distinct_hosts_parallel_order_unchanged(self):
        from threading import Lock, Barrier
        barrier, lock, active = Barrier(2, timeout=2), Lock(), set()
        def job(item):
            host, n = item
            with lock:
                self.assertNotIn(host, active)
                active.add(host)
            if n == 1:
                barrier.wait()
            with lock:
                active.remove(host)
            return n
        values = [('a', 1), ('a', 2), ('b', 1), ('b', 3)]
        self.assertEqual(cloud.site_map(values, lambda v: v[0], job), [1, 2, 1, 3])

    def test_remember_calendar_only_for_current_approved_successful_source(self):
        import discovery_state as cache
        from tempfile import TemporaryDirectory
        from pathlib import Path
        url = HOME+'events'
        with TemporaryDirectory() as folder:
            path = Path(folder)/'retry.json'
            cache.save([], path, calendars=[(HOME, url, NOW.isoformat())])
            self.assertEqual(cache.load(path), [])
            saved = cache.calendars(NOW, path)
            self.assertEqual(len(saved), 1)
            self.assertFalse(cache.calendars(NOW + timedelta(days=8), path))
            original = [({'source_url':HOME, 'url':HOME}, NOW)]
            with patch.object(cloud, 'reviewed_identity', return_value=PROFILE), \
                 patch.object(cloud, 'SKIPPED_MOSQUE_SOURCES',set()), patch.object(cloud,'FAILED_SCAN_KEYS',set()):
                check = lambda s: [item['url'] for item,_ in cloud.calendar_revisits(original,s,NOW,{HOME})]
                self.assertEqual(check(saved), [url])
                self.assertFalse(list(cloud.calendar_revisits(original,saved,NOW,set())))
                self.assertEqual(check([(HOME,PAGE,NOW.isoformat())]), [PAGE])
                self.assertEqual(check([(HOME,'https://other.org/events',NOW.isoformat())]), [])
                self.assertEqual(check([(HOME,HOME+'contact',NOW.isoformat())]), [])
                cloud.SKIPPED_MOSQUE_SOURCES.add(HOME)
                self.assertEqual(check(saved), [])
                cloud.SKIPPED_MOSQUE_SOURCES.clear()
                with patch.object(cloud, 'reviewed_identity',return_value=None):
                    self.assertEqual(check(saved), [])

    def test_actual_checked_sources_are_distinct_from_combined_roles(self):
        batch = {'candidates':[{'source_url': HOME,'url': HOME}, {'source_url': HOME,'url': PAGE}],
                 'gaps': ['mosque_skip_timeout:0123456789012345']}
        counts = cloud.source_counts(batch, {'required': 8, 'successful': 7})
        self.assertEqual(counts, {'expected':4,'successful':3,'failed':1})
        self.assertNotIn('example.org', str(counts))

    def test_deeper_rotation_keeps_primary_and_global_limits(self):
        def scan(url, deadline, defer):
            rows = [dict(source_url=url, url=url+str(i)) for i in range(15)]
            defer(lambda: rows[3:])
            return rows[:3]
        with patch.object(collector, 'scan', scan):
            urls = [f'https://fixture-{i}.org/' for i in range(50)]
            leads = collector.collect(urls, scan)['batch']['candidates']
            self.assertEqual([i['source_url'] for i in leads[:150]], urls*3)
            self.assertEqual(len(leads), 350)
            self.assertTrue(all(int(i['url'].rsplit('/',1)[1]) < 7 for i in leads))

    def test_failure_reasons_are_aggregate_and_denials_are_separate(self):
        from urllib.error import HTTPError
        scope = cloud.DailyDeferrals(NOW, [], None)
        for i, error in enumerate([TimeoutError(), HTTPError(PAGE, 429,'secret',{},None),
                                   ValueError('Organizer disallows automated access')]):
            scope.unavailable(dict(source_url=HOME,url=PAGE+str(i)), error)
        self.assertEqual(dict(getattr(scope, 'breakdown', {})), {'timeout':1, 'rate_limited':1, 'access_blocked':1})

    def test_current_mosques_separate_from_retained_schedules(self):
        import refresh
        current = dict(EVENT, source_id='daily-discovery', checked=NOW.isoformat(), organizer_id='east')
        held = dict(current, organizer_id='south', checked=(NOW-timedelta(days=1)).isoformat())
        prayers = dict(current, organizer_id='north', kind='jummah')
        old = {'version':2,'events':[held,current], 'generated_at':held['checked']}
        full = dict(state_directory=[], generated_at=NOW.isoformat(), sources=[],
                    events=[held,current,prayers,dict(current,start='2026-12-11')])
        with patch('mosque_affiliations.REGISTRY', {'mosques':[PROFILE,dict(id='south'),dict(id='north')]}):
            refresh.coverage(full, [old])
        summary = full['coverage']['nationwide']
        self.assertEqual(summary.get('mosques_with_fresh_events'), 1)
        self.assertEqual(summary.get('new_dated_events_since_previous_build'), 1)
