"""Offline release and ordinary-run fixtures. Never contact a live source."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import first_reads as early
import health_receipt
import public_sources as ps
import refresh


ENV = dict(GITHUB_REPOSITORY='justfreshsky-jpg/somerset-event-tracker', GITHUB_SHA='d'*40,
           GITHUB_REF='refs/heads/main', GITHUB_RUN_ATTEMPT='1', GITHUB_RUN_ID='114',
           GITHUB_EVENT_NAME='repository_dispatch', SCHEDULE_EXPRESSION='30 08 * * *')
NOW = datetime(2027, 1, 1, 8, 32, tzinfo=timezone.utc)
HOST = 'https://isbri.org/'
PRAYER = HOST+'services/prayers/'
HUNTER = 'https://www.ichcnj.org/'
KEYS = {'isbr', 'ichc'}
SOURCES = [s for s in ps.SOURCES if s['id'] in KEYS]


class PriorityMosques(TestCase):
    def setUp(self):
        self.calls = Counter()
        self.failures = {}
        self.year = 2027
        self.enterContext(patch.object(ps.time, 'sleep'))
        self.enterContext(patch.object(ps, '_read', side_effect=self.read))
        self.enterContext(patch('mosque_affiliations.source_state',return_value='approved'))

    def read(self, url, **kwargs):
        self.calls[url] += 1
        if self.failures.get(url):
            raise self.failures[url].pop(0)
        if url.endswith('/robots.txt'):
            return 'User-agent: *\nAllow: /'
        if url == PRAYER:
            return 'Islamic Society of Basking Ridge Jummah Prayer First Adhan: 1:05 PM Khutbah: 1:10 PM – Iqamah: 1:35 PM'
        if url == HUNTER:
            return f'Islamic Center of Hunterdon County schedule for ichc {self.year} Sunday: 10:00 am Adult Arabic Classes Monday: Tuesday: Thursday: Imam Salman'
        return 'Calendar'

    def collect(self, at=NOW, env=ENV):
        raw = early.collect(at, env)
        received = early.receive(at+timedelta(seconds=50),dict(env,FIRST_READS=raw,GITHUB_JOB='publish'))
        self.assertTrue(KEYS <= received.keys())
        return received

    def test_new_year_schedule_and_friday_have_same_run_proof(self):
        for event in ('push','repository_dispatch'):
            env=dict(ENV, GITHUB_EVENT_NAME=event)
            with ps.publication_access():
                data=self.collect(env=env)
                stamp=NOW+timedelta(seconds=50)
                result=refresh.build_catalog(SOURCES,self.fail,[],stamp,initial=data)
                self.assertEqual(health_receipt.effective_coverage(result['sources'],stamp.isoformat(),env),
                                 {'required':2,'successful':2})
                self.assertTrue(any(e['url']==PRAYER for e in result['events']))
                self.assertTrue(any(e['url']==HUNTER for e in result['events']))
                self.assertTrue(all(e['start'].startswith('2027-') for e in result['events']))
            self.assertEqual(self.calls[HUNTER+'robots.txt'],1)
            self.assertEqual(self.calls[PRAYER],1)
            self.calls.clear()
        self.year=2026
        self.assertEqual(self.collect()['ichc'][2],[])

    def test_robots_rate_limit_blocks_all_reads_and_keeps_expiry(self):
        prior=refresh.build_catalog(SOURCES,self.fail,[],NOW,initial=self.collect())
        self.calls.clear()
        policy=HUNTER+'robots.txt'
        self.failures[policy]=[HTTPError(policy,429,'limited',{},None)]
        later=NOW+timedelta(hours=2)
        raw=early.collect(later,ENV)
        with ps.publication_access():
            data=early.receive(later+timedelta(seconds=50),dict(ENV,FIRST_READS=raw,GITHUB_JOB='publish'))
            self.assertIsNone(data['ichc'][2])
            with self.assertRaises(HTTPError):
                ps.read_public(HUNTER)
            result=refresh.build_catalog(SOURCES,self.fail,[prior],later+timedelta(minutes=1),initial=data)
        self.assertEqual(self.calls[policy],1)
        self.assertEqual(self.calls[HUNTER],0)
        original=[e for e in prior['events'] if e['source_id']=='ichc']
        self.assertTrue(original)
        self.assertEqual([e for e in result['events'] if e['source_id']=='ichc'],original)
        self.assertEqual(next(s for s in result['sources'] if s['id']=='ichc')['status'],'error')

    def test_gateway_only_failed_path_once_not_entire_calendar(self):
        extra=HOST+'events/'
        for url in (PRAYER,extra):
            self.failures[url]=[HTTPError(url,502,'gateway',{},None)]
            self.assertTrue(self.collect()['isbr'][2])
            self.assertEqual(self.calls[url],2)
            self.assertEqual(self.calls[HOST+'robots.txt'],1)
            self.assertEqual(self.calls[extra if url==PRAYER else PRAYER],1)
            self.calls.clear()
        self.failures[PRAYER]=[HTTPError(PRAYER,502,'gateway',{},None)]*2
        self.assertIsNone(self.collect()['isbr'][2])
        self.assertEqual(self.calls[PRAYER],2)

    def test_stops_and_retry_after_cannot_turn_into_gateway_retries(self):
        for url,code,headers in [(HOST+'robots.txt',502,{}),(PRAYER,502,{'Retry-After':'60'}),
                                 (PRAYER,403,{}),(PRAYER,429,{}),(PRAYER,401,{})]:
            self.calls.clear()
            self.failures[url]=[HTTPError(url,code,'stop',headers,None)]
            self.assertIsNone(self.collect()['isbr'][2])
            self.assertEqual(self.calls[url],1)
        with self.assertRaises(ValueError):
            early.facts('isbr',[dict(url=PRAYER+'?redirect=bad')],NOW.isoformat())

    def test_only_one_gateway_retry_in_total_and_only_with_time(self):
        extra=HOST+'events/'
        self.failures={url:[HTTPError(url,502,'gateway',{},None)] for url in (PRAYER,extra)}
        self.assertIsNone(self.collect()['isbr'][2])
        self.assertEqual((self.calls[PRAYER],self.calls[extra]),(2,1))
        self.calls.clear()
        self.failures[PRAYER]=[HTTPError(PRAYER,502,'gateway',{},None),TimeoutError()]
        self.assertIsNone(self.collect()['isbr'][2])
        self.assertEqual(self.calls[PRAYER],2)
        self.calls.clear()
        with patch.object(ps.time,'monotonic',return_value=100) as clock, ps.publication_access(single_attempt=True):
            clock.return_value=151
            self.failures[PRAYER]=[HTTPError(PRAYER,502,'gateway',{},None)]
            with self.assertRaises(HTTPError):
                ps.fetch_events('isbr',NOW)
            self.assertEqual(self.calls[PRAYER],1)

    def test_full_annual_schedule_fits_with_other_roles_and_stays_within_year(self):
        from central_mosques import MOSQUES
        m=next(m for m in MOSQUES if m['id']=='ichc')
        blocks=' '.join(s['day']+': '+' '.join(clock+' '+title for title,clock in s['programs'])
                        for s in m['weekly_sections'])
        schedule=m['identity']+' schedule for ichc 2027 '+blocks+' Imam Salman'
        with patch.object(ps,'read_public',side_effect=lambda url:schedule if url==HUNTER else self.read(url)):
            received=self.collect()
        self.assertEqual(len(received['ichc'][2]),35)
        self.assertEqual(len(received['isbr'][2]),1)
