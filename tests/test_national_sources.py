import json
import unittest
from datetime import datetime, timezone

from national_sources import parse_mas, parse_msa, msa_links, fetch_national

NOW = datetime(2026, 11, 29, 23, tzinfo=timezone.utc)
MAS_URL = 'https://maschicagonfp.regfox.com/mascon26'
MSA_URL = 'https://www.msanational.org/events/mascon-2026'


def schema(**changes):
    item = {'@type': 'Event', 'name': 'MASCON26', 'startDate': '2026-12-26T10:00:00-06:00',
            'endDate': '2026-12-28T00:00:00-06:00', 'eventStatus': 'https://schema.org/EventScheduled',
            'location': {'name': 'McCormick Place Convention Center', 'address': {
                'streetAddress': '2301 South Martin Luther King Drive', 'addressLocality': 'Chicago',
                'addressRegion': 'IL', 'addressCountry': 'US'}}}
    item.update(changes)
    return '<script type="application/ld+json">' + json.dumps(item) + '</script>'


def msa(**changes):
    return (schema(name='MSA National Conference 2026 — MSA National',
                   startDate='2026-12-26T10:00:00-0800', endDate='2026-12-28T16:00:00-0800',
                   location={'name': 'McCormick Place', 'address': '2301 South Doctor Martin Luther King Junior Drive\nChicago, Illinois, 60616\nUnited States'},
                   **changes)
            + '<article class="eventitem eventitem--multiday"><h1>MASCON 2026</h1>'
              '<time class="event-date" datetime="2026-12-26">December 26, 2026</time>'
              '<time class="event-date" datetime="2026-12-28">December 28, 2026</time></article>')


class NationalTests(unittest.TestCase):
    def test_mas_verified_venue_dates_and_bounded_public_facts(self):
        rows = parse_mas(schema() + 'Registration cancellation policy', MAS_URL, NOW)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['start'], rows[0]['end'], rows[0]['tz']), ('2026-12-26', '2026-12-28', 'America/Chicago'))
        self.assertEqual(rows[0]['url'], MAS_URL)
        self.assertNotIn('description', rows[0])
        self.assertEqual(parse_mas(schema(eventStatus='https://schema.org/EventCancelled'), MAS_URL, NOW), [])
        self.assertEqual(parse_mas(schema() + 'This event has been postponed', MAS_URL, NOW), [])
        self.assertEqual(parse_mas(schema(), MAS_URL, datetime(2027, 1, 1, tzinfo=timezone.utc)), [])

    def test_mas_changed_venue_timezone_and_year_fail_closed(self):
        for change in [dict(location={}), dict(startDate='2026-12-26T10:00:00'), dict(name='MASCON27')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_mas(schema(**change), MAS_URL, NOW)

    def test_mas_discovers_only_officially_linked_main_registrations(self):
        reads = []
        def read(url):
            reads.append(url)
            return ('<a href="' + MAS_URL + '">Tickets</a><a href="https://other.regfox.com/mascon26">Other</a>'
                    if url == 'https://masconvention.org/' else schema())
        self.assertEqual(len(fetch_national('mas-chicago', NOW, read)), 1)
        self.assertEqual(reads, ['https://masconvention.org/', MAS_URL])
        self.assertEqual(fetch_national('mas-chicago', NOW, lambda _: 'MASCON convention postponed'), [])
        with self.assertRaises(ValueError):
            fetch_national('mas-chicago', NOW, lambda _: 'Unknown homepage')

    def test_msa_directory_discovers_new_slugs_but_not_archives(self):
        card = '<article class="eventlist-event--upcoming"><a href="/events/new-program">New</a><time class="event-date" datetime="2026-12-26">Dec26</time></article>'
        body = '<div class="eventlist--upcoming">' + card + card.replace('--upcoming', '--past').replace('new-program', 'old-program')
        self.assertEqual(msa_links(body, NOW), ['https://www.msanational.org/events/new-program'])
        self.assertEqual(msa_links('<div class="eventlist--upcoming"></div>', NOW), [])
        with self.assertRaises(ValueError):
            msa_links('Unknown layout', NOW)

    def test_msa_preserves_calendar_days_and_does_not_guess_timezone_clock(self):
        row, = parse_msa(msa(), MSA_URL, NOW)
        self.assertEqual(row['start'], '2026-12-26')
        self.assertEqual(row['kind'], 'national')
        self.assertEqual(row['city'], 'Chicago')
        self.assertEqual(row['tz'], 'America/Chicago')
        self.assertEqual(row['time'], 'Confirm local session times with organizer')
        self.assertEqual(row['title'], 'MSA National Conference 2026')
        self.assertEqual(parse_msa(msa(eventStatus='https://schema.org/EventCancelled'), MSA_URL, NOW), [])

    def test_msa_missing_venue_is_omitted_and_date_disagreement_fails(self):
        body = msa().replace('2301 South Doctor Martin Luther King Junior Drive\\nChicago, Illinois, 60616\\nUnited States', '')
        self.assertEqual(parse_msa(body, MSA_URL, NOW), [])
        with self.assertRaises(ValueError):
            parse_msa(msa().replace('datetime="2026-12-26"', 'datetime="2026-12-25"'), MSA_URL, NOW)


if __name__ == '__main__':
    unittest.main()
