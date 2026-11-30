import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discovery_state as s

NOW = datetime(2026, 11, 29, 22, tzinfo=timezone.utc)
EVENT = dict(organizer='Example Center', source_url='https://example.org/',
             identity_url='https://example.org/events', evidence_url='https://example.org/family',
             url='https://example.org/family', title='Family Night', start='2026-12-04', end='2026-12-04',
             time='7 PM', tz='America/New_York', kind='local', state='NJ', city='Edison', venue='Example Hall',
             title_quote='Family Night', date_quote='December 4, 2026',
             venue_quote='Example Hall in Edison, NJ', time_quote='7 PM')


class RetryTests(unittest.TestCase):
    def test_retry_survives_intake_rotation_and_expires_without_new_research(self):
        entries = s.merge([(EVENT, NOW)], [], NOW)
        saved = s.record(entries, ['source_unavailable'], NOW)
        retried = s.merge([], saved, NOW + timedelta(days=6))
        self.assertEqual(retried[0]['last_seen'], NOW.isoformat())
        self.assertEqual(retried[0]['attempts'], 1)
        saved_again = s.record(retried, ['evidence_missing'], NOW + timedelta(days=6))
        self.assertEqual(s.merge([], saved_again, NOW + timedelta(days=7)), [])

    def test_same_old_row_does_not_renew_research_but_new_observation_does(self):
        saved = s.record(s.merge([(EVENT, NOW)], [], NOW), ['identity_unconfirmed'], NOW)
        later = NOW + timedelta(days=6)
        unchanged = s.merge([(EVENT, NOW)], saved, later)
        self.assertEqual(unchanged[0]['last_seen'], NOW.isoformat())
        changed = s.merge([(dict(EVENT, time='8 PM', time_quote='8 PM'), later)], saved, later)
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0]['candidate']['time'], '8 PM')
        self.assertEqual(changed[0]['first_seen'], NOW.isoformat())
        self.assertEqual(changed[0]['last_seen'], later.isoformat())
        self.assertEqual(changed[0]['attempts'], 1)

    def test_new_research_gets_capacity_before_old_retries(self):
        old = [(dict(EVENT, title=f'Old event {n}'), NOW) for n in range(80)]
        saved = s.record(s.merge(old, [], NOW), ['source_unavailable'] * 80, NOW)
        newer = NOW + timedelta(hours=1)
        result = s.merge([(EVENT, newer)], saved, newer)
        self.assertEqual(len(result), 80)
        self.assertEqual(result[0]['candidate']['title'], EVENT['title'])

    def test_verified_and_permanently_invalid_candidates_leave_queue(self):
        entries = s.merge([(dict(EVENT, title=str(n)), NOW) for n in range(3)], [], NOW)
        self.assertEqual(s.record(entries, ['accepted', 'invalid_candidate', 'dedicated_adapter'], NOW), [])
        with self.assertRaises(ValueError):
            s.record(entries, ['raw private exception'], NOW)

    def test_only_bounded_public_candidate_schema_can_be_persisted(self):
        unsafe = [dict(EVENT, attendee_email='private@example.org'),
                  dict(EVENT, source_url='https://script.google.com/macros/private/exec'),
                  dict(EVENT, source_url='https://example.org/?token=secret'),
                  dict(EVENT, title='x' * 161)]
        self.assertEqual(s.merge([(item, NOW) for item in unsafe], [], NOW), [])
        self.assertEqual(s.merge([(EVENT, NOW + timedelta(seconds=1))], [], NOW), [])
        self.assertFalse(str(s.STATE_PATH).startswith(str(Path(__file__).resolve().parents[1] / 'site')))

    def test_round_trip_and_corrupt_cache_is_disposable(self):
        pending = s.record(s.merge([(EVENT, NOW)], [], NOW), ['evidence_missing'], NOW)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state.json'
            s.save(pending, path)
            self.assertEqual(s.load(path), pending)
            raw = json.loads(path.read_text())
            raw['pending'][0]['candidate']['private_notes'] = 'do not persist'
            path.write_text(json.dumps(raw))
            self.assertEqual(s.load(path), [])
            path.write_text('{broken')
            self.assertEqual(s.load(path), [])


if __name__ == '__main__':
    unittest.main()
