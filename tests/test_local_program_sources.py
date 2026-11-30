import unittest
from datetime import datetime, timezone
from unittest.mock import Mock

from local_program_sources import ICEB_CALENDAR, fetch_iceb_calendar
from nbic_source import parse_community_sections

NOW = datetime(2026, 11, 29, 15, tzinfo=timezone.utc)


def card(title, slug, date='December 6, 2026'):
    return f'''<div class="em-event em-item">
    <h3 class="em-item-title"><a href="https://www.icebnj.net/events/{slug}/">{title}</a></h3>
    <div class="em-item-meta-line em-event-location">402 New Brunswick Ave, East Brunswick, NJ 08816</div>
    <div class="em-item-meta-line em-event-date">{date}</div>
    <div class="em-item-meta-line em-event-time">11:00 am</div></div>'''


class LocalProgramTests(unittest.TestCase):
    def test_calendar_follows_only_official_page_links_and_deduplicates(self):
        first = card('Youth club', 'youth') + '''<a href="/events/?pno=2">2</a>
        <a href="https://other.example/events/?pno=3">3</a>'''
        second = card('Youth club', 'youth') + card('Reading club', 'reading') + card('Later', 'later', 'March 6, 2027')
        read = Mock(side_effect={ICEB_CALENDAR: first, ICEB_CALENDAR + '?pno=2': second}.__getitem__)
        self.assertEqual([r['title'] for r in fetch_iceb_calendar(NOW, read)], ['Youth club', 'Reading club'])
        self.assertEqual(read.call_count, 2)

    def test_calendar_failure_does_not_return_partial_snapshot(self):
        first = card('Youth club', 'youth') + '<a href="/events/?pno=2">2</a>'
        read = Mock(side_effect=[first, OSError('temporarily unavailable')])
        with self.assertRaises(OSError):
            fetch_iceb_calendar(NOW, read)

    def test_meetups_use_explicit_dates_not_recurrence(self):
        body = '''<h3>Convert Meetups</h3><p>1st &amp; 3rd Saturday of every month @5pm</p>
        <p>Nov 7 &amp; 21 @5pm</p><p>Dec 5 &amp; 19 @5pm</p>
        <h3>Suhba</h3><p>For young professionals</p><p>3rd Wednesday of every month @6:30pm</p>
        <p>Nov 18, Dec 16</p><h3>Fitness</h3><p>Every Sunday @9am</p>'''
        rows = parse_community_sections(body, NOW, {})
        self.assertEqual([(r['title'], r['start'], r['time']) for r in rows], [
            ('Convert Meetups', '2026-12-05', '5:00 PM'),
            ('Convert Meetups', '2026-12-19', '5:00 PM'),
            ('Suhba for young professionals', '2026-12-16', '6:30 PM')])
        future = datetime(2027, 11, 29, tzinfo=timezone.utc)
        self.assertEqual(parse_community_sections(body, future, {}), [])
        self.assertEqual(parse_community_sections('<h3>Convert Meetups</h3><p>Every Saturday @5pm</p>', NOW, {}), [])

    def test_changed_or_cancelled_meetup_is_not_assumed_on_site(self):
        for notice in ('cancelled', 'off-site', 'Zoom', 'trip'):
            self.assertEqual(parse_community_sections(f'<h3>Convert Meetups</h3><p>Dec 5 @5pm {notice}</p>', NOW, {}), [])


if __name__ == '__main__':
    unittest.main()
