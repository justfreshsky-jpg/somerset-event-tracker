import json
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import discovery as d
from refresh import build_catalog, validate_live_catalog

NOW = datetime(2026, 11, 29, 22, tzinfo=timezone.utc)
VERIFIED = (NOW - timedelta(hours=2)).isoformat()
REGISTRY = {'id': 'example-center', 'name': 'Example Center', 'url': 'https://example.org/',
            'identity_url': 'https://example.org/about', 'reviewed_at': VERIFIED}
EVENT = {'id': 'family-night', 'registry_id': REGISTRY['id'], 'organizer': REGISTRY['name'],
         'url': 'https://tickets.example.org/event/42', 'source_url': REGISTRY['url'],
         'identity_url': REGISTRY['identity_url'], 'evidence_url': 'https://example.org/event/42',
         'title': 'Family Night', 'start': '2026-12-04', 'end': '2026-12-04', 'time': '7:30 PM',
         'tz': 'America/New_York', 'kind': 'local', 'state': 'NJ', 'city': 'Edison',
         'venue': 'Example Center, 1 Main Street', 'coords': [40.5, -74.5],
         'status': 'scheduled', 'verified_at': VERIFIED}
DIRECT = {'id': 'direct', 'name': REGISTRY['name'], 'url': REGISTRY['url'],
          'state': 'NJ', 'tz': 'America/New_York'}


def manifest(events=None):
    return {'version': 1, 'sources': [deepcopy(REGISTRY)], 'candidates': [],
            'events': deepcopy(events if events is not None else [EVENT])}


def rows(events=None, now=NOW):
    return d.validate_manifest(manifest(events), now)


