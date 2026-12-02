import unittest
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock
from nbic_source import SECTION, LIMIT, fetch_nbic, parse_nbic, read

NOW = datetime(2026, 11, 29, 7, 17, tzinfo=timezone.utc)
VENUE = '"mapLat":40.4618055,"mapLng":-74.4772909,"addressTitle":"New Brunswick Islamic Center","addressLine1":"1330 Livingston'


def html(rows, heading=""):
    return VENUE + '<h4>' + heading + '</h4><div ' + SECTION + '>' + ''.join('<p>' + row + '</p>' for row in rows) + '</div>'


class NbicTests(unittest.TestCase):
    def test_large_public_response_stays_bounded(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.url = 'https://www.nbic.org/'
        with patch('nbic_source.build_opener') as opener:
            opener.return_value.open.return_value = response
            response.read.return_value = b' ' * 3_000_000
            self.assertEqual(len(read(response.url)), 3_000_000)
            response.read.assert_called_with(LIMIT + 1)
            response.read.return_value = b' ' * (LIMIT + 1)
            with self.assertRaises(ValueError):
                read(response.url)

    def test_current_dated_facts(self):
        result = parse_nbic(html(['Dec 2 - Ladies Night 7:30pm', 'Dec 12 - Mommy &amp; Me 1pm']), NOW)
        self.assertEqual([(e['title'], e['start'], e['time']) for e in result],
                         [('Ladies Night', '2026-12-02', '7:30 PM'), ('Mommy & Me', '2026-12-12', '1:00 PM')])

    def test_ambiguous_time_is_not_invented(self):
        result = parse_nbic(html(['Dec 11 - Family Night with Speaker 7:3opm']), NOW)
        self.assertEqual(result[0]['title'], 'Family Night')
        self.assertEqual(result[0]['time'], 'Confirm time with organizer')

    def test_all_cancelled_is_a_successful_empty_snapshot(self):
        self.assertEqual(parse_nbic(html(['Dec 2 - Ladies Night cancelled', 'Dec 4 - Dhikr postponed']), NOW), [])

    def test_reschedule_does_not_keep_old_date_or_guess_new_one(self):
        result = parse_nbic(html(['Dec 2 - Ladies Night rescheduled to Dec 9', 'Dec 9 - Ladies Night 7pm']), NOW)
        self.assertEqual([(e['start'], e['title']) for e in result], [('2026-12-09', 'Ladies Night')])

    def test_yearless_dates_never_roll_into_a_new_season(self):
        future = datetime(2027, 11, 29, tzinfo=timezone.utc)
        self.assertEqual(parse_nbic(html(['Dec 2 - Ladies Night 7pm']), future), [])

    def test_explicit_year_and_past_event(self):
        result = parse_nbic(html(['Nov 20 - Burda Night 7pm', 'Jan 2, 2027 - Gathering 7pm']), NOW)
        self.assertEqual([e['start'] for e in result], ['2027-01-02'])

    def test_friday_is_one_occurrence_with_expiry_and_no_meridiem_guess(self):
        result = parse_nbic(html(['Dec 2 - Ladies Night 7pm'], 'Jumaa 12:40 &amp; 1:40'), NOW)
        friday = result[-1]
        self.assertEqual((friday['kind'], friday['start'], friday['end'], friday['validUntil']),
                         ('jummah', '2026-12-04', '2026-12-04', '2026-12-04'))
        self.assertEqual(friday['time'], '12:40 & 1:40 · confirm with organizer')

    def test_changed_markup_fails_instead_of_claiming_empty(self):
        with self.assertRaises(ValueError):
            parse_nbic('<p>No information</p>', NOW)

    def test_explicit_empty_schedule_is_accepted(self):
        self.assertEqual(parse_nbic(html(['No upcoming events']), NOW), [])

    def test_robots_denial_stops_before_homepage(self):
        with patch('nbic_source.read', return_value='User-agent: *\nDisallow: /') as read:
            with self.assertRaises(ValueError):
                fetch_nbic(NOW)
        self.assertEqual(read.call_count, 1)


if __name__ == '__main__':
    unittest.main()
