import csv
import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.error import HTTPError

import cloud_discovery as c

NOW = datetime(2026, 11, 29, 22, tzinfo=timezone.utc)
EVENT = dict(organizer='Example Center', source_url='https://example.org/',
             identity_url='https://example.org/events', evidence_url='https://example.org/family',
             url='https://example.org/family', title='Family Night', start='2026-12-04', end='2026-12-04',
             time='7 PM', tz='America/New_York', kind='local', state='NJ', city='Edison', venue='Example Hall',
             title_quote='Family Night', date_quote='December 4, 2026',
             venue_quote='Example Hall in Edison, NJ', time_quote='7 PM')
BODY = '<main>Example Center Family Night December 4, 2026 at 7 PM Example Hall in Edison, NJ</main>'


def feed(events, started=NOW):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['run_started_at', 'public_event_batch_json'])
    writer.writerow([started.isoformat(), json.dumps(dict(events=events, gaps=[]))])
    return output.getvalue()


class CloudTests(unittest.TestCase):
    def test_verified_facts_keep_public_links_and_expiry(self):
        event, = c.verify(EVENT, NOW, lambda _: BODY)
        self.assertEqual(event['verified_at'], NOW.isoformat())
        self.assertEqual(event['expires_at'], (NOW + timedelta(days=7)).isoformat())
        self.assertEqual(event['evidence_url'], EVENT['evidence_url'])
        self.assertNotIn('title_quote', event)

    def test_rejects_invented_year_venue_time_title_and_identity(self):
        for changes in [dict(date_quote='December 4, 2027'), dict(start='2027-12-04', end='2027-12-04'),
                        dict(venue='Different Hall'), dict(time='8 PM'), dict(title='Different Event'),
                        dict(organizer='Other Center'), dict(attendee_email='private'),
                        dict(title='Jummah Prayer'), dict(identity_url='https://other.org/')]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                c.verify(dict(EVENT, **changes), NOW, lambda _: BODY)

    def test_private_url_rejected_before_any_fetch(self):
        with self.assertRaises(ValueError):
            c.verify(dict(EVENT, evidence_url='https://script.google.com/macros/s/private/exec'), NOW,
                     lambda _: self.fail('must not fetch'))

    def test_cancelled_and_script_only_evidence_not_published(self):
        for body in [BODY + ' Event cancelled', '<script>' + BODY + '</script>']:
            with self.assertRaises(ValueError):
                c.verify(EVENT, NOW, lambda _: body)

    def test_platform_requires_explicit_official_link(self):
        item = dict(EVENT, evidence_url='https://tickets.example.org/42', url='https://tickets.example.org/42')
        with self.assertRaises(ValueError):
            c.verify(item, NOW, lambda _: BODY)
        result = c.verify(item, NOW, lambda _: BODY + '<a href="https://tickets.example.org/42">Register</a>')
        self.assertEqual(len(result), 1)

    def test_google_envelope_is_not_published_or_fetched(self):
        self.assertEqual(c.clean_url('https://www.google.com/url?q=https%3A%2F%2Fexample.org%2Ffamily&sa=E'), EVENT['url'])
        with self.assertRaises(ValueError):
            c.clean_url('https://www.google.com/url?q=https%3A%2F%2Flocalhost%2Fsecret')

    def test_separate_url_components_preserve_exact_https_link(self):
        item = {k: v for k, v in EVENT.items() if k not in c.d.URL_FIELDS}
        item.update(website_host='example.org', event_host='example.org', identity_path='/events', event_path='/family')
        self.assertEqual(c.verify(item, NOW, lambda _: BODY)[0]['url'], EVENT['url'])
        wrapped = 'https://www.google.com/url?q=https%3A%2F%2Fexample.org&sa=E'
        self.assertEqual(c.verify(dict(item, website_host=wrapped, event_host=wrapped), NOW, lambda _: BODY)[0]['url'], EVENT['url'])
        for change in [dict(event_host='localhost'), dict(event_path='//private/path'),
                       dict(event_path='/event with spaces'), dict(event_host='[link removed]')]:
            with self.assertRaises(ValueError):
                c.verify(dict(item, **change), NOW, lambda _: self.fail('must reject before fetch'))

    def test_old_and_future_intake_fail_without_freshness_reset(self):
        for started in [NOW - timedelta(hours=37), NOW + timedelta(minutes=1)]:
            with self.assertRaises(ValueError):
                c.batches(feed([EVENT], started), NOW)
        self.assertEqual(c.batches(feed([]), NOW), ([], NOW))
        self.assertEqual(len(c.batches(feed([EVENT, EVENT]), NOW)[0]), 1)

    def test_workspace_timestamp_and_explicit_date_matching(self):
        self.assertEqual(c.run_time('November 29, 2026 at 5:00 PM EST'), NOW)
        self.assertEqual(c.run_time('November 29, 2026 at 5 PM EST'), NOW)
        with self.assertRaises(ValueError):
            c.run_time('November 29, 2026 at 5:00 PM EDT')
        self.assertTrue(c.contains_date('December 4th, 2026', '2026-12-04'))
        self.assertFalse(c.contains_date('December 14, 2026', '2026-12-04'))
        self.assertFalse(c.contains_date('December 4', '2026-12-04'))

    def test_robots_access_denial_is_not_treated_as_missing(self):
        for status in (401, 403, 429):
            c.read_page.cache_clear()
            with patch.object(c, 'read', side_effect=HTTPError('https://example.org/robots.txt', status, 'denied', {}, None)):
                with self.assertRaises(HTTPError):
                    c.read_page('https://example.org/family')

    def test_network_guard_rejects_private_dns(self):
        with patch('socket.getaddrinfo', return_value=[(0, 0, 0, '', ('127.0.0.1', 443))]):
            with self.assertRaises(ValueError):
                c.public_host('https://example.org/')


if __name__ == '__main__':
    unittest.main()
