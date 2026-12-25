"""Synthetic priority calendars and access policy across a real job handoff."""
from datetime import datetime, timedelta, timezone
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import cloud_discovery
import first_reads as first
import morning_roles
from mosque_affiliations import publication_sources
import health_receipt
import mosque_coverage
import public_sources as public
import refresh

NOW = datetime(2026, 12, 25, 8, 32, tzinfo=timezone.utc)
LATER = NOW + timedelta(seconds=48)
ENV = dict(GITHUB_EVENT_NAME='repository_dispatch', GITHUB_REF='refs/heads/main',
           GITHUB_REPOSITORY='justfreshsky-jpg/somerset-event-tracker',
           GITHUB_SHA='a'*40, GITHUB_RUN_ATTEMPT='1', GITHUB_RUN_ID='123',
           SCHEDULE_EXPRESSION='30 08 * * *', GITHUB_JOB='publish')
INVENTORY = publication_sources(public.SOURCES, NOW)
KEYS = ('ismc', 'mcsc', 'tawheed-edison')
SOURCES = [next(s for s in public.SOURCES if s['id'] == key) for key in KEYS]
HOME, CENTER, HALL = [s['url'] for s in SOURCES]
PAGES = {HOME: "Islamic Society of Monmouth County 1st Jumu'ah 12:30 PM 2nd Jumu'ah 1:30 PM",
         HOME+'event-calendar/': 'No new events', CENTER: 'Muslim Center of Somerset County',
         CENTER+'breakfastclub.html': 'No additional dates', HALL: '6 Kilmer Road',
         HALL+'programs/': 'No new dates'}