class DiscoveryTests(unittest.TestCase):
    def test_accounted_individual_skip_preserves_fact_age(self):
        import cloud_discovery as cloud
        old=build_catalog([d.SOURCE], lambda *_:rows(), [], NOW)
        for skips, successful, expected in [(1,7,'ok'),(1,6,'partial'),(4,4,'partial')]:
            report={'native_coverage':{'required':8,'successful':successful},'native_mosque_skips':skips}
            with patch.object(cloud,'SKIPPED_MOSQUE_SOURCES',{EVENT['source_url']}),patch.object(cloud,'REPORT',report):
                new=build_catalog([d.SOURCE],lambda *_:[],[old],NOW+timedelta(days=1))
                self.assertEqual(new['sources'][0]['status'],expected)
                self.assertEqual(new['events'][0]['checked'],old['events'][0]['checked'])

    def test_partial_discovery_outage_retains_only_original_unexpired_verification(self):
        before = build_catalog([d.SOURCE], lambda *_: rows(), [], NOW)
        with patch('cloud_discovery.UNAVAILABLE_URLS', {EVENT['evidence_url']}):
            after = build_catalog([d.SOURCE], lambda *_: [], [before], NOW + timedelta(hours=1))
            self.assertEqual(after['events'][0]['checked'], VERIFIED)
            self.assertEqual(after['sources'][0]['status'], 'partial')
            expired = build_catalog([d.SOURCE], lambda *_: [], [before], NOW + timedelta(days=8))
            self.assertEqual(expired['events'], [])
        with patch('cloud_discovery.UNAVAILABLE_URLS', set()):
            withdrawn = build_catalog([d.SOURCE], lambda *_: [], [before], NOW + timedelta(hours=1))
            self.assertEqual(withdrawn['events'], [])

    def test_verified_cancellation_suppresses_failed_direct_copy_and_survives_later_outage(self):
        import cloud_discovery as cloud
        event = dict(EVENT, url=EVENT['evidence_url'])
        old = build_catalog([DIRECT], lambda *_: [event], [], NOW)
        def unavailable(*_):
            raise OSError('fixture unavailable')
        def fetch(source, now):
            return [] if source == d.SOURCE['id'] else unavailable()
        with patch.object(cloud, 'reviewed_identity', return_value={'id': 'example'}), \
             patch.object(cloud, 'CANCELLED_EVENTS', [event]), \
             patch.object(cloud, 'REPORT', {'native_coverage': {'required': 2, 'successful': 1}}):
            cancelled = build_catalog([DIRECT, d.SOURCE], fetch, [old], NOW + timedelta(hours=1))
        self.assertEqual(cancelled['events'], [])
        self.assertEqual([s['status'] for s in cancelled['sources']], ['error', 'partial'])
        self.assertEqual(len(cancelled['cancellations']), 1)
        self.assertEqual(set(cancelled['cancellations'][0]), {'key', 'verified_at', 'expires_at'})
        # An older checked-in snapshot must not resurrect the event if the next
        # discovery read fails, even though its original source timestamp ties.
        with patch.object(cloud, 'CANCELLED_EVENTS', []):
            later = build_catalog([DIRECT, d.SOURCE], unavailable, [old, cancelled], NOW + timedelta(days=1))
        self.assertEqual(later['events'], [])
        self.assertEqual(later['cancellations'], cancelled['cancellations'])
        expired = build_catalog([DIRECT], unavailable, [old, later], NOW + timedelta(days=8))
        self.assertEqual(expired['cancellations'], [])

    def test_direct_cancellation_suppresses_discovery_copy_without_affecting_other_dates(self):
        import cloud_discovery as cloud
        event = dict(EVENT, url=EVENT['evidence_url'])
        other = dict(event, id='different-day', start='2026-12-05', end='2026-12-05')
        other_title = dict(event, id='different-title', title='A different program')
        def fetch(source, now):
            return [dict(event, status='cancelled')] if source == DIRECT['id'] else rows([event, other, other_title])
        with patch.object(cloud, 'reviewed_identity', return_value={'id': 'example'}), \
             patch.object(cloud, 'CANCELLED_EVENTS', []):
            result = build_catalog([DIRECT, d.SOURCE], fetch, [], NOW)
        self.assertEqual([(e['title'], e['start']) for e in result['events']],
                         [('A different program', '2026-12-04'), ('Family Night', '2026-12-05')])
        self.assertEqual(len(result['cancellations']), 1)
        for changes in ({'url': 'https://tickets.example.org/event/42', 'evidence_url': 'https://tickets.example.org/event/42'},
                        {'status': 'postponed'}):
            with self.subTest(changes=changes), patch.object(cloud, 'reviewed_identity', return_value={'id': 'example'}):
                rejected_row = dict(event, status='cancelled')
                rejected_row.update(changes)
                rejected = build_catalog([DIRECT], lambda *_: [rejected_row], [], NOW)
                self.assertEqual(rejected['cancellations'], [])
        with patch.object(cloud, 'reviewed_identity', return_value=None):
            unapproved = build_catalog([DIRECT], lambda *_: [dict(event, status='cancelled')], [], NOW)
        self.assertEqual(unapproved['cancellations'], [])

    def test_cancellation_capacity_fails_closed_instead_of_publishing_invalid_history(self):
        import cloud_discovery as cloud
        history = {'cancellations': [{'key': f'{i:064x}', 'verified_at': VERIFIED,
                                     'expires_at': (NOW + timedelta(days=1)).isoformat()}
                                    for i in range(1000)]}
        event = dict(EVENT, url=EVENT['evidence_url'], status='cancelled')
        with patch.object(cloud, 'reviewed_identity', return_value={'id': 'example'}), \
             self.assertRaisesRegex(ValueError, 'capacity'):
            build_catalog([DIRECT], lambda *_: [event], [history], NOW)
        second = {'cancellations': [dict(history['cancellations'][0], key='f'*64)]}
        with self.assertRaisesRegex(ValueError, 'capacity'):
            build_catalog([], lambda *_: [], [history, second], NOW)

    def test_preserves_identity_evidence_and_real_verification(self):
        event, = rows()
        built = build_catalog([d.SOURCE], lambda *_: [event], [], NOW)
        item, = built['events']
        self.assertEqual(item['organizer'], 'Example Center')
        self.assertEqual(item['checked'], VERIFIED)
        self.assertEqual(item['verified_at'], VERIFIED)
        self.assertEqual(item['expires_at'], (d.instant(VERIFIED) + timedelta(days=7)).isoformat())
        self.assertEqual(item['evidence_url'], EVENT['evidence_url'])
        self.assertEqual(built['sources'][0]['last_success'], VERIFIED)
        self.assertEqual(built['sources'][0]['snapshot_at'], NOW.isoformat())
        validate_live_catalog(built)

    def test_registry_and_candidates_never_become_events(self):
        data = manifest([])
        data['candidates'] = [{'name': 'Potential Center', 'url': 'https://candidate.example.org/events',
                               'discovered_at': VERIFIED}]
        self.assertEqual(d.validate_manifest(data, NOW), [])

    def test_unreviewed_identity_unknown_fields_and_guessed_recurrence_fail(self):
        for update in ({'registry_id': 'unknown'}, {'organizer': 'Different Center'},
                       {'source_url': 'https://other.example.org/'}, {'recurrence': 'weekly'},
                       {'attendee_email': 'do-not-publish@example.org'}, {'tz': 'not/a-zone'},
                       {'start': 'December 4'}, {'verified_at': '2026-11-29T20:00:00'}):
            with self.subTest(update=update), self.assertRaises((ValueError, KeyError)):
                rows([dict(EVENT, **update)])

    def test_safe_cross_host_event_link_and_semantic_query_are_allowed(self):
        event, = rows([dict(EVENT, url='https://tickets.example.org/show?event_id=42')])
        self.assertEqual(event['url'], 'https://tickets.example.org/show?event_id=42')
        self.assertEqual(d.validate_public_url('https://docs.google.com/forms/d/e/public-form/viewform'),
                         'https://docs.google.com/forms/d/e/public-form/viewform')

    def test_private_credential_and_unsafe_urls_are_rejected(self):
        bad = ['http://example.org/e', 'https://user:password@example.org/e', 'https://localhost/e',
               'https://server.internal/e', 'https://127.0.0.1/e', 'https://[::1]/e',
               'https://example.org:444/e', 'https://example.org/%0aheader',
               'https://example.org/e?access_token=secret', 'https://example.org/e#access_token=secret',
               'https://example.org/e?redirect=https://private.internal/',
               'https://drive.google.com/file/d/private/view', 'https://calendar.google.com/calendar/u/0/r',
               'https://docs.google.com/document/d/private/edit', 'https://script.google.com/macros/s/private/exec']
        for url in bad:
            with self.subTest(url=url), self.assertRaises(ValueError):
                d.validate_public_url(url)

    def test_expired_past_cancelled_and_distant_entries_are_not_published(self):
        cases = [{'verified_at': (NOW - timedelta(days=7)).isoformat()}, {'status': 'cancelled'},
                 {'status': 'postponed'}, {'start': '2026-11-01', 'end': '2026-11-01'},
                 {'start': '2027-03-01', 'end': '2027-03-01'}]
        for update in cases:
            with self.subTest(update=update):
                self.assertEqual(rows([dict(EVENT, **update)]), [])
        self.assertEqual(len(rows([dict(EVENT, kind='national', start='2027-05-01', end='2027-05-03')])), 1)
        with self.assertRaises(ValueError):
            rows([dict(EVENT, verified_at=(NOW + timedelta(seconds=1)).isoformat())])

    def test_malformed_stale_entries_are_still_rejected(self):
        with self.assertRaises(ValueError):
            rows([dict(EVENT, verified_at=(NOW - timedelta(days=20)).isoformat(), url='javascript:bad')])

    def test_failed_refresh_keeps_checked_and_snapshot_then_expires(self):
        old = build_catalog([d.SOURCE], lambda *_: rows(), [], NOW)
        def unavailable(*_):
            raise ValueError('Malformed local manifest')
        current = build_catalog([d.SOURCE], unavailable, [old], NOW + timedelta(days=1))
        self.assertEqual(current['events'], old['events'])
        self.assertEqual(current['sources'][0]['snapshot_at'], NOW.isoformat())
        expired = build_catalog([d.SOURCE], unavailable, [old], NOW + timedelta(days=8))
        self.assertEqual(expired['events'], [])
        self.assertIsNone(expired['sources'][0]['last_success'])

    def test_snapshot_revision_selects_new_live_rows_and_successful_empty(self):
        first = build_catalog([d.SOURCE], lambda *_: rows(), [], NOW)
        other = dict(EVENT, id='other-event', title='Other Event', url='https://tickets.example.org/event/43')
        second = build_catalog([d.SOURCE], lambda *_: rows([EVENT, other]), [], NOW + timedelta(hours=1))
        self.assertEqual(first['sources'][0]['last_success'], second['sources'][0]['last_success'])
        def unavailable(*_):
            raise OSError('Unavailable')
        kept = build_catalog([d.SOURCE], unavailable, [first, second], NOW + timedelta(hours=2))
        self.assertEqual(len(kept['events']), 2)
        empty = build_catalog([d.SOURCE], lambda *_: [], [], NOW + timedelta(hours=3))
        kept_empty = build_catalog([d.SOURCE], unavailable, [first, empty], NOW + timedelta(hours=4))
        self.assertEqual(kept_empty['events'], [])
        self.assertEqual(kept_empty['sources'][0]['snapshot_at'], empty['sources'][0]['snapshot_at'])

    def test_current_direct_duplicate_wins_but_unrelated_venues_are_kept(self):
        def build(candidate):
            return build_catalog([DIRECT, d.SOURCE],
                                 lambda source, _: [EVENT] if source == DIRECT['id'] else rows([candidate]), [], NOW)
        self.assertEqual(len(build(EVENT)['events']), 1)
        renamed = dict(EVENT, url=EVENT['url'] + '?utm_source=newsletter', title='Updated wording')
        self.assertEqual(len(build(renamed)['events']), 1)
        separate = dict(EVENT, venue='Other Center, 2 Main Street', url='https://tickets.example.org/event/99')
        self.assertEqual(len(build(separate)['events']), 2)

    def test_fresher_discovery_replaces_failed_direct_duplicate(self):
        old = build_catalog([DIRECT], lambda *_: [EVENT], [], NOW - timedelta(days=2))
        def fetch(source, _):
            if source == DIRECT['id']:
                raise OSError('Unavailable')
            return rows()
        result = build_catalog([DIRECT, d.SOURCE], fetch, [old], NOW)
        self.assertEqual([e['source_id'] for e in result['events']], [d.SOURCE['id']])

    def test_regular_sources_are_not_collapsed_by_new_intake(self):
        second = dict(DIRECT, id='second')
        result = build_catalog([DIRECT, second], lambda *_: [EVENT], [], NOW)
        self.assertEqual(len(result['events']), 2)

    def test_immutable_provenance_and_file_validation(self):
        event, = rows()
        bad = dict(event, expires_at=(NOW + timedelta(days=30)).isoformat())
        with self.assertRaises(ValueError):
            d.published_fields(bad)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'discovery.json'
            path.write_text(json.dumps(manifest()))
            self.assertEqual(d.load_manifest(NOW, path), rows())


if __name__ == '__main__':
    unittest.main()
