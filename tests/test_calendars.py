import json
import unittest
from datetime import datetime, timezone
from urllib.error import HTTPError

from calendar_sources import parse_mcgp, parse_cair, fetch_calendar, MCGP_SITEMAP, mcgp_event_urls

NOW = datetime(2026, 11, 29, 18, tzinfo=timezone.utc)


def calendar(items):
    return '<script type="application/json" id="wix-warmup-data">' + json.dumps({'public': {'events': items, 'hasMore': False}}) + '</script>'


def item(title='Public program', **updates):
    row = {'title': title, 'slug': 'public-program', 'status': 0,
           'location': {'name': '2030 Old Trenton Road, Princeton Junction, NJ'},
           'scheduling': {'config': {'startDate': '2026-12-02T01:00:00Z', 'endDate': '2026-12-02T02:00:00Z', 'timeZoneId': 'America/New_York'}},
           'members': ['NEVER_IMPORT'], 'userId': 'NEVER_IMPORT'}
    row.update(updates)
    return row


class Calendars(unittest.TestCase):
    def test_full_calendar_detail_capacity_is_reachable_at_one_request_per_second(self):
        from unittest.mock import patch
        urls = ['https://www.themuslimcenter.org/event-details/p' + str(i) for i in range(300)]
        clock = [0.]
        visits = []
        def sleep(seconds):
            clock[0] += seconds
        def read(url):
            if url == MCGP_SITEMAP:
                return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(
                    '<url><loc>' + u + '</loc></url>' for u in urls) + '</urlset>'
            if url in urls:
                visits.append(clock[0])
                clock[0] += 0.25
                raise HTTPError(url, 410, 'removed', {}, None)
            return calendar([])
        with patch('calendar_sources.time.sleep', sleep), patch('calendar_sources.time.monotonic', lambda:clock[0]):
            self.assertEqual(fetch_calendar('mcgp-events', NOW, read), [])
        self.assertEqual(visits, list(range(1,301)))

    def test_larger_sitemap_counts_only_unresolved_details_and_preserves_progress(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from calendar_sources import fetch_mcgp
        base = 'https://www.themuslimcenter.org/event-details/'
        slugs = ['p%03d' % n for n in range(301)]
        visits = []
        def read(url):
            if url.endswith('/event-list'):
                return calendar([])
            if url == MCGP_SITEMAP:
                return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(
                    '<url><loc>' + base + slug + '</loc><lastmod>2026-11-01</lastmod></url>'
                    for slug in slugs) + '</urlset>'
            visits.append(url)
            slug = url.rsplit('/', 1)[-1]
            event = item(slug=slug)
            if slug != 'p300':
                event['scheduling']['config'].update(startDate='2026-11-10T12:00:00Z',
                                                     endDate='2026-11-10T13:00:00Z')
            return calendar([event])
        with TemporaryDirectory() as folder, patch('calendar_sources.time.sleep'):
            history = Path(folder) / 'expired.json'
            with self.assertRaises(ValueError):
                fetch_mcgp(NOW, read, history)
            self.assertEqual(len(visits), 300)
            visits.clear()
            self.assertEqual([e['url'] for e in fetch_mcgp(NOW, read, history)], [base + 'p300'])
            self.assertEqual(visits, [base + 'p300'])
            slugs.extend('extra%d' % n for n in range(100))
            with self.assertRaises(ValueError):
                fetch_mcgp(NOW, read, history)
            self.assertEqual(visits, [base + 'p300'])

    def test_current_list_already_accounts_for_sitemap_tail(self):
        from unittest.mock import patch
        base = 'https://www.themuslimcenter.org/event-details/'
        def read(url):
            if url.endswith('/event-list'):
                return calendar([item(slug='p300')])
            if url == MCGP_SITEMAP:
                return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(
                    '<url><loc>' + base + 'p%d</loc></url>' % i for i in range(301)) + '</urlset>'
            self.assertNotEqual(url, base + 'p300')
            raise HTTPError(url, 410, 'removed', {}, None)
        with patch('calendar_sources.time.sleep'):
            self.assertEqual([e['url'] for e in fetch_calendar('mcgp-events', NOW, read)], [base+'p300'])

    def test_slow_detail_gets_one_late_attempt_without_losing_other_pages(self):
        import public_sources
        from unittest.mock import patch, MagicMock
        base = 'https://www.themuslimcenter.org/event-details/'
        def read(url):
            if url.endswith('/event-list'):
                return calendar([])
            if url == MCGP_SITEMAP:
                return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(
                    '<url><loc>' + base + slug + '</loc></url>' for slug in ('a','b','c')) + '</urlset>'
            return public_sources._read(url)
        def request(req, timeout):
            slug = req.full_url.rsplit('/', 1)[-1]
            visits.append(slug)
            if slug == 'a' and (persistent or 'c' not in visits):
                raise TimeoutError('slow')
            response = MagicMock()
            response.__enter__.return_value = response
            response.geturl.return_value = req.full_url
            response.headers.get_content_charset.return_value = 'utf-8'
            response.read.return_value = calendar([item(title=slug,slug=slug)]).encode()
            return response
        for persistent in (False, True):
            visits = []
            with patch('calendar_sources.time.sleep'), patch.object(public_sources, 'build_opener') as opener:
                opener.return_value.open.side_effect = request
                if persistent:
                    with self.assertRaises(TimeoutError):
                        fetch_calendar('mcgp-events', NOW, read)
                else:
                    rows = fetch_calendar('mcgp-events', NOW, read)
                    self.assertEqual({r['url'] for r in rows}, {base+s for s in 'abc'})
                self.assertEqual(visits, ['a','b','c','a'])

    def test_retry_rechecks_only_the_exact_truncated_page_and_never_a_late_result(self):
        import calendar_sources as c
        from unittest.mock import patch
        base = 'https://www.themuslimcenter.org/event-details/public-program'
        refresh = base + '?refresh=2026-11-29'
        def read(url):
            if url.endswith('/event-list'):
                return calendar([])
            if url == MCGP_SITEMAP:
                return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>'+base+'</loc></url></urlset>'
            calls.append(url)
            if url == base:
                return '<div id="wix-viewer-model"><style data-href="https://static.parastorage.com/services/cut'
            if len(calls) == 2:
                raise c.DetailTimeout(url)
            clock[0] += delay
            return calendar([item()])
        for delay in (0,361):
            clock, calls = [0], []
            with patch('calendar_sources.time.sleep'), patch('calendar_sources.time.monotonic',lambda:clock[0]):
                if delay:
                    with self.assertRaises(c.DetailDeadline):
                        fetch_calendar('mcgp-events', NOW, read)
                else:
                    self.assertEqual(len(fetch_calendar('mcgp-events', NOW, read)),1)
            self.assertEqual(calls,[base,refresh,refresh])

    def test_detail_transport_retry_also_obeys_calendar_budget(self):
        import public_sources
        from unittest.mock import patch
        base = 'https://www.themuslimcenter.org/event-details/'
        calls = []
        def request(req, timeout):
            calls.append(req.full_url)
            if len(calls) == 300:
                raise TimeoutError('fixture')
            raise HTTPError(req.full_url, 410, 'removed', {}, None)
        def read(url):
            if url.endswith('/event-list'):
                return calendar([])
            if url == MCGP_SITEMAP:
                return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(
                    '<url><loc>' + base + 'p%d</loc></url>' % i for i in range(300)) + '</urlset>'
            return public_sources._read(url)
        with patch('calendar_sources.time.sleep'), patch.object(public_sources, 'build_opener') as opener:
            opener.return_value.open.side_effect = request
            with self.assertRaises((ValueError, TimeoutError)):
                fetch_calendar('mcgp-events', NOW, read)
            self.assertEqual(len(calls), 300)

    def test_rate_limit_stops_all_further_calendar_detail_reads(self):
        from unittest.mock import patch
        urls = ['https://www.themuslimcenter.org/event-details/' + suffix for suffix in ('one','two','three')]
        visits = []
        def read(url):
            if url == MCGP_SITEMAP:
                return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(
                    '<url><loc>' + u + '</loc></url>' for u in urls) + '</urlset>'
            if url in urls:
                visits.append(url)
                raise HTTPError(url, 429, 'rate limit', {}, None)
            return calendar([])
        with patch('calendar_sources.time.sleep'), self.assertRaises(HTTPError):
            fetch_calendar('mcgp-events', NOW, read)
        self.assertEqual(visits, [urls[0]])

    def test_mcgp_discovers_later_details_without_inventing_occurrences(self):
        base = 'https://www.themuslimcenter.org/event-details/'
        later = item('Later public program', slug='later-program', scheduling={'config': {
            'startDate': '2027-01-06T01:00:00Z', 'endDate': '2027-01-06T02:00:00Z',
            'timeZoneId': 'America/New_York'}})
        sitemap = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(
            '<url><loc>' + url + '</loc></url>' for url in
            [base + 'public-program', base + 'later-program', base + 'removed-program',
             base + 'later-program/form', 'https://unrelated.example/event-details/fake']) + '</urlset>'
        calls = []
        def read(url):
            calls.append(url)
            if url.endswith('/event-list'):
                return calendar([item()])
            if url == MCGP_SITEMAP:
                return sitemap
            if url.endswith('/removed-program'):
                raise HTTPError(url, 410, 'removed', {}, None)
            self.assertEqual(url, base + 'later-program')
            return '<script id="wix-warmup-data">' + json.dumps({'event': {'event': later}}) + '</script>'
        rows = fetch_calendar('mcgp-events', NOW, read)
        self.assertEqual([row['start'] for row in rows], ['2026-12-01', '2027-01-05'])
        self.assertNotIn('NEVER_IMPORT', json.dumps(rows))
        self.assertEqual(set(calls), {'https://www.themuslimcenter.org/event-list', MCGP_SITEMAP,
                                      base + 'later-program', base + 'removed-program'})

    def test_mcgp_sitemap_does_not_hide_transient_failure_or_changed_identity(self):
        url = 'https://www.themuslimcenter.org/event-details/later-program'
        sitemap = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>' + url + '</loc></url></urlset>'
        for outcome in ('unavailable', 'wrong-event'):
            def read(target):
                if target.endswith('/event-list'):
                    return calendar([])
                if target == MCGP_SITEMAP:
                    return sitemap
                if outcome == 'unavailable':
                    raise HTTPError(target, 503, 'unavailable', {}, None)
                return '<script id="wix-warmup-data">' + json.dumps({'event': item()}) + '</script>'
            with self.subTest(outcome=outcome), self.assertRaises((HTTPError, ValueError)):
                fetch_calendar('mcgp-events', NOW, read)
        with self.assertRaises(ValueError):
            mcgp_event_urls('<html>Changed</html>')
        empty = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>'
        self.assertEqual(mcgp_event_urls(empty), [])
        self.assertEqual(fetch_calendar('mcgp-events', NOW,
                                       lambda target: empty if target == MCGP_SITEMAP else calendar([])), [])

    def test_mcgp_dates_locations_and_private_metadata(self):
        row = parse_mcgp(calendar([item()]), NOW)[0]
        self.assertEqual((row['start'], row['time'], row['city']), ('2026-12-01', '8:00 PM', 'West Windsor'))
        self.assertNotIn('NEVER_IMPORT', json.dumps(row))
        self.assertTrue(row['url'].endswith('/public-program'))

    def test_unknown_venue_and_cancelled_are_not_guessed(self):
        self.assertEqual(parse_mcgp(calendar([item(location={'name': 'TBD'}), item('Cancelled lecture'), item(status=1)]), NOW), [])

    def test_prayer_relative_time_and_duplicate_session(self):
        rows = parse_mcgp(calendar([item('Post-Isha: Hikam'), item('Awakening the heart: Hikam')]), NOW)
        self.assertEqual(len(rows), 1)
        self.assertIn('After Isha', rows[0]['time'])

    def test_empty_calendar_success_and_changed_markup_failure(self):
        self.assertEqual(parse_mcgp(calendar([]), NOW), [])
        with self.assertRaises(ValueError):
            parse_mcgp('<html>Broken</html>', NOW)

    def test_jummah_has_validity(self):
        row = parse_mcgp(calendar([item('Jumu’ah Khutbah')]), NOW)[0]
        self.assertEqual(row['kind'], 'jummah')
        self.assertEqual(row['validUntil'], row['end'])

    def test_cair_only_valid_scheduled_new_jersey_events(self):
        facts = {'@type': 'Event', 'name': 'Community banquet', 'eventStatus': 'https://schema.org/EventScheduled',
                 'startDate': '2026-12-05T17:00:00-05:00', 'endDate': '2026-12-05T21:00:00-05:00',
                 'url': 'https://cair-nj.org/event/community-banquet/',
                 'location': {'name': 'Hall', 'address': {'addressRegion': 'NJ', 'addressLocality': 'Pennsauken Township', 'streetAddress': '1444 NJ-73'}}}
        def body():
            return '<script type="application/ld+json">' + json.dumps([facts]) + '</script>'
        self.assertEqual(parse_cair(body(), NOW)[0]['time'], '5:00 PM')
        facts['eventStatus'] = 'https://schema.org/EventCancelled'
        self.assertEqual(parse_cair(body(), NOW), [])

    def test_discovery_does_not_follow_calendar_exports(self):
        calls = []
        def read(url):
            calls.append(url)
            return '<p>No upcoming events</p><a href="https://cair-nj.org/events/?ical=1">Export</a>'
        self.assertEqual(fetch_calendar('cair-nj', NOW, read), [])
        self.assertEqual(calls, ['https://cair-nj.org/events/'])


class CalendarHistory(unittest.TestCase):
    def test_truncated_wix_asset_rechecks_once_and_revalidates_slug(self):
        from unittest.mock import patch
        url = 'https://www.themuslimcenter.org/event-details/public-program'
        sitemap = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>' + url + '</loc></url></urlset>'
        cut = '<html><script id="wix-viewer-model"></script><style data-href="https://static.parastorage.com/services/style.min.c'
        for original, replacement, retries, success in [
                (cut,calendar([item()]),1,True), (cut,cut,1,False),
                (cut,calendar([item(slug='other')]),1,False),
                (cut+'"></style></html>',calendar([item()]),0,False),
                ('<html>Access denied</html>',calendar([item()]),0,False)]:
            visited = []
            def read(target):
                if target.endswith('/event-list'):
                    return calendar([])
                if target == MCGP_SITEMAP:
                    return sitemap
                visited.append(target)
                return original if target == url else replacement
            with patch('calendar_sources.time.sleep'):
                if success:
                    self.assertEqual(len(fetch_calendar('mcgp-events', NOW, read)),1)
                else:
                    with self.assertRaises(ValueError):
                        fetch_calendar('mcgp-events', NOW, read)
            self.assertEqual(visited, [url] + [url+'?refresh=2026-11-29'] * retries)

    def test_archive_progress_never_masks_a_denial_or_missing_current_page(self):
        import calendar_sources as c
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        with TemporaryDirectory() as folder, patch.object(c.time, 'sleep'):
            cache = Path(folder) / 'history.json'
            seen = []
            def read(url):
                if url.endswith('/event-list'):
                    return calendar([])
                if url == MCGP_SITEMAP:
                    return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(
                        '<url><loc>https://www.themuslimcenter.org/event-details/' + slug +
                        '</loc><lastmod>2026-10-01</lastmod></url>' for slug in ['archive','blocked','later']) + '</urlset>'
                slug = url.rsplit('/',1)[-1]
                seen.append(slug)
                if slug != 'archive':
                    raise HTTPError(url,429,'Denied',{},None)
                event = item(slug=slug)
                event['scheduling']['config'].update(startDate='2026-10-05T01:00:00Z',endDate='2026-10-05T02:00:00Z')
                return calendar([event])
            for _ in range(2):
                with self.assertRaises(HTTPError):
                    c.fetch_mcgp(NOW,read,cache)
            self.assertEqual(seen,['archive','blocked','blocked'])

    def test_only_confirmed_past_unchanged_details_can_be_skipped(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from datetime import timedelta
        import calendar_sources as c
        with TemporaryDirectory() as folder, patch.object(c.time, 'sleep'):
            cache = Path(folder) / 'history.json'
            stamp = '2026-10-03'
            seen = []
            def read(url):
                if url.endswith('/event-list'):
                    return calendar([])
                if url == MCGP_SITEMAP:
                    return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join(
                        '<url><loc>https://www.themuslimcenter.org/event-details/' + slug +
                        '</loc><lastmod>' + stamp + '</lastmod></url>' for slug in ['active','past']) + '</urlset>'
                slug = url.rsplit('/', 1)[-1]
                seen.append(slug)
                event = item(slug=slug)
                if slug == 'past':
                    event['scheduling']['config'].update(startDate='2026-10-05T01:00:00Z',endDate='2026-10-05T02:00:00Z')
                return calendar([event])
            for day, mod, expected in [(0,stamp,2),(1,stamp,1),(2,'2026-10-04',2),(9,'2026-10-04',2),
                                        (10,'invalid',2),(11,'invalid',2)]:
                stamp = mod
                seen.clear()
                rows = c.fetch_mcgp(NOW+timedelta(days=day), read, cache)
                self.assertEqual(len(seen), expected)
                self.assertIn('active',seen)
                if day<3:
                    self.assertEqual(len(rows),1)
                self.assertNotIn('NEVER_IMPORT',cache.read_text())
                self.assertNotIn('event-details',cache.read_text())
            cache.write_text('invalid')
            seen.clear()
            stamp = '2026-10-04'
            c.fetch_mcgp(NOW, read, cache)
            self.assertEqual(len(seen),2)


if __name__ == '__main__':
    unittest.main()