class PriorityCalendars(unittest.TestCase):
    def setUp(self):
        for mock in [patch('mosque_affiliations.source_state', return_value='approved'),
                     patch.object(public.time, 'sleep')]:
            mock.start()
            self.addCleanup(mock.stop)

    def publish(self, early=None, late=None, previous=()):
        calls = []
        def read(url, **_):
            if not url.startswith((HOME, CENTER, HALL)):
                raise URLError(TimeoutError())
            calls.append(url)
            override = early if phase == 'early' else late
            if override and url in override:
                value = override[url]
                if isinstance(value, Exception):
                    raise value
                return value
            return 'User-agent: *\nAllow: /' if url.endswith('robots.txt') else PAGES[url]

        with patch.object(public, '_read', side_effect=read):
            phase = 'early'
            raw = first.collect(NOW, ENV)
            phase = 'late'
            with public.publication_access():
                transferred = first.receive(LATER, dict(ENV, FIRST_READS=raw))
                pending = [s for s in SOURCES if s['id'] not in transferred]
                reader = public.collect_direct(pending, LATER, public.fetch_events, time.monotonic()+90)
                result = refresh.build_catalog(SOURCES, reader, previous, LATER, initial=transferred)
        return result, calls, transferred

    def test_priority_calendars_include_friday_and_definitive_empty_scans(self):
        catalog, calls, initial = self.publish()
        self.assertTrue(set(KEYS) <= initial.keys())
        self.assertEqual([x['event_count'] for x in catalog['sources']], [1, 0, 0])
        self.assertTrue(all(s['last_success'] == NOW.isoformat() for s in catalog['sources']))
        self.assertEqual(health_receipt.effective_coverage(catalog['sources'], LATER.isoformat(), ENV),
                         dict(required=3, successful=3))
        self.assertTrue(all(calls.count(page) == 1 for page in PAGES))
        roster = [m for m in mosque_coverage.MOSQUES if m['id'] in KEYS]
        audit = []
        with patch('mosque_affiliations.approved_roster',return_value=roster):
            mosque_coverage.review(LATER, lambda url: audit.append(url) or 'Public feed', sources=catalog['sources'])
        self.assertEqual(audit, [HOME+'feed/'])

    def test_timeout_and_gateway_can_recover_only_after_a_valid_policy(self):
        policy = HALL+'robots.txt'
        result, calls, _ = self.publish({HOME+'robots.txt': URLError(TimeoutError()), policy: 'Bad Gateway'})
        self.assertEqual([s['status'] for s in result['sources']], ['ok']*3)
        self.assertEqual(calls.count(HOME+'robots.txt'), 2)
        self.assertEqual(calls.count(policy), 2)
        self.assertEqual(calls.count(HALL), 1)
        for missing in [HTTPError(policy,404,'missing',{},None), 'User-agent: *\nDisallow: /', 'Bad Gateway']:
            blocked, calls, _ = self.publish({policy:'Bad Gateway'}, {policy:missing})
            self.assertEqual(blocked['sources'][2]['status'], 'error')
            self.assertNotIn(HALL, calls)

    def test_rate_limit_or_challenge_cannot_be_retried_or_credited(self):
        policy = CENTER+'robots.txt'
        for error in (HTTPError(policy,429,'slow',{},None),'Please verify you are human'):
            result, calls, _ = self.publish({policy:error})
            self.assertEqual(calls.count(policy), 1)
            self.assertNotIn(CENTER, calls)
            self.assertEqual(result['sources'][1]['status'],'error')
            self.assertIsNone(result['sources'][1]['last_success'])

    def test_prior_listing_survives_unavailable_friday_without_new_timestamp(self):
        prior, _, _ = self.publish()
        policy = HOME+'robots.txt'
        result, calls, _ = self.publish({policy:HTTPError(policy,429,'slow',{},None)}, previous=[prior])
        self.assertEqual(calls.count(policy),1)
        self.assertEqual(result['events'],prior['events'])
        self.assertEqual(result['sources'][0]['status'],'error')
        self.assertEqual(result['sources'][0]['last_success'],NOW.isoformat())
        self.assertEqual(health_receipt.effective_coverage(result['sources'],LATER.isoformat(),ENV)['successful'],2)

    def test_inconclusive_policy_stops_all_other_readers_until_late_validation(self):
        policy = HALL+'robots.txt'
        with public.publication_access(), patch.object(public, '_read', return_value='Bad Gateway'):
            with self.assertRaises(public.InconclusivePolicy):
                public.read_public(HALL)
            limits = public.read_limits()
        with public.publication_access():
            public.apply_read_limits(limits)
            for url in (HALL, policy):
                with self.assertRaises(public.InconclusivePolicy):
                    public.guarded_get(url, self.fail)

    def test_paired_automatic_checks_only_recover_missing_roles(self):
        # All other sources supply verified empty snapshots. The first
        # publication has three access gaps and incomplete nationwide intake.
        failures = {url+'robots.txt':HTTPError(url+'robots.txt',429,'slow',{},None)
                    for url in (HOME, CENTER, HALL)}
        _, calls, initial = self.publish(failures)
        with patch.dict(cloud_discovery.REPORT, dict(native_coverage=dict(required=1424, successful=1405),
                                                    native_mosque_skips=15), clear=True):
            before = refresh.build_catalog(INVENTORY, lambda *_: [], [], LATER, initial=initial)
        self.assertEqual(health_receipt.effective_coverage(before['sources'], LATER.isoformat(), ENV),
                         dict(required=29, successful=25))
        roster = [m for m in mosque_coverage.MOSQUES if m['id'] in KEYS]
        with patch('mosque_affiliations.approved_roster', return_value=roster):
            audit = mosque_coverage.review(LATER, self.fail, sources=before['sources'])
        self.assertTrue(all(p['status']=='unavailable' for m in audit['mosques'] for p in m['pages']))
        recovery = NOW + timedelta(minutes=35)
        env = dict(ENV, GITHUB_RUN_ID='124', SCHEDULE_EXPRESSION='5 9 * * *')
        entry = dict(run_id='123', attempt='1', event='repository_dispatch', commit=ENV['GITHUB_SHA'],
                     started_at='2026-12-25T08:31:00Z', completed_at='2026-12-25T08:42:00Z',
                     outcome='success', receipt_sha256='b'*64, coverage=dict(required=29,successful=25))
        status = dict(schema=1, stage='public', latest_deployment=entry, scheduled={'2026-12-25':entry})
        earlier = morning_roles.proven_roles(before, status, INVENTORY, recovery, env)
        self.assertEqual(len(earlier),25)
        checked = []
        def recover(key, now):
            checked.append(key)
            return [] if key == 'daily-discovery' else public.fetch_events(key, now)
        def read(url, **kwargs):
            return 'User-agent: *\nAllow: /' if url.endswith('robots.txt') else PAGES[url]
        complete = dict(native_coverage=dict(required=1420,successful=1405), native_mosque_skips=15)
        with public.publication_access(), patch.object(public, '_read', side_effect=read), \
             patch.dict(cloud_discovery.REPORT, complete, clear=True):
            after = refresh.build_catalog(INVENTORY, recover, [before], recovery, earlier=earlier)
        self.assertCountEqual(checked, [*KEYS, 'daily-discovery'])
        self.assertEqual(health_receipt.effective_coverage(after['sources'], recovery.isoformat(), env),
                         dict(required=29, successful=29))
        self.assertEqual([event['source_id'] for event in after['events']], ['ismc'])

    def test_paired_roles_share_one_inconclusive_policy_recheck(self):
        roles = [first.SOURCES[key] for key in ('mcmc','mcmc-jummah')]
        url = roles[0]['url']
        for code in (404, 410, 503):
            with self.subTest(code=code), public.publication_access(), patch.object(public, '_read',
                    side_effect=['Bad Gateway', HTTPError(url,code,'unavailable',{},None),
                                 'User-agent: *\nAllow: /', 'unexpected read']) as read:
                reader = public.collect_direct(roles, NOW, lambda *_:public.read_public(url), time.monotonic()+90)
                self.assertEqual(read.call_count, 2)
                for role in roles:
                    with self.assertRaises((HTTPError,ValueError)):
                        reader(role['id'], NOW)
