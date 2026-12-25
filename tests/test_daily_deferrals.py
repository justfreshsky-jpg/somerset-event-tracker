"""No network. Exercise the discovery reader, retry cache and publication gate together."""
import errno
from datetime import timedelta
from http.client import IncompleteRead
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import json
import unittest

import cloud_discovery as cloud
import discovery_state as retry
import health_receipt
import mosque_affiliations
import refresh
from test_discovery import EVENT, VERIFIED, NOW, d, rows
from test_cloud_discovery import ReviewedFixtures


class DailyDeferralTests(ReviewedFixtures, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.seed, self.page = cloud.page_pair(EVENT)
        self.before = refresh.build_catalog([d.SOURCE], lambda *_: rows(), [], NOW)
        self.candidate = {k: EVENT.get(k, 'quote') for k in retry.CANDIDATE_FIELDS}
        self.candidate['url'] = self.page
        self.calls = []
        self.cached = []
        for name, empty in [('REPORT', {}), ('SKIPPED_MOSQUE_SOURCES', set()), ('FAILED_SCAN_KEYS', set()),
                            ('RESOLVED_URLS', set()), ('UNAVAILABLE_URLS', set()), ('DEFERRED_PAGES', set()), ('DEFERRED_OCCURRENCES', set()), ('PAGE_ISSUES', {}),
                            ('CANCELLED_EVENTS', []), ('PARTIAL_CALENDARS', {})]:
            stub = patch.object(cloud, name, empty)
            stub.start()
            self.addCleanup(stub.stop)

    def publish(self, now, previous, failure=None, *, verify=None, successful=4, down=False, rotated=False):
        def intake(*_):
            cloud.REPORT.update(native_coverage=dict(required=4, successful=successful))
            urls = [self.seed] if rotated else [self.seed, self.page]
            return [({'source_url': self.seed, 'url': url}, now) for url in urls], now, {}
        def read(item, **kwargs):
            self.calls.append(item['url'])
            if down or (failure and item['url'] == self.page):
                raise failure
            return [self.candidate] if verify and item['url'] == self.page else []
        def collect(_, when):
            return cloud.load(when, prior_events=previous['events'], prior_report=previous.get('discovery'))
        with patch.object(cloud, 'native_intake', side_effect=intake), \
             patch.object(cloud, 'newly_approved_observations', return_value=([], {})), \
             patch.object(cloud, 'structured_candidates', side_effect=read), \
             patch.object(cloud, 'verify', side_effect=verify or AssertionError('unexpected retry')), \
             patch.object(mosque_affiliations, 'evidence', return_value=True), \
             patch.object(retry, 'load', return_value=self.cached), patch.object(retry, 'save') as save:
            current = refresh.build_catalog([d.SOURCE], collect, [previous], now)
            self.cached = [retry.entry(e) for e in save.call_args.args[0]]
        current['discovery'] = json.loads(json.dumps(cloud.REPORT))
        refresh.validate_live_catalog(current)
        return current

    def test_defer_rotated_page_and_cache_until_eastern_midnight(self):
        self.cached = retry.merge([(self.candidate, NOW)], [], NOW)
        start = NOW + timedelta(hours=1)
        first = self.publish(start, self.before, URLError(TimeoutError()), rotated=True)
        # UTC has changed, Eastern has not. The prior release alone carries the hold.
        second = self.publish(NOW + timedelta(hours=6, minutes=59), first)
        for catalog in (first, second):
            self.assertEqual(catalog['events'], self.before['events'])
            self.assertEqual(catalog['sources'][0]['last_success'], VERIFIED)
            report = catalog['discovery']
            self.assertEqual(report['deferred_pages'], 1)
            self.assertEqual(report['deferred_candidates'], 1)
            self.assertNotIn('example.org', json.dumps(report))
            self.assertEqual(report['native_coverage'], dict(required=4, successful=4))
            direct = [dict(id=str(i), status='ok', last_success=catalog['generated_at']) for i in range(28)]
            self.assertEqual(health_receipt.effective_coverage(direct + catalog['sources'], catalog['generated_at']),
                             dict(required=29, successful=29))
        self.assertEqual(self.cached[0]['attempts'], 0)
        self.assertIsNone(self.cached[0]['last_attempt'])
        self.assertEqual(self.calls.count(self.page), 1)
        self.assertEqual(self.calls.count(self.seed), 2)
        self.cached = []
        recovered = self.publish(NOW + timedelta(hours=7), second)
        self.assertEqual(self.calls.count(self.page), 2)
        self.assertEqual(recovered['discovery']['deferred_pages'], 0)
        self.assertEqual(recovered['events'], [])  # definitive empty calendar

    def test_no_false_success_for_missing_coverage_parser_errors_or_total_outage(self):
        for error, kwargs in [(TimeoutError(), {'successful': 3}), (TimeoutError(), {'down': True}),
                              (TimeoutError('Discovery deadline'), {}), (AssertionError(), {}),
                              (ValueError('Unexpected organizer redirect'), {})]:
            with self.subTest(error=error, kwargs=kwargs):
                catalog = self.publish(NOW + timedelta(hours=1), self.before, error, **kwargs)
                self.assertEqual(catalog['sources'][0]['status'], 'partial')
                self.assertEqual(catalog['events'][0]['verified_at'], VERIFIED)

    def test_unreachable_network_and_cutoff_body_preserve_exact_facts(self):
        for failure in (URLError(OSError(errno.ENETUNREACH, 'fixture-secret')),
                        OSError(errno.EHOSTUNREACH, 'fixture-secret'), IncompleteRead(b'fixture-secret')):
            current = self.publish(NOW + timedelta(minutes=5), self.before, failure)
            self.assertEqual(current['events'], self.before['events'])
            self.assertEqual(current['sources'][0]['status'], 'ok')
            self.assertEqual(current['discovery']['deferred_pages'], 1)
            self.assertNotIn('fixture-secret', json.dumps(current['discovery']))

    def test_unknown_failures_stay_partial_and_diagnostics_are_counts_only(self):
        for failure, reason in [(OSError(errno.EIO, 'fixture-secret'), 'transport_unclassified'),
                                (ValueError('fixture-secret'), 'rejected_lead'),
                                (AssertionError('fixture-secret'), 'verification_error'),
                                (ValueError('Incomplete calendar export'), 'incomplete_calendar'),
                                (cloud.IncompleteCalendar('BEGIN:VCALENDAR\nfixture-secret', None), 'calendar_cutoff'),
                                (ValueError('Public response too large'), 'response_too_large'),
                                (TimeoutError('Discovery deadline'), 'budget_exhausted')]:
            current = self.publish(NOW + timedelta(minutes=5), self.before, failure)
            self.assertEqual(current['sources'][0]['status'], 'partial')
            self.assertEqual(current['discovery']['unresolved_reasons'], {reason: 1})
            self.assertNotIn('fixture-secret', json.dumps(current['discovery']))
            self.assertNotIn('example.org', json.dumps(current['discovery']))

    def test_approval_hold_and_unscanned_source_cannot_use_old_token(self):
        first = self.publish(NOW + timedelta(minutes=2), self.before, HTTPError(self.page, 429, '', {}, None))
        self.assertEqual(first['sources'][0]['status'], 'ok')
        with patch.dict(mosque_affiliations.REGISTRY['mosques'][-1], _approval_hold=True):
            failed = self.publish(NOW + timedelta(minutes=5), first, TimeoutError())
            self.assertEqual(failed['sources'][0]['status'], 'partial')
            self.assertEqual(failed['discovery']['deferred_pages'], 0)
        self.assertFalse(cloud.DailyDeferrals(NOW + timedelta(minutes=6), [], first['discovery'])
                         .unavailable(self.candidate))

    def test_verification_outage_never_extends_validity_and_next_day_rechecks(self):
        first = self.publish(NOW + timedelta(hours=1), self.before, verify=ConnectionResetError())
        self.assertEqual(first['events'][0]['expires_at'], self.before['events'][0]['expires_at'])
        self.assertEqual(first['sources'][0]['status'], 'ok')
        self.assertEqual(self.cached[0]['attempts'], 1)
        second = self.publish(NOW + timedelta(hours=2), first)
        self.assertEqual(self.cached[0]['attempts'], 1)
        self.assertEqual(self.calls.count(self.page), 1)
        current = self.publish(NOW + timedelta(days=1), second,
                               verify=lambda _, t: rows([dict(EVENT, verified_at=t.isoformat())], t))
        self.assertEqual(current['events'][0]['verified_at'], current['generated_at'])
        self.assertEqual(self.cached, [])
        expired = self.publish(NOW + timedelta(days=8), current, TimeoutError())
        self.assertEqual(expired['events'], [])

    def test_canonical_subpath_uses_current_successful_seed_only(self):
        import hashlib
        self.seed='https://example.org/masjid/'
        item={'source_url':self.seed,'url':self.page}
        cloud.REPORT['native_coverage']={'successful':4, 'required':4}
        scope=cloud.DailyDeferrals(NOW,[(item,NOW)],None)
        self.assertTrue(scope.unavailable(item,TimeoutError()))
        for url in [self.seed,self.seed.rstrip('/')]:
            with patch.object(cloud,'FAILED_SCAN_KEYS',{hashlib.sha256(url.encode()).hexdigest()[:16]}):
                scope=cloud.DailyDeferrals(NOW,[(item,NOW)],None)
                self.assertFalse(scope.unavailable(item,TimeoutError()))

    def test_mixed_calendar_credits_only_known_eligible_network_deferral(self):
        other=dict(self.candidate,title='Other class',start='2026-12-06',end='2026-12-06')
        other_row=dict(EVENT,id='new-entry',title='Other class',start='2026-12-06',end='2026-12-06')
        self.cached=retry.merge([(other,NOW)],[],NOW)
        def check(item,now):
            if item['title']==EVENT['title']:
                raise ConnectionResetError()
            return rows([dict(other_row,verified_at=now.isoformat())],now)
        before=refresh.build_catalog([d.SOURCE],lambda *_:rows([dict(EVENT,url=self.page)]),[],NOW)
        result=self.publish(NOW+timedelta(minutes=3),before,verify=check)
        self.assertEqual({e['title']:e['checked'] for e in result['events']},
                         {'Family Night':VERIFIED,'Other class':result['generated_at']})
        self.assertEqual(result['discovery']['partial_calendars'],1)
        self.assertEqual(result['discovery']['deferred_pages'],0)
        self.assertEqual(result['sources'][0]['status'],'ok')
        self.assertEqual(result['discovery']['deferred_occurrences'],1)

    def test_complete_calendar_cancellation_withdraws_prior_but_truncation_cannot(self):
        url = self.seed+'calendar.ics'
        lead = dict(source_url=self.seed,url=url)
        before = refresh.build_catalog([d.SOURCE],lambda *_:rows([dict(EVENT,evidence_url=url,url=url)]),[],NOW)
        notice = ('BEGIN:VCALENDAR\r\nMETHOD:CANCEL\r\nBEGIN:VEVENT\r\nSUMMARY:Family Night\r\n'
                  'DTSTART:20261204T190000Z\r\nEND:VEVENT\r\nEND:VCALENDAR')
        when = NOW+timedelta(minutes=3)
        for body,count in [(notice,0),(notice.replace('END:VEVENT',''),1)]:
            with self.subTest(count=count), patch.object(cloud,'native_intake',return_value=([(lead,when)],when,{})), \
                 patch.object(cloud,'newly_approved_observations',return_value=([],{})), \
                 patch.object(cloud,'supplemental_pages',return_value=[]), \
                 patch.object(cloud,'_cached_page',return_value=body), \
                 patch.object(retry,'load',return_value=[]),patch.object(retry,'save'):
                current=refresh.build_catalog([d.SOURCE],lambda _,t:cloud.load(t),[before],when)
                self.assertEqual(len(current['events']),count)
                self.assertEqual(current['sources'][0]['status'],'partial' if count else 'ok')
