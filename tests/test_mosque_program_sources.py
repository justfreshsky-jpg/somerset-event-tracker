import unittest
from datetime import datetime, timezone

from mosque_program_sources import MCNJ_URL, fetch_mcnj_events, mcnj_candidates


NOW = datetime(2026, 11, 29, 20, tzinfo=timezone.utc)
URL = 'https://mcnjonline.com/events/community-day/'


def directory(day='5 December, 2026', venue='Lake Papaianni (100 Municipal Blvd Edison NJ 08817)', url=URL):
    return f'''<div class="fl-events--archive-post post-1 events type-events status-publish">
    <h3 class="fl-entry-title"><a href="{url}">Community Day</a></h3>
    <div class="fl-event-date"><i></i><span></span>{venue}</div>
    <div class="fl-event-address"><i></i><span></span>{day} @ 15:00:00</div></div>'''


class MCNJProgramsTests(unittest.TestCase):
    def test_current_dated_program_and_official_detail(self):
        calls = []
        def read(url):
            calls.append(url)
            return directory() if url == MCNJ_URL else '<h1>Community Day</h1><article>Registration required.</article>'
        rows = fetch_mcnj_events(NOW, read)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['start'], rows[0]['time'], rows[0]['city']), ('2026-12-05', '3:00 PM', 'Edison'))
        self.assertEqual(calls, [MCNJ_URL, URL])

    def test_old_festival_is_not_rolled_to_next_year(self):
        self.assertEqual(mcnj_candidates(directory('30 May, 2026'), NOW), [])

    def test_cancelled_detail_is_dropped(self):
        self.assertEqual(fetch_mcnj_events(NOW, lambda url: directory() if url == MCNJ_URL
                         else '<h1>Community Day</h1><article>This event is cancelled.</article>'), [])

    def test_unknown_venue_or_offsite_destination_needs_review(self):
        for page in [directory(venue='Remote venue'), directory(url='https://elsewhere.example/events/community-day/')]:
            with self.assertRaises(ValueError):
                mcnj_candidates(page, NOW)

    def test_changed_markup_and_conflicting_dates_fail(self):
        for page in ['<html>Unavailable</html>', directory() + directory('6 December, 2026')]:
            with self.assertRaises(ValueError):
                mcnj_candidates(page, NOW)


if __name__ == '__main__':
    unittest.main()
