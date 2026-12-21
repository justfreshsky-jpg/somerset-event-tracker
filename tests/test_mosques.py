import copy
import json
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from mosque_sources import ALWALI, fetch_mosque, parse_alwali, parse_darul

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)


def darul(**changes):
    row = {'id': 1, 'status': 'publish', 'title': 'Journey through the Quran',
           'url': 'https://www.darulislah.org/events/journey/2026-12-06/',
           'start_date': '2026-12-06 05:45:00', 'end_date': '2026-12-06 06:30:00',
           'timezone': 'America/New_York', 'timezone_abbr': 'EDT', 'venue': [], 'all_day': False}
    return dict(row, **changes)


def alwali(slug, dates):
    program = ALWALI[slug]
    node = {'title': program['title'], 'status': 'published', 'visibility': 'public',
            'related': {'url': '/p/masjid-al-wali'}, 'body': ' '.join(program['evidence']),
            'props': {'schedule': [{'rule': {'dtstart': '2025-12-19T00:00:00Z'}, 'dates': dates}]}}
    event = {'@type': 'Event', 'name': program['title'], 'eventStatus': 'https://schema.org/EventScheduled',
             'location': {'name': 'Masjid Al-Wali', 'address': {'streetAddress': '10 Olsen Ave, Edison NJ,',
                          'addressLocality': 'Edison', 'addressRegion': 'NJ', 'addressCountry': 'US'}}}
    return node, event


def page(node, event):
    return ('<script id="vike_pageContext" type="application/json">' + json.dumps({'data': {'node': node}})
            + '</script><script type="application/ld+json">' + json.dumps(event) + '</script>')


