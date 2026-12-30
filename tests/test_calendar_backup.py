import json
import unittest
from datetime import timedelta
from unittest.mock import patch
from urllib.error import HTTPError

from test_cloud_discovery import ReviewedFixtures, NOW, BODY
import cloud_discovery as c
import discovery as d
import refresh

HOME = 'https://example.org/'
FEED = HOME+'events/?ical=1'
DETAIL = HOME+'event/family/2026-12-04'
FACT = {'@type': 'Event', 'name': 'Family Night', 'url': DETAIL,
        'startDate': '2026-12-04T19:00:00-05:00', 'endDate': '2026-12-04T20:00:00-05:00',
        'eventStatus': 'https://schema.org/EventScheduled',
        'location': {'@type': 'Place', 'name': 'Example Hall', 'address': {
            'addressLocality': 'Edison', 'addressRegion': 'NJ', 'addressCountry': 'US'}}}
HTML = '<html><head><title>Upcoming programs at the Example Center in Edison, New Jersey</title><link type="text/calendar" href="?ical=1"></head><body>Calendar</body></html>'


def page(fact):
    return '<script type="application/ld+json">'+json.dumps(fact)+'</script>'


class Backup(ReviewedFixtures, unittest.TestCase):
    def setUp(self):
        super().setUp()
        old = NOW - timedelta(days=1)
        get = {HOME: BODY, DETAIL: page(FACT)}.__getitem__
        candidate, = c.structured_candidates(dict(source_url=HOME, url=DETAIL), get, old)
        event, = c.verify(candidate, old, get)
        self.prior = refresh.normalize(dict(event, evidence_url=FEED), d.SOURCE, old.isoformat())
        self.calls = []
        self.pages = {HOME: BODY, DETAIL: page(FACT)}
        for name, value in [('REPORT', dict(native_coverage=dict(required=2, successful=2), checked_at=NOW.isoformat())),
                            ('PAGE_ISSUES', {}), ('UNAVAILABLE_URLS', {FEED}), ('RESOLVED_URLS', set()),
                            ('PARTIAL_CALENDARS', {}), ('FAILED_SCAN_KEYS', set()), ('SKIPPED_MOSQUE_SOURCES', set()),
                            ('CANCELLED_EVENTS', []), ('DEFERRED_PAGES', set()), ('DEFERRED_OCCURRENCES', set())]:
            mock = patch.object(c, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        self.deferrals = c.DailyDeferrals(NOW, [(dict(source_url=HOME, url=HOME), NOW)], {})
        with self.assertRaises(c.IncompleteCalendar) as err:
            c.readable_document(HTML, FEED)
        self.deferrals.unavailable(self.prior, err.exception)
        self.deferrals.finish(set(), {})

    def get(self, url):
        self.calls.append(url)
        value = self.pages[url]
        if isinstance(value, Exception):
            raise value
        return value

    def publish(self, prior=None):
        prior = [self.prior] if prior is None else prior
        with patch.object(c, 'read_page', self.get), patch.object(c, 'read_exact_page', self.get):
            c.confirm_details(prior, self.deferrals, NOW)
        baseline = dict(version=2, sources=[dict(d.SOURCE, snapshot_at=self.prior['checked'])], events=prior)
        result = refresh.build_catalog([d.SOURCE], lambda *_: [], [baseline], NOW)
        return result['sources'][0]['status'], result['events'], result['cancellations']

    def test_exact_match_keeps_calendar_stamp_and_expiry(self):
        status, events, _ = self.publish()
        self.assertEqual(status, 'ok')
        self.assertEqual(events, [self.prior])
        self.assertEqual(self.calls.count(DETAIL), 1)
        self.assertEqual(c.REPORT['detail_backups'], dict(attempted=1, confirmed=1, cancelled=0))
        self.assertNotIn(FEED, c.RESOLVED_URLS)

    def test_cancellation_suppresses_original_calendar_occurrence(self):
        self.pages[DETAIL] = page(dict(FACT, eventStatus='https://schema.org/EventCancelled'))
        status, events, markers = self.publish()
        self.assertFalse(events)
        self.assertIn(refresh.cancellation_key(self.prior, d.SOURCE), {m['key'] for m in markers})

    def test_one_confirmation_never_clears_sibling_or_failed_native_role(self):
        other = dict(self.prior, id='daily-discovery:other', time='8:00 PM')
        status, _, _ = self.publish([self.prior, other])
        self.assertEqual(status, 'partial')
        c.REPORT['native_coverage']['successful'] = 1
        self.assertEqual(self.publish()[0], 'partial')

    def test_ambiguous_or_unavailable_cannot_confirm(self):
        for body in (BODY, page(dict(FACT, name='Other event')), page(dict(FACT, startDate='2026-12-04T18:00:00-05:00')),
                     page(dict(FACT, eventStatus='https://schema.org/EventPostponed')),
                     page(FACT)+'This event is postponed', HTTPError(DETAIL,403,'',{},None)):
            with self.subTest(value=str(body)[:25]):
                self.pages[DETAIL] = body
                self.assertEqual(self.publish()[0], 'partial')

    def test_not_a_supported_public_calendar(self):
        for body in ('<html>unknown</html>', HTML.replace('Calendar', 'Access denied'),
                     HTML.replace('Calendar', 'Please log in'), HTML.replace('Calendar','Event cancelled'),
                     HTML.replace('Calendar', 'Too many requests'), HTML.replace('Calendar', 'BEGIN:VCALENDAR')):
            with self.subTest(body=body):
                with self.assertRaises((ValueError, OSError)) as err:
                    c.readable_document(body, FEED)
                self.assertNotEqual(getattr(err.exception, 'reason', ''), 'calendar_html')

    def test_no_failed_seed_cross_site_expired_or_protected_retry(self):
        previous = self.deferrals.previous
        previous.add(self.deferrals.key((HOME, DETAIL)))
        self.assertEqual(self.publish()[0], 'partial')
        previous.clear()
        self.publish([dict(self.prior, url='https://other.org/event/family')])
        self.publish([dict(self.prior, expires_at=NOW.isoformat())])
        self.deferrals.sources.clear()
        self.publish()
        self.assertFalse(self.calls)

    def test_access_denial_stops_site_and_work_is_bounded(self):
        links = [DETAIL + '-' + str(i) for i in range(22)]
        previous = [dict(self.prior, url=url) for url in links]
        self.pages.update({url: BODY for url in links})
        self.pages[links[0]] = HTTPError(links[0], 429, 'stop', {}, None)
        self.publish(previous)
        self.assertEqual(self.calls, links[:1])
        self.pages[links[0]] = BODY
        self.calls.clear()
        self.publish(previous)
        self.assertEqual(self.calls, links[:16])
        self.calls.clear()
        with patch.object(c.time, 'monotonic', side_effect=[0,31]):
            c.confirm_details(previous, self.deferrals, NOW)
        self.assertFalse(self.calls)

    def test_denied_html_never_counts_even_with_exact_json(self):
        for message in ('403 Forbidden', 'Please log in', 'Too many requests', 'Access denied'):
            for url in (DETAIL, HOME):
                with self.subTest(message=message, url=url), patch.dict(self.pages, {url:self.pages[url]+message}):
                    self.assertEqual(self.publish()[0], 'partial')
                    self.assertFalse(c.CONFIRMED_DETAILS)

    def test_changed_path_cannot_supply_permanent_link_proof(self):
        self.pages[DETAIL] = c.OrganizerRedirect(HOME+'other')
        self.pages[HOME+'other'] = page(FACT)
        self.assertEqual(self.publish()[0], 'partial')
        self.assertEqual(self.calls, [DETAIL])
        self.pages[DETAIL] = c.OrganizerRedirect(DETAIL+'/')
        self.pages[DETAIL+'/'] = page(FACT)
        self.assertEqual(self.publish()[0], 'ok')

    def test_overrun_does_not_read_home_or_award_proof(self):
        for slow in (DETAIL, HOME):
            now = [0]
            self.calls.clear()
            def get(url):
                if url == slow:
                    now[0] = 31
                return self.get(url)
            with patch.object(c, 'read_page', get), patch.object(c, 'read_exact_page', get), \
                    patch.object(c.time, 'monotonic', lambda: now[0]):
                c.confirm_details([self.prior], self.deferrals, NOW)
            self.assertFalse(c.CONFIRMED_DETAILS)
            if slow == DETAIL:
                self.assertEqual(self.calls, [DETAIL])
