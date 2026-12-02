import json
import unittest
from urllib.error import HTTPError
from datetime import datetime, timezone
from unittest.mock import patch

import public_sources as sources

NOW = datetime(2026, 11, 28, 22, tzinfo=timezone.utc)


class OrganizerReaders(unittest.TestCase):
    def test_unavailable_robots_allows_public_page_but_not_rate_limits_or_server_failures(self):
        url = 'https://www.icebnj.net/events/'
        for status in (404, 410):
            sources._robots.clear()
            with patch.object(sources, '_read', side_effect=[HTTPError(url, status, '', None, None), 'public page']) as read:
                self.assertEqual(sources.read_public(url), 'public page')
                self.assertEqual(read.call_count, 2)
        for status in (401, 403, 429, 500, 503):
            sources._robots.clear()
            with patch.object(sources, '_read', side_effect=HTTPError(url, status, '', None, None)) as read:
                with self.assertRaises(HTTPError):
                    sources.read_public(url)
                self.assertEqual(read.call_count, 1)
        sources._robots.clear()
        with patch.object(sources, '_read', side_effect=['User-agent: *\nAllow: /', HTTPError(url,403,'',None,None)]):
            with self.assertRaises(HTTPError):
                sources.read_public(url)
        sources._robots.clear()

    def test_mcmc_converts_utc_to_organizer_date_and_omits_description(self):
        body = json.dumps({"status": "connected", "events": [
            {"title": "(GYM) Activity", "datetime": "2026-11-30T01:00:00Z", "location": "", "description": "Private contact example"},
            {"title": "Bus trip", "datetime": "2026-11-30T10:00:00-05:00", "location": "Another city"},
            {"title": "{GYM} Class", "datetime": "2026-11-30T10:00:00-05:00", "location": ""}
        ]})
        rows = sources.parse_mcmc(body, NOW)
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["start"], rows[0]["time"]), ("2026-11-29", "8:00 PM"))
        self.assertNotIn("Private contact", json.dumps(rows))

    def test_successfully_empty_and_cancelled_calendars_replace_previous_rows(self):
        for events in ([], [{"title": "Cancelled: (GYM) Class"}]):
            self.assertEqual(sources.parse_mcmc(json.dumps({"status": "connected", "events": events}), NOW), [])
        with self.assertRaises(ValueError):
            sources.parse_mcmc('{"status":"disconnected","events":[]}', NOW)

    def test_mcmc_missing_timezone_is_not_guessed(self):
        with self.assertRaises(ValueError):
            sources.parse_mcmc(json.dumps({"status": "connected", "events": [{"title": "(GYM) Class", "datetime": "2026-11-30T19:00:00"}]}), NOW)

    def test_mcmc_prayer_relative_title_does_not_promise_conflicting_clock(self):
        row, = sources.parse_mcmc(json.dumps({"status": "connected", "events": [
            {"title": "(Musallah) Discussion After Maghreb", "datetime": "2026-12-04T20:15:00-05:00"}
        ]}), NOW)
        self.assertEqual(row["time"], "After Maghreb — confirm with organizer")
        self.assertIn("clock may differ", row["note"])

    def test_iceb_only_recognized_campus_and_real_date(self):
        card = '''<div class="em-event em-item "><h3 class="em-item-title"><a href="https://www.icebnj.net/events/example/">Example &amp; Discussion</a></h3>
        <div class="em-item-meta-line em-event-date">November 29, 2026</div>
        <div class="em-item-meta-line em-event-time">11:00 am</div>
        <div class="em-item-meta-line em-event-location">402 New Brunswick Ave, East Brunswick, NJ 08816</div></div>'''
        rows = sources.parse_iceb(card, NOW)
        self.assertEqual(rows[0]["title"], "Example & Discussion")
        self.assertEqual(rows[0]["start"], "2026-11-29")
        self.assertEqual(sources.parse_iceb(card.replace("Example &amp; Discussion", "Cancelled Discussion"), NOW), [])
        self.assertEqual(sources.parse_iceb(card.replace("402 New Brunswick Ave", "Unknown location"), NOW), [])
        with self.assertRaises(ValueError):
            sources.parse_iceb(card.replace("November 29", "November 31"), NOW)

    def test_myna_keeps_explicit_cross_year_and_no_fake_precise_venue(self):
        body = '''<h2><a href="/embed/events/aaaaaaaa-bbbb">Winter Camp</a></h2><p>Dec 27, 2026 – Jan 2, 2027</p><p>Livermore, CA</p>
        <h2><a href="/embed/events/cccccccc-dddd">Test Camp</a></h2><p>Dec 31, 2026</p><p>Livermore, CA</p>'''
        rows = sources.parse_myna(body, NOW)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["start"], rows[0]["end"], rows[0]["state"]), ("2026-12-27", "2027-01-02", "CA"))
        self.assertIsNone(rows[0]["coords"])
        self.assertEqual(rows[0]["tz"], "America/Los_Angeles")
        self.assertEqual(sources.parse_myna(body, datetime(2027, 1, 4, tzinfo=timezone.utc)), [])

    def test_conventions_require_current_dates_and_cancellations_remove(self):
        body = "ICNA-MAS Southeast Convention in Duluth Gas South Convention Center 18–20 December 2026"
        self.assertEqual(len(sources.parse_convention("icna-georgia", body, NOW)), 1)
        self.assertEqual(sources.parse_convention("icna-georgia", body + " Convention has been cancelled", NOW), [])
        self.assertEqual(sources.parse_convention("icna-georgia", "ICNA-MAS Southeast Convention has been cancelled.", NOW), [])
        self.assertEqual(sources.parse_convention("icna-georgia", body + " The convention has been rescheduled; new dates will be announced.", NOW), [])
        with self.assertRaises(ValueError):
            sources.parse_convention("icna-georgia", body.replace("2026", "2025"), NOW)
        national = '<div class="elementor-element-fd3062c"><h1>May 29<sup>th</sup> to 31<sup>st</sup>, 2027</h1></div><div class="elementor-element-562567f"><h1>Baltimore<br>Convention Center</h1></div>'
        self.assertEqual(sources.parse_convention("icna-national", national, NOW)[0]["kind"], "national")
        with self.assertRaises(ValueError):
            sources.parse_convention("icna-national", 'Old news: May 29 th to 31 st, 2027 Baltimore Convention Center', NOW)

    def test_robots_disallow_prevents_fetch_and_unknown_hosts_never_requested(self):
        sources._robots.clear()
        with patch.object(sources, "_read", return_value="User-agent: *\nDisallow: /") as read:
            with self.assertRaisesRegex(ValueError, "disallows"):
                sources.read_public("https://mcmcnj.org/wp-json/mcmc/v1/events")
            self.assertEqual(read.call_count, 1)
            with self.assertRaisesRegex(ValueError, "Unreviewed"):
                sources.read_public("https://example.org/events")
            self.assertEqual(read.call_count, 1)
        sources._robots.clear()

    def test_jummah_is_one_friday_with_bounded_validity_and_labelled_roles(self):
        body = "First Jummah English Bayan: 12:00 pm Khutbah: 12:25 pm Iqamah: 12:30 pm Second Jummah English Bayan: 1:00 pm Khutbah: 1:25 pm Iqamah: 1:30 pm"
        row, = sources.parse_jummah("iceb-jummah", body, NOW)
        self.assertEqual(row["start"], "2026-12-04")
        self.assertEqual(row["validUntil"], "2026-12-05")
        self.assertIn("khutbah 12:25 PM", row["time"])
        self.assertIn("iqamah 1:30 PM", row["time"])
        with self.assertRaises(ValueError):
            sources.parse_jummah("iceb-jummah", body.replace("12:25", "25:25"), NOW)
        with self.assertRaises(ValueError):
            sources.parse_jummah("mcmc-jummah", b"Changed document", NOW)


if __name__ == "__main__":
    unittest.main()