class MosqueTests(unittest.TestCase):
    def test_darul_uses_zone_not_incorrect_winter_abbreviation_and_no_guessed_venue(self):
        row = parse_darul({'events': [darul()]}, NOW)[0]
        self.assertEqual(row['time'], '5:45 AM–6:30 AM')
        self.assertEqual(row['tz'], 'America/New_York')
        self.assertIsNone(row['coords'])
        self.assertIn('omits an event venue', row['note'])

    def test_darul_ambiguous_and_prayer_relative_times(self):
        events = [darul(title='Journey Through the Hadith', end_date='2026-12-06 18:30:00'),
                  darul(id=2, title='Sh. Waleed&#8217;s Post Maghrib Khatira')]
        rows = parse_darul({'events': events}, NOW)
        self.assertEqual(rows[0]['time'], '5:45 AM — confirm end time')
        self.assertEqual(rows[1]['time'], 'After Maghrib — confirm with organizer')

    def test_darul_cancellation_jummah_and_out_of_window_removed(self):
        events = [darul(title='Cancelled: class'), darul(title='Jummah'), darul(status='draft'),
                  darul(start_date='2027-02-01 10:00:00', end_date='2027-02-01 11:00:00')]
        self.assertEqual(parse_darul({'events': events}, NOW), [])

    def test_darul_pagination_fetched_and_incomplete_snapshot_rejected(self):
        reads = []
        def read(url):
            query = parse_qs(urlsplit(url).query)
            reads.append(query)
            return json.dumps({'total': 2, 'total_pages': 2,
                               'events': [darul(id=int(query['page'][0]))]})
        self.assertEqual(len(fetch_mosque('darulislah', NOW, read)), 2)
        self.assertEqual([q['page'][0] for q in reads], ['1', '2'])
        self.assertEqual(reads[0]['end_date'], ['2027-01-28'])
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            fetch_mosque('darulislah', NOW, lambda _: json.dumps({'total': 2, 'total_pages': 1, 'events': [darul()]}))

    def test_darul_recognized_empty_and_unrecognized_format(self):
        self.assertEqual(fetch_mosque('darulislah', NOW, lambda _: '{"events":[],"total":0,"total_pages":0}'), [])
        with self.assertRaises(ValueError):
            fetch_mosque('darulislah', NOW, lambda _: '{"total":0,"total_pages":0}')

    def test_chai_utc_midnight_is_previous_local_day_and_capped(self):
        slug = 'chai-chat-with-imam-jawad'
        node, event = alwali(slug, [{'dt': '2026-12-04T00:00:00Z', 'duration': 0},
                                   {'dt': '2027-01-01T00:00:00Z', 'duration': 0},
                                   {'dt': '2027-01-08T00:00:00Z', 'duration': 0}])
        rows = parse_alwali(page(node, event), slug, NOW)
        self.assertEqual([r['start'] for r in rows], ['2026-12-03', '2026-12-31'])
        self.assertEqual(rows[0]['time'], '7:00 PM — confirm end time')

    def test_breakfast_midnight_placeholder_never_displayed(self):
        slug = 'al-wali-breakfast-club-sunday-mornings'
        node, event = alwali(slug, [{'dt': '2026-12-20T05:00:00Z', 'duration': 0},
                                   {'dt': '2026-12-27T05:00:00Z', 'duration': 0}])
        rows = parse_alwali(page(node, event), slug, NOW)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['time'], 'After Fajr — confirm with organizer')

    def test_tutoring_requires_current_school_year_and_no_rule_expansion(self):
        slug = 'event-ko7lii'
        node, event = alwali(slug, [{'dt': '2026-12-06T18:30:00Z', 'duration': 60}])
        rows = parse_alwali(page(node, event), slug, NOW)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['time'], '1:30 PM–2:30 PM')
        node['body'] = node['body'].replace('2026/2027', '2024/2025')
        with self.assertRaisesRegex(ValueError, 'reviewed program'):
            parse_alwali(page(node, event), slug, NOW)

    def test_alwali_only_reads_programs_still_in_review_window(self):
        seen = []
        def read(url):
            slug = url.rsplit('/', 1)[1]
            seen.append(slug)
            if slug.startswith('al-wali-breakfast'):
                raise ValueError('expired venue changed')
            when = '2026-12-27T18:30:00Z' if slug == 'event-ko7lii' else '2026-12-25T00:00:00Z'
            return page(*alwali(slug, [{'dt': when, 'duration': 60}]))
        with self.assertRaisesRegex(ValueError, 'venue'):
            fetch_mosque('alwali-events', datetime(2026, 12, 21, 4, 59, tzinfo=timezone.utc), read)
        seen.clear()
        midnight = datetime(2026, 12, 21, 5, tzinfo=timezone.utc)
        self.assertEqual(len(fetch_mosque('alwali-events', midnight, read)), 2)
        self.assertEqual(seen, ['event-ko7lii', 'chai-chat-with-imam-jawad'])
        with self.assertRaisesRegex(ValueError, 'review'):
            fetch_mosque('alwali-events', datetime(2027, 1, 4, 6, tzinfo=timezone.utc),
                         lambda _: self.fail('read expired program'))

    def test_cancelled_private_moved_and_conflicting_posts(self):
        slug = 'chai-chat-with-imam-jawad'
        node, event = alwali(slug, [{'dt': '2026-12-04T00:00:00Z', 'duration': 0}])
        changed = copy.deepcopy(event)
        changed['eventStatus'] = 'https://schema.org/EventCancelled'
        self.assertEqual(parse_alwali(page(node, changed), slug, NOW), [])
        changed_node = copy.deepcopy(node)
        changed_node['visibility'] = 'private'
        self.assertEqual(parse_alwali(page(changed_node, event), slug, NOW), [])
        changed_node = copy.deepcopy(node)
        changed_node['body'] += ' This program has been cancelled.'
        self.assertEqual(parse_alwali(page(changed_node, event), slug, NOW), [])
        changed['eventStatus'] = 'https://schema.org/EventScheduled'
        changed['location']['address']['streetAddress'] = '99 Different Road'
        with self.assertRaisesRegex(ValueError, 'venue'):
            parse_alwali(page(node, changed), slug, NOW)
        node['props']['schedule'][0]['dates'][0]['dt'] = '2026-12-05T00:00:00Z'
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            parse_alwali(page(node, event), slug, NOW)


if __name__ == '__main__':
    unittest.main()
