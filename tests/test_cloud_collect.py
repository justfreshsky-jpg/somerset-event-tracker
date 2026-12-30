import base64
from copy import deepcopy
from contextlib import contextmanager
from email.message import Message
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import ssl
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

import cloud_collect as c
import cloud_discovery as intake
from health_status import ApiError, publish_files, REPOSITORY

UTC = timezone.utc
NOW = datetime(2026, 12, 2, 7, 15, tzinfo=UTC)
ENV = dict(GITHUB_REPOSITORY=REPOSITORY, GITHUB_REF='refs/heads/main', GITHUB_RUN_ID='321',
           GITHUB_RUN_ATTEMPT='1', GITHUB_EVENT_NAME='schedule', GITHUB_SHA='a'*40,
           SCHEDULE_EXPRESSION='0 5 * * *')
RUN = dict(id=321, run_attempt=1, event='schedule', head_sha='a'*40, head_branch='main',
           path='.github/workflows/pages.yml', created_at='2026-12-02T05:00:00Z',
           run_started_at='2026-12-02T05:01:00Z')
BATCH = {'version': 2, 'events': [], 'candidates': [], 'gaps': []}
RESULT = {'batch': BATCH, 'coverage': {'required': 25, 'successful': 25}}


class DiscoveryTests(unittest.TestCase):
    def test_whole_approved_inventory_above_target_gets_one_daily_scan_per_site(self):
        profiles = [dict(id=f'fixture-{i}', approval_state='approved', _directory_profile=True,
                         official_host=f'fixture-{i}.org', source_urls=[f'https://fixture-{i}.org/'],
                         reviewed_at='2026-11-30', expires_at='2027-02-28T00:00:00Z')
                    for i in range(2001)]
        called = []
        def scan(url, deadline):
            called.append(url)
            return [dict(source_url=url, url=url+str(i)) for i in range(3)]
        with patch('mosque_affiliations.REGISTRY', {'mosques':profiles}), patch('mosque_affiliations.ORGANIZERS', []):
            urls = c.seeds(NOW)
            result = c.collect(urls, scan)
            self.assertCountEqual(called, [profile['source_urls'][0] for profile in profiles])
            self.assertEqual(len(result['batch']['candidates']), 6003)
            self.assertEqual(result['coverage'], {'required':2001, 'successful':2001})
            self.assertEqual(c.include_identity_roles(result, NOW)['coverage'], {'required':4002, 'successful':4002})


    def manual_fixture(self):
        env = dict(ENV, GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_RUN_ID='322', SCHEDULE_EXPRESSION='')
        run = dict(RUN, id=322, event='workflow_dispatch', created_at='2026-12-02T14:00:00Z',
                   run_started_at='2026-12-02T14:01:00Z')
        now = datetime(2026, 12, 2, 14, 10, tzinfo=UTC)
        result = deepcopy(RESULT)
        result['batch']['candidates'] = [{'source_url':'https://example.org/', 'url':'https://example.org/events'}]
        return env, run, now, result

    def test_only_transient_transport_gets_one_late_read_before_skips(self):
        from collections import Counter
        outcomes = [TimeoutError(), URLError(ConnectionResetError()), HTTPError('', 403, '', {}, None),
                    HTTPError('', 429, '', {}, None), ssl.SSLError(), ValueError('Unreadable robots policy'),
                    TimeoutError('Discovery deadline'), None]
        urls = ['https://site%d.example.org/' % i for i in range(len(outcomes))]
        calls = Counter()
        def fetch(url, deadline):
            calls[url] += 1
            error = outcomes[urls.index(url)]
            if error and calls[url] == 1:
                raise error
            return [{'source_url': url, 'url': url}]
        with patch.object(c.time, 'sleep'):
            result = c.collect(urls, fetch, late_transport=True)
        self.assertEqual([calls[u] for u in urls], [2,2,1,1,1,1,1,1])
        self.assertEqual(result['coverage'], {'required':8,'successful':3})
        self.assertEqual(len(result['batch']['gaps']), 5)
        calls.clear()
        c.collect(urls, fetch, budget=10, late_transport=True)
        self.assertTrue(all(calls[url] == 1 for url in urls))

    def test_mark_and_defer_only_individual_approved_mosque_reads(self):
        import mosque_affiliations as m
        from unittest.mock import patch
        good='https://fixture.example/events'
        national='https://national.example/'
        def unavailable(url, deadline):
            raise TimeoutError()
        result=c.collect([good,national],unavailable)
        with patch.object(m,'REGISTRY',{'mosques':[{'official_host':'fixture.example'}]}), patch.object(m,'approved',return_value=True):
            c.mark_mosque_skips(result,NOW)
        self.assertEqual(c.skipped_sources(result['batch']),{good})
        self.assertEqual(result['coverage'],{'required':2,'successful':0})
        calls=[]
        def recovered(url,deadline):
            calls.append(url)
            return []
        c.recover_collection(result,[good,national],recovered)
        self.assertEqual(calls,[national])
        calls.clear()
        tomorrow=c.collect([good,national],recovered)
        self.assertCountEqual(calls,[good,national])
        self.assertEqual(tomorrow['coverage']['successful'],2)

    def test_publication_can_recover_only_verified_size_gaps(self):
        urls = ['https://site%d.example.org/' % i for i in range(5)]
        def gap(kind, i):
            return kind + ':' + hashlib.sha256(urls[i].encode()).hexdigest()[:16]
        batch = dict(BATCH, candidates=[dict(url=u, source_url=u) for u in urls],
                     gaps=[gap('size_limit', 0), gap('size_limit', 1), gap('size_limit', 2),
                           gap('mosque_skip_timeout', 3)])
        coverage = dict(required=10, successful=6)
        status, files = c.proof({}, RUN, ENV, NOW, dict(batch=batch, coverage=coverage))
        def read(url):
            return files[url.rsplit('/', 1)[1]]
        seen = []
        def check(url, deadline, defer):
            seen.append(url)
            if url == urls[1]:
                raise HTTPError(url, 403, 'blocked', {}, None)
            return [dict(source_url=url, url=url), dict(source_url=url, url=url+'event')]
        with patch.object(c, 'seeds', return_value=urls[:2]), patch.object(c, 'scan', check), \
                patch.object(intake, 'REPORT', {}), patch.object(intake, 'FAILED_SCAN_KEYS', set()), \
                patch.object(intake, 'SKIPPED_MOSQUE_SOURCES', set()):
            rows, _, gaps = intake.native_intake(NOW, read, ENV)
            self.assertCountEqual(seen, urls[:2])
            self.assertIn(urls[0]+'event', [item['url'] for item, _ in rows])
            self.assertEqual(intake.REPORT['native_receipt_coverage'], coverage)
            self.assertEqual(intake.REPORT['native_coverage'], dict(required=10, successful=7))
            self.assertEqual(intake.REPORT['native_mosque_skips'], 1)
            # Both the 403 and revoked approval block reads without earning credit.
            self.assertEqual(intake.SKIPPED_MOSQUE_SOURCES, set(urls[1:4]))
            with patch('mosque_affiliations.REGISTRY', {'mosques': [
                dict(_directory_profile=True, source_urls=[urls[1]],
                     reviewed_at=NOW.isoformat())]}), patch('mosque_affiliations.approved', return_value=True), \
                    patch('cloud_collect.collect') as again:
                self.assertEqual(intake.newly_approved_observations(NOW, datetime(2026, 12, 2, 6, tzinfo=UTC), rows), ([], {}))
                again.assert_not_called()
            self.assertEqual(sum(gaps.values()), 3)
            self.assertNotIn(gap('size_limit',0).split(':')[1], intake.FAILED_SCAN_KEYS)
            self.assertIn(gap('size_limit',1).split(':')[1], intake.FAILED_SCAN_KEYS)
            files['discovery-batch.json'] += ' '
            with self.assertRaisesRegex(ValueError, 'batch mismatch'):
                intake.native_intake(NOW, read, ENV)
            self.assertEqual(len(seen), 2)

    def test_reviewed_redirect_restarts_at_approved_seed_only(self):
        root = 'https://bothellmosque.org/'
        other = 'https://example.org/'
        urls = [root,other]
        original = dict(BATCH, candidates=[dict(url=u,source_url=u) for u in urls],
                        gaps=['redirect_rejected:'+hashlib.sha256(u.encode()).hexdigest()[:16] for u in urls])
        coverage = dict(required=4, successful=2)
        for approved, failed in ((False,False),(True,True),(True,False)):
            seen = []
            def check(url, deadline, defer):
                seen.append(url)
                if failed:
                    raise ValueError('Unexpected organizer redirect')
                return [dict(source_url=url,url=url+'calendar')]
            with patch.object(c,'seeds',return_value=urls if approved else [other]), patch.object(c,'scan',check):
                result = intake.recover_size_limits(original,coverage,NOW)
                self.assertEqual(seen,[root] if approved else [])
                self.assertEqual(result['coverage']['successful'], 3 if approved and not failed else 2)

    def test_las_vegas_page_has_exact_limit(self):
        from source_policy import organizer_page_limit
        root = 'https://www.masjidassaburlv.com/'
        self.assertEqual(organizer_page_limit(root),3_000_000)
        for url in (root+'robots.txt',root+'events',root.replace('www.', '')):
            self.assertEqual(organizer_page_limit(url),2_000_000)

    def test_limit_rechecks_are_bounded_and_preserve_unfinished_roles(self):
        urls = ['https://site%d.example.org/' % i for i in range(10)]
        keys = [hashlib.sha256(url.encode()).hexdigest()[:16] for url in urls]
        batch = dict(BATCH, candidates=[dict(url=url, source_url=url) for url in urls],
                     gaps=['size_limit:'+key for key in keys])
        batch['candidates'][-1]['url'] += 'other'
        coverage = dict(required=20, successful=9)  # one additional missing identity
        original = deepcopy(batch)
        def check(url, deadline, defer):
            if url == urls[1]:
                raise ValueError('Discovery page too large')
            return [dict(source_url=url, url=url)]
        with patch.object(c, 'seeds', return_value=urls), patch.object(c, 'scan', check):
            updated = intake.recover_size_limits(batch, coverage, NOW)
            self.assertEqual(updated['coverage'], dict(required=20, successful=16))
            self.assertEqual(batch, original)
            self.assertEqual(coverage['successful'], 9)
            self.assertCountEqual(updated['batch']['gaps'], ['size_limit:'+keys[i] for i in (1,8,9)])
        with patch.object(c, 'seeds', return_value=[urls[-1]]), patch.object(c, 'scan') as blocked:
            self.assertEqual(intake.recover_size_limits(batch, coverage, NOW)['coverage'], coverage)
            blocked.assert_not_called()

    def test_manual_proof_leaves_scheduled_evidence_and_batch_untouched(self):
        scheduled, automatic_files = c.proof({}, RUN, ENV, NOW, RESULT)
        env, run, now, result = self.manual_fixture()
        manual, files = c.proof(scheduled, run, env, now, result, manual=True)
        self.assertEqual(manual['scheduled'], scheduled['scheduled'])
        self.assertEqual(manual['latest_manual']['event'], 'workflow_dispatch')
        self.assertEqual(manual['latest_manual']['run_id'], '322')
        self.assertEqual(set(files), {'discovery.json', 'discovery-manual-batch.json'})
        self.assertNotIn('discovery-batch.json', files)
        self.assertEqual(manual['latest_manual']['receipt_sha256'], hashlib.sha256(files['discovery-manual-batch.json'].encode()).hexdigest())
        with self.assertRaisesRegex(ValueError, 'already recorded'):
            c.proof(manual, run, env, now, result, manual=True)
        # The existing atomic writer preserves every file absent from its update.
        combined = dict(automatic_files, **files)
        requested = []
        def read(url):
            name=urlsplit(url).path.rsplit('/',1)[-1]; requested.append(url); return combined[name]
        self.assertEqual(len(intake.native_intake(now, read, env)[0]), 1)
        self.assertEqual(requested, [intake.NATIVE_BASE+'discovery.json?run=322', intake.NATIVE_BASE+'discovery-manual-batch.json?run=322'])
        for event in ('schedule', 'push'):
            requested.clear()
            self.assertEqual(intake.native_intake(now, read, dict(ENV, GITHUB_EVENT_NAME=event))[0], [])
            self.assertEqual(requested, [intake.NATIVE_BASE+'discovery.json', intake.NATIVE_BASE+'discovery-batch.json'])

    def test_code_release_can_recheck_todays_recovery_without_granting_scheduled_credit(self):
        env, run, now, result = self.manual_fixture()
        status, files = c.proof({},run,env,now,result,manual=True)
        push = dict(env, GITHUB_EVENT_NAME='push', GITHUB_TOKEN='fixture')
        workflow = dict(run, repository={'full_name':REPOSITORY},status='completed',conclusion='success')
        def fetch(url):
            return files[url.rsplit('/',1)[-1]]
        with patch('health_status.api_client',return_value=lambda method,path:workflow):
            rows, started, _ = intake.native_intake(now,fetch,push)
            self.assertTrue(rows)
            self.assertEqual(started, datetime.fromisoformat(run['run_started_at'].replace('Z','+00:00')))
            for event in ('schedule','repository_dispatch'):
                with self.assertRaises((KeyError,ValueError)):
                    intake.native_intake(now,fetch,dict(push,GITHUB_EVENT_NAME=event))
            workflow['conclusion']='failure'
            with self.assertRaises(ValueError):
                intake.native_intake(now,fetch,push)
        self.assertEqual(status['scheduled'],{})

    def test_manual_proof_rejects_wrong_api_identity_or_rerun(self):
        env, run, now, result = self.manual_fixture()
        for changed_env in (dict(env,GITHUB_RUN_ATTEMPT='2'), dict(env,GITHUB_SHA='b'*40),
                            dict(env,GITHUB_EVENT_NAME='schedule'), dict(env,GITHUB_REF='refs/heads/feature'),
                            dict(env,GITHUB_REPOSITORY='other/repo')):
            with self.subTest(env=changed_env), self.assertRaises(ValueError):
                c.proof({},run,changed_env,now,result,manual=True)
        with self.assertRaises(ValueError):
            c.proof({},dict(run,event='schedule'),env,now,result,manual=True)
        with self.assertRaises(ValueError):
            c.proof({},run,env,datetime(2026,12,3,6,tzinfo=UTC),result,manual=True)

    def test_manual_consumer_rejects_replay_and_never_repairs_automatic_proof(self):
        env, run, now, result = self.manual_fixture()
        status, files = c.proof({},run,env,now,result,manual=True)
        def read(url): return files[urlsplit(url).path.rsplit('/',1)[-1]]
        for changes in ({'GITHUB_RUN_ID':'323'}, {'GITHUB_RUN_ATTEMPT':'2'}, {'GITHUB_SHA':'b'*40},
                        {'GITHUB_REF':'refs/heads/feature'}, {'GITHUB_REPOSITORY':'other/repo'},
                        {'GITHUB_EVENT_NAME':'schedule'}, {'GITHUB_EVENT_NAME':'push'}):
            with self.subTest(changes=changes), self.assertRaises((ValueError,KeyError)):
                intake.native_intake(now,read,dict(env,**changes))
        bad=dict(files,**{'discovery-manual-batch.json':files['discovery-manual-batch.json']+' '})
        with self.assertRaisesRegex(ValueError,'mismatch'):
            intake.native_intake(now,lambda url:bad[urlsplit(url).path.rsplit('/',1)[-1]],env)
        for changes in ({'event':'schedule'}, {'outcome':'failure'}, {'started_at':'2026-12-01T14:01:00Z'}):
            altered=deepcopy(status); altered['latest_manual'].update(changes)
            bad=dict(files,**{'discovery.json':json.dumps(altered)})
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                intake.native_intake(now,lambda url:bad[urlsplit(url).path.rsplit('/',1)[-1]],env)
        for run_id in ('', '0', '322&other=1', '9'*21, None):
            with self.subTest(run_id=run_id), self.assertRaisesRegex(ValueError,'run ID'):
                intake.native_intake(now,lambda url:self.fail('Invalid ID must not reach the network'),dict(env,GITHUB_RUN_ID=run_id))

    def test_next_automatic_proof_preserves_separate_manual_record(self):
        env, run, _, result = self.manual_fixture()
        run=dict(run,created_at='2026-12-02T04:00:00Z',run_started_at='2026-12-02T04:01:00Z')
        manual, _=c.proof({},run,env,datetime(2026,12,2,4,10,tzinfo=UTC),result,manual=True)
        automatic, files=c.proof(manual,RUN,ENV,NOW,RESULT)
        self.assertEqual(automatic['latest_manual'],manual['latest_manual'])
        self.assertEqual(automatic['scheduled']['2026-12-02']['event'],'schedule')
        self.assertEqual(set(files),{'discovery.json','discovery-batch.json'})

    def test_manual_main_checks_api_then_collects_once_without_real_writes(self):
        env, run, now, result = self.manual_fixture()
        env=dict(env,GITHUB_TOKEN='fixture')
        saved,_=c.proof({},run,env,now,result,manual=True)
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None): return now
        for previous in (None,saved):
            def api(method,path,payload=None):
                if path.startswith('/actions/'):return run
                if previous is None:raise ApiError(404)
                return {'content':base64.b64encode(json.dumps(previous).encode()).decode()}
            def child(args,**kwargs):Path(args[3]).write_text(json.dumps(result))
            updates=[]
            def publisher(api,path,update,message):updates.append(update(previous or {}))
            with patch.dict(os.environ,env,clear=True), patch.object(c.sys,'argv',['cloud_collect.py']), \
                 patch.object(c,'datetime',Clock), patch.object(c,'api_client',return_value=api), \
                 patch.object(c,'load_approval_state'), patch.object(c,'seeds',return_value=['https://example.org/']), \
                 patch.object(c,'include_identity_roles',side_effect=lambda result,now:result), \
                 patch.object(c.subprocess,'run',side_effect=child) as collect, \
                 patch.object(c,'publish_files',side_effect=publisher) as publish:
                c.main()
            self.assertEqual(collect.call_count,1 if previous is None else 0)
            self.assertEqual(publish.call_count,collect.call_count)
            if updates:
                self.assertEqual(updates[0][0]['scheduled'],{})
                self.assertEqual(set(updates[0][1]),{'discovery.json','discovery-manual-batch.json'})

    def test_dst_targets_and_wrong_season_candidate(self):
        for instant, schedule, expected in [
            ('2027-03-13T05:10:00+00:00', '0 5 * * *', '2027-03-13'),
            ('2027-03-14T05:10:00+00:00', '0 5 * * *', '2027-03-14'),
            ('2027-03-14T04:10:00+00:00', '0 4 * * *', None),
            ('2027-03-15T04:10:00+00:00', '0 4 * * *', '2027-03-15'),
            ('2027-03-15T05:10:00+00:00', '0 5 * * *', None),
            ('2027-11-07T04:10:00+00:00', '0 4 * * *', '2027-11-07'),
            ('2027-11-07T05:10:00+00:00', '0 5 * * *', None),
            ('2026-12-02T08:30:00+00:00', '0 5 * * *', None),
            ('2026-12-02T07:15:00+00:00', '30 8 * * *', None),
        ]:
            parts = schedule.split()
            padded = ' '.join([parts[0], parts[1].zfill(2), *parts[2:]])
            for expression in (schedule, padded):
                with self.subTest(instant=instant, schedule=expression):
                    self.assertEqual(c.scheduled_day(datetime.fromisoformat(instant), expression), expected)

    def test_recovery_slot_matches_dst_and_requires_public_due(self):
        for stamp, schedule, expected in [
            ('2027-03-13T09:10:00+00:00', '5 9 * * *', '2027-03-13'),
            ('2027-03-14T08:10:00+00:00', '5 8 * * *', '2027-03-14'),
            ('2027-03-14T09:10:00+00:00', '5 9 * * *', None),
            ('2027-11-07T09:10:00+00:00', '5 9 * * *', '2027-11-07'),
            ('2027-11-07T08:10:00+00:00', '5 8 * * *', None),
            ('2026-12-02T09:04:00+00:00', '5 9 * * *', None),
            ('2026-12-02T09:35:00+00:00', '5 9 * * *', None),
        ]:
            now = datetime.fromisoformat(stamp)
            parts = schedule.split()
            padded = ' '.join([parts[0], parts[1].zfill(2), *parts[2:]])
            for expression in (schedule, padded):
                with self.subTest(stamp=stamp, schedule=expression):
                    env = dict(ENV, SCHEDULE_EXPRESSION=expression, PUBLIC_RECOVERY_DUE='true')
                    self.assertEqual(c.eligible_day(now, env), expected)
                    self.assertIsNone(c.eligible_day(now, dict(env, PUBLIC_RECOVERY_DUE='false')))
                    self.assertIsNone(c.eligible_day(now, dict(env, GITHUB_EVENT_NAME='workflow_dispatch')))
                    self.assertIsNone(c.eligible_day(now, dict(env, GITHUB_RUN_ATTEMPT='2')))

    def test_missing_discovery_can_start_at_due_publication_without_restarting_directory(self):
        run = dict(RUN, id=310, created_at='2026-12-02T08:33:00Z', run_started_at='2026-12-02T08:33:01Z')
        now = datetime(2026,12,2,8,37,tzinfo=UTC)
        env = dict(ENV, GITHUB_RUN_ID='310', SCHEDULE_EXPRESSION='30 8 * * *', PUBLIC_RECOVERY_DUE='true')
        proof, _ = c.proof({}, run, env, now, RESULT)
        self.assertEqual(proof['scheduled']['2026-12-02']['run_id'], '310')
        self.assertIsNone(c.eligible_day(now, env))
        for bad in [dict(env, PUBLIC_RECOVERY_DUE='false'),dict(env, GITHUB_RUN_ATTEMPT='2'),
                    dict(env, SCHEDULE_EXPRESSION='30 7 * * *')]:
            self.assertIsNone(c.eligible_day(now, bad, publication_scan=True))
        self.assertFalse(c.recovery_allowed(proof['scheduled']['2026-12-02'],run,env))

    def test_recovery_never_overwrites_a_healthy_daily_receipt(self):
        recovery_run = dict(RUN, id=322, created_at='2026-12-02T09:05:00Z', run_started_at='2026-12-02T09:06:00Z')
        recovery_env = dict(ENV, GITHUB_RUN_ID='322', SCHEDULE_EXPRESSION='5 9 * * *', PUBLIC_RECOVERY_DUE='true')
        recovered, _ = c.proof({}, recovery_run, recovery_env, datetime(2026, 12, 2, 9, 10, tzinfo=UTC), RESULT)
        self.assertEqual(recovered['scheduled']['2026-12-02']['run_id'], '322')
        for successful in (25,):
            original, _ = c.proof({}, RUN, ENV, NOW, dict(RESULT, coverage={'required':25, 'successful':successful}))
            with self.assertRaisesRegex(ValueError, 'already recorded'):
                c.proof(original, recovery_run, recovery_env, datetime(2026, 12, 2, 9, 10, tzinfo=UTC), RESULT)

    def test_missing_only_recovery_collects_once_with_no_real_deliveries(self):
        now = datetime(2026, 12, 2, 9, 10, tzinfo=UTC)
        run = dict(RUN, id=322, created_at='2026-12-02T09:05:00Z', run_started_at='2026-12-02T09:06:00Z')
        env = dict(ENV, GITHUB_RUN_ID='322', SCHEDULE_EXPRESSION='5 9 * * *', PUBLIC_RECOVERY_DUE='true', GITHUB_TOKEN='fixture')
        original, _ = c.proof({}, RUN, ENV, NOW, RESULT)
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now
        for previous in (None, original):
            def api(method, path, payload=None):
                if path.startswith('/actions/'):
                    return run
                if previous is None:
                    raise ApiError(404)
                return {'content': base64.b64encode(json.dumps(previous).encode()).decode()}
            def child(args, **kwargs):
                Path(args[3]).write_text(json.dumps({'batch': BATCH, 'coverage': {'required':1, 'successful':1}}))
            saved = []
            def publisher(api, path, update, message):
                saved.append(update(previous or {})[0])
            with patch.dict(os.environ, env, clear=True), patch.object(c.sys, 'argv', ['cloud_collect.py']), \
                 patch.object(c, 'datetime', Clock), patch.object(c, 'api_client', return_value=api), \
                 patch.object(c, 'load_approval_state'), \
                 patch.object(c, 'seeds', return_value=['https://example.org/']), \
                 patch.object(c.subprocess, 'run', side_effect=child) as collect, \
                 patch.object(c, 'publish_files', side_effect=publisher) as publish:
                c.main()
            self.assertEqual(collect.call_count, 1 if previous is None else 0)
            self.assertEqual(publish.call_count, collect.call_count)
            if saved:
                self.assertEqual(saved[0]['scheduled']['2026-12-02']['event'], 'schedule')

    def test_no_new_receipt_for_unchanged_or_failed_recovery(self):
        now = datetime(2026, 12, 2, 9, 10, tzinfo=UTC)
        run = dict(RUN, id=322, created_at='2026-12-02T09:05:00Z', run_started_at='2026-12-02T09:06:00Z')
        env = dict(ENV, GITHUB_RUN_ID='322', SCHEDULE_EXPRESSION='5 9 * * *',
                   PUBLIC_RECOVERY_DUE='true', GITHUB_TOKEN='fixture')
        url = 'https://example.org/'
        other = 'https://second.example.org/'
        key = hashlib.sha256(url.encode()).hexdigest()[:16]
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        for case in ('protected', 'identity', 'failed', 'unchanged', 'reordered', 'successful'):
            with self.subTest(case=case):
                code = 'mosque_skip_timeout' if case == 'protected' else 'timeout'
                batch = dict(BATCH, candidates=[dict(source_url=u, url=u) for u in (url,other)],
                             gaps=[] if case == 'identity' else [code + ':' + key])
                prior = dict(batch=batch, coverage=dict(required=2, successful=1))
                previous, files = c.proof({}, RUN, ENV, NOW, prior)
                def api(method, path, payload=None):
                    if path.startswith('/actions/'):
                        return run
                    name = path.split('?')[0].split('/')[-1]
                    return {'encoding':'base64', 'content':base64.b64encode(files[name].encode()).decode()}
                def child(args, **kwargs):
                    self.assertEqual(args[2], '--recover')
                    if case == 'failed':
                        raise c.subprocess.TimeoutExpired(args, 10)
                    result = prior if case != 'successful' else dict(batch=dict(batch, gaps=[]),
                                                                    coverage=dict(required=2, successful=2))
                    if case == 'reordered':
                        def timeout(seed, deadline):
                            self.assertEqual(seed, url)
                            raise TimeoutError()
                        result = c.recover_collection(prior, [url, other], timeout)
                    Path(args[3]).write_text(json.dumps(result))
                saved = []
                def publisher(api, path, update, message):
                    saved.append(update(previous)[0]['scheduled']['2026-12-02'])
                with patch.dict(os.environ, env, clear=True), patch.object(c.sys, 'argv', ['cloud_collect.py']), \
                     patch.object(c, 'datetime', Clock), patch.object(c, 'api_client', return_value=api), \
                     patch.object(c, 'load_approval_state'), patch.object(c, 'seeds', return_value=[url]), \
                     patch.object(c.subprocess, 'run', side_effect=child) as collect, \
                     patch.object(c, 'publish_files', side_effect=publisher):
                    c.main()
                self.assertEqual(collect.call_count, 0 if case in ('protected', 'identity') else 1)
                self.assertEqual([row['run_id'] for row in saved], ['322'] if case == 'successful' else [])
                self.assertEqual(previous['scheduled']['2026-12-02']['run_id'], '321')

    def test_workflow_waits_for_recovery_without_skipping_push_publication(self):
        workflow = (Path(c.__file__).parent / '.github/workflows/pages.yml').read_text()
        discovery = workflow.split('  discover:',1)[1].split('  due:',1)[0]
        publication = workflow.split('\n  publish:',1)[1].split('\n  receipt:',1)[0]
        self.assertIn('needs: due', discovery)
        self.assertIn("needs.due.outputs.refresh == 'true'", discovery)
        self.assertIn('PUBLIC_RECOVERY_DUE: ${{ needs.due.outputs.refresh }}', discovery)
        self.assertIn('needs: [due, verify, discover]', publication)
        self.assertIn("!cancelled() && needs.verify.result == 'success'", publication)
        self.assertNotIn('contents: write', publication)
        self.assertEqual(workflow.count('cron:'),8)

    def test_bounded_candidates_and_partial_coverage(self):
        urls = [f'https://example{i}.org/' for i in range(40)]
        def scan(url, deadline):
            if url == urls[-1]:
                raise OSError('Do not expose source body')
            return [{'source_url': url, 'url': url + str(i)} for i in range(3)]
        result = c.collect(urls, scan)
        c.validate_result(result)
        self.assertEqual(result['coverage'], {'required': 40, 'successful': 39})
        self.assertEqual(len(result['batch']['candidates']), 118)
        self.assertEqual(result['batch']['gaps'], [c.source_gap(OSError(), urls[-1])])
        # Every organizer has a lead before any second lead; no starvation.
        self.assertEqual({x['source_url'] for x in result['batch']['candidates']}, set(urls))
        self.assertNotIn('Do not expose', json.dumps(result))

    def test_source_failure_reasons_are_bounded_and_not_exception_text(self):
        examples = [
            (HTTPError('https://example.org/', 403, 'PRIVATE', {}, None), 'access_blocked'),
            (HTTPError('https://example.org/', 500, 'PRIVATE', {}, None), 'http_error'),
            (URLError(TimeoutError('PRIVATE')), 'timeout'),
            (TimeoutError('Discovery deadline'), 'deadline'),
            (OSError('PRIVATE'), 'network_unavailable'),
            (ValueError('Unreadable robots policy'), 'robots_unreadable'),
            (ValueError('Discovery page too large'), 'size_limit'),
            (ValueError('ISNA public asset changed'), 'source_changed'),
            (ValueError('Unexpected organizer redirect'), 'redirect_rejected'),
            (RuntimeError('PRIVATE'), 'source_unavailable'),
        ]
        for error, code in examples:
            with self.subTest(code=code):
                def fail(*_): raise error
                result = c.collect(['https://example.org/'], fail)
                c.validate_result(result)
                self.assertEqual(result['coverage'], {'required': 1, 'successful': 0})
                self.assertRegex(result['batch']['gaps'][0], '^' + code + ':[0-9a-f]{16}$')
                self.assertNotIn('PRIVATE', json.dumps(result))
                self.assertEqual(len(result['batch']['candidates']), 1)
        for gap in ['timeout:private-url', {'error': 'PRIVATE'}, 'PRIVATE']:
            result = deepcopy(RESULT)
            result['batch']['gaps'] = [gap]
            with self.assertRaises(ValueError): c.validate_result(result)

    def test_scan_retries_only_one_temporary_transport_failure(self):
        url = 'https://example.org/events'
        page = '<html><main>Official public calendar of programs and community announcements.</main></html>'
        class Response(io.BytesIO):
            headers = type('Headers', (), {'get_content_charset': lambda self: 'utf-8'})()
            def __init__(self, value, address):
                super().__init__(value.encode())
                self.address = address
            def geturl(self): return self.address
        temporary = [TimeoutError('temporary'), URLError(ConnectionResetError()),
                     URLError(socket.gaierror(socket.EAI_AGAIN, 'temporary'))]
        permanent = [HTTPError(url, 403, '', {}, None), HTTPError(url, 429, '', {}, None),
                     HTTPError(url, 503, '', {}, None), URLError(ssl.SSLError('certificate')),
                     URLError(socket.gaierror(socket.EAI_NONAME, 'not found'))]
        for error in temporary + permanent:
            reads = []
            def request(req, timeout):
                self.assertEqual(timeout, 8)
                if req.full_url.endswith('/robots.txt'):
                    return Response('User-agent: *\nAllow: /', req.full_url)
                reads.append(req.full_url)
                if len(reads) == 1: raise error
                return Response(page, req.full_url)
            with self.subTest(error=type(error).__name__), patch('cloud_discovery.public_host'), \
                 patch.object(c, 'build_opener') as opener, patch.object(c.time, 'sleep') as sleep:
                opener.return_value.open.side_effect = request
                if error in temporary:
                    self.assertEqual(c.scan(url, time.monotonic() + 30), [{'source_url': url, 'url': url}])
                    self.assertEqual(reads, [url, url])
                    sleep.assert_called_once_with(1)
                else:
                    with self.assertRaises(type(error)): c.scan(url, time.monotonic() + 30)
                    self.assertEqual(reads, [url])
                    sleep.assert_not_called()

        for budget, expected_attempts in [(30, 2), (.5, 1)]:
            with patch('cloud_discovery.public_host'), patch.object(c, 'build_opener') as opener, \
                 patch.object(c.time, 'sleep') as sleep, patch.object(c.time, 'monotonic', return_value=0):
                opener.return_value.open.side_effect = TimeoutError('temporary')
                with self.assertRaises(TimeoutError): c.scan(url, budget)
                self.assertEqual(opener.return_value.open.call_count, expected_attempts)
                self.assertEqual(sleep.call_count, expected_attempts - 1)

    def test_readable_empty_scan_is_valid(self):
        result = c.collect(['https://example.org/'], lambda *_: [])
        self.assertEqual(result['batch'], BATCH)
        self.assertEqual(result['coverage']['successful'], 1)

    def test_monthly_overdue_and_expired_approvals_remain_required(self):
        mosque = {'id': 'example', 'approval_state': 'approved', 'reviewed_at': '2026-11-30',
                  'expires_at': '2027-02-28T00:00:00Z'}
        registry = {'mosques': [mosque, dict(mosque, id='held', approval_state='pending')]}
        with patch('mosque_affiliations.REGISTRY', registry), patch('mosque_affiliations.ORGANIZERS', []):
            good = c.include_identity_roles({'batch': BATCH, 'coverage': {'required': 1, 'successful': 1}}, NOW)
            overdue = c.include_identity_roles({'batch': BATCH, 'coverage': {'required': 1, 'successful': 1}}, datetime(2027, 1, 1, tzinfo=UTC))
            expired = c.include_identity_roles({'batch': BATCH, 'coverage': {'required': 0, 'successful': 0}}, datetime(2027, 3, 1, tzinfo=UTC))
        self.assertEqual(good['coverage'], {'required': 2, 'successful': 2})
        self.assertEqual(overdue['coverage'], {'required': 2, 'successful': 1})
        self.assertEqual(expired['coverage'], {'required': 2, 'successful': 0})
        c.validate_result(expired)

    def test_seed_approval_and_scope(self):
        values = c.seeds(NOW)
        self.assertTrue(0 < len(values) <= c.MAX_SEEDS)
        self.assertFalse(any('cair' in u or 'uecnj' in u for u in values))
        self.assertIn('https://www.iscj.org/', values)
        self.assertFalse(any('icobnj' in u for u in values))

    def test_normal_recaptcha_scripts_and_large_valid_page_are_readable(self):
        class Headers(dict):
            def get_content_charset(self):
                return 'utf-8'
        class Response:
            def __init__(self, url, text):
                self.url, self.raw, self.headers = url, text.encode(), Headers()
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return None
            def read(self, n):
                result, self.raw = self.raw[:n], self.raw[n:]
                return result
            def geturl(self):
                return self.url
        page = ('<html><title>Official programs</title><body>'
                '<main>Community events, family programs and public announcements for the coming month.</main>'
                '<script>const captcha = "verify you are human";' + ' ' * 1_200_000 + '</script>'
                '<footer>This site uses reCAPTCHA. Read the privacy policy.</footer></body></html>')
        self.assertTrue(c.readable_page(page))
        def open_request(req, timeout):
            return Response(req.full_url, 'User-agent: *\nAllow: /' if req.full_url.endswith('/robots.txt') else page)
        with patch('cloud_discovery.public_host'), patch.object(c, 'build_opener') as opener:
            opener.return_value.open.side_effect = open_request
            self.assertEqual(c.scan('https://example.org/', time.monotonic() + 10),
                             [{'source_url': 'https://example.org/', 'url': 'https://example.org/'}])
        self.assertFalse(c.readable_page('<html><title>Just a moment</title><body>' + 'Wait while we verify you are human. ' * 5 + '</body></html>'))
        self.assertFalse(c.readable_page('<html><main>Please complete the CAPTCHA before continuing to the requested public calendar.</main></html>'))

    def test_video_archive_is_not_an_event_lead(self):
        page = ('<a href="/videos-home/v/outreach-program">Past program</a>'
                '<a href="/events/video-class">Workshop</a>'
                '<a href="/programs">Calendar</a>')
        self.assertEqual(c.event_links(page,'https://example.org/'),
                         ['https://example.org/programs','https://example.org/events/video-class'])

    def test_limits_report_only_bounded_opaque_diagnostics(self):
        seed='https://example.org/'
        target=seed+'calendar?private=hidden'
        error=c.PageTooLarge(seed,target,2_000_000,False)
        redirected = c.PageTooLarge(seed,target,2_000_000,False,seed_read=True)
        self.assertIn(' seed 2000001 ',redirected.diagnostic)
        self.assertEqual(str(error),'Discovery page too large')
        key=hashlib.sha256(seed.encode()).hexdigest()[:16]
        urlkey=hashlib.sha256(target.encode()).hexdigest()[:16]
        self.assertEqual(c.source_gap(error,seed),'size_limit:'+key)
        with patch('builtins.print') as log:
            c.report_limits((error.diagnostic+'\n'+target+'\n'+error.diagnostic+' secret').encode(),
                            ['size_limit:'+key])
            log.assert_called_once_with(f'page_limit {key} {urlkey} linked 2000001 2000000')
        with patch('builtins.print') as log:
            c.report_limits(error.diagnostic.encode(),['http_error:'+key])
            log.assert_not_called()

    def test_scoped_page_limits_and_complete_reads(self):
        home = 'https://masjidalislam.org/'
        root = 'https://islamicswfl.com/'
        events = root + 'events/'
        self.addCleanup(intake.read.cache_clear)
        with self.offline_pages() as (pages, calls):
            pages[root] = self.menu('/events/')
            pages[root + 'events'] = events
            for target, seed in ((home, home), (events, root)):
                with self.subTest(target=target):
                    pages[target] = self.menu().ljust(2_000_001)
                    rows = c.scan(seed, time.monotonic()+15)
                    self.assertIn({'source_url': seed, 'url': target}, rows)
                    self.assertEqual(intake.read(target, verification=True), pages[target])
                    pages[target] = self.menu().ljust(3_000_001)
                    with self.assertRaises(c.PageTooLarge):
                        c.scan(seed, time.monotonic()+15)
                    with self.assertRaisesRegex(ValueError, 'too large'):
                        intake.read(target)
            for url in (root, root+'events', events+'?month=1', home+'robots.txt',
                        home+'events', 'https://www.masjidalislam.org/'):
                pages[url] = self.menu().ljust(2_000_001)
                with self.assertRaisesRegex(ValueError, 'too large'):
                    intake.read(url)
            pages[home+'robots.txt'] = 'User-agent: *\nDisallow: /'
            with self.assertRaisesRegex(ValueError, 'Access blocked'):
                c.scan(home, time.monotonic()+15)

    def test_redirected_policy_does_not_borrow_larger_content_limit(self):
        root = 'https://masjidalislam.org/'
        with self.offline_pages() as (pages, calls):
            pages[root+'robots.txt'] = root
            pages[root] = 'User-agent: *\nAllow: /\n#'.ljust(2_000_001)
            with self.assertRaises(c.PageTooLarge) as failure:
                c.scan(root, time.monotonic()+10)
            self.assertTrue(failure.exception.is_policy)

    def test_calendar_before_general_programs_keeps_both_leads(self):
        root = 'https://example.org/'
        with self.offline_pages() as (pages, calls):
            pages[root] = self.menu('/programs', '/calendar')
            pages[root+'programs'] = 'https://other.org/'
            pages[root+'calendar'] = self.menu()
            rows = c.scan(root, time.monotonic()+10)
            self.assertEqual(calls, [root+'robots.txt', root, root+'calendar'])
            self.assertEqual({row['url'] for row in rows}, {root,root+'programs',root+'calendar'})

    def test_rejected_redirects_remain_gaps_with_only_opaque_diagnostics(self):
        root = 'https://example.org/'
        for role, target in [('seed',root), ('linked',root+'events'), ('robots',root+'robots.txt')]:
            with self.subTest(role=role), self.offline_pages() as (pages, calls), patch('builtins.print') as out:
                pages[root] = self.menu('/events')
                pages[target] = 'https://unapproved.org/private'
                result = c.collect([root], budget=10)
                self.assertEqual(result['coverage']['successful'], 0)
                self.assertTrue(result['batch']['gaps'][0].startswith('redirect_rejected:'))
                self.assertEqual(calls[-1], target)
                self.assertEqual(out.call_count, 1)
                line = out.call_args.args[0]
                self.assertRegex(line, '^redirect_rejected [a-f0-9]{16} [a-f0-9]{16} '+role+' outside$')
                out.reset_mock()
                c.report_limits((line+'\n'+line+' private').encode(),result['batch']['gaps'])
                out.assert_called_once_with(line)

    def test_invalid_redirects_never_receive_outage_credit(self):
        import mosque_affiliations as affiliations
        root = 'https://example.org/'
        for location in ('http://example.org/', 'https://[', root+'?token=private'):
            with self.subTest(location=location), self.offline_pages() as (pages, calls), patch('builtins.print') as log:
                pages[root] = location
                result = c.collect([root], budget=10)
                with patch.object(affiliations, 'REGISTRY', {'mosques':[{'official_host':'example.org'}]}), \
                     patch.object(affiliations, 'approved', return_value=True):
                    c.mark_mosque_skips(result, NOW)
                self.assertFalse(c.skipped_sources(result['batch']))
                self.assertTrue(result['batch']['gaps'][0].startswith('redirect_rejected:'))
                self.assertEqual(calls, [root+'robots.txt',root])
                self.assertRegex(log.call_args.args[0], '^redirect_rejected [a-f0-9]{16} [a-f0-9]{16} seed invalid$')

    def test_urllib_rejects_missing_or_malformed_locations_before_following(self):
        from urllib.request import OpenerDirector
        root = 'https://example.org/'
        def respond(opener, req, **kwargs):
            calls.append(req.full_url)
            if req.full_url == root+'robots.txt':
                raise HTTPError(req.full_url, 404, 'missing', {}, None)
            headers = Message()
            if req.full_url == root+'events':
                response = io.BytesIO(self.menu().encode())
                response.geturl = lambda: req.full_url
                response.headers = Message()
                return response
            for target in locations:
                headers['Location'] = target
            return opener.error('http', req, io.BytesIO(), code, 'redirect', headers)

        for code in (301, 302, 303, 307, 308):
            for locations in ([], ['https://['], ['/events', '/other'], ['/events']):
                calls = []
                with self.subTest(code=code, locations=locations), patch.object(intake, 'public_host'), \
                     patch.object(OpenerDirector, 'open', respond), patch('builtins.print'):
                    result = c.collect([root], budget=10)
                    if locations == ['/events']:
                        self.assertEqual(result['coverage']['successful'], 1)
                        self.assertEqual(calls, [root+'robots.txt', root, root+'events'])
                    else:
                        self.assertTrue(result['batch']['gaps'][0].startswith('redirect_rejected:'), result['batch']['gaps'])
                        self.assertEqual(calls, [root+'robots.txt', root])

    def test_supplemental_scan_keeps_limit_evidence_and_rejects_short_reads(self):
        root = 'https://example.org/'
        with self.offline_pages() as (pages, calls), patch('builtins.print') as out:
            pages[root] = self.menu().ljust(2_000_001)
            result = c.collect([root], budget=10)
            self.assertEqual(result['coverage']['successful'], 0)
            self.assertEqual(out.call_count, 1)
            self.assertRegex(out.call_args.args[0], '^page_limit [a-f0-9]{16} [a-f0-9]{16} seed 2000001 2000000$')
            pages[root] = self.menu() + '<!--short-->'
            self.assertEqual(c.collect([root], budget=10)['coverage']['successful'], 0)

    @staticmethod
    def menu(*links):
        return ('<main>Official programs, events and announcements for our local community. '
                + ''.join('<a href="'+link+'">Calendar</a>' for link in links) + '</main>')

    @contextmanager
    def offline_pages(self):
        pages, calls = {}, []
        def request(req, **kwargs):
            url = req.full_url
            calls.append(url)
            page = pages.get(url, 'User-agent: *\nAllow: /' if url.endswith('/robots.txt') else None)
            if page is None:
                raise AssertionError('Unexpected fixture read')
            if page.startswith(('http://','https://')):
                raise HTTPError(url, 302, 'redirect', {'Location':page}, None)
            response = io.BytesIO(page.encode())
            response.geturl = lambda: url
            response.headers = Message()
            response.length = int(page.endswith('<!--short-->'))
            return response
        with patch.object(intake, 'public_host'), patch.object(c, 'build_opener') as opener, \
             patch.object(intake, 'build_opener', opener):
            opener.return_value.open.side_effect = request
            yield pages, calls

    def test_reviewed_linked_events_page_has_one_bounded_exception(self):
        from unittest.mock import MagicMock
        root = 'https://www.masjidattawheedchicag.org/'
        events = root + 'events'
        def html(size):
            prefix = b'<html><main>Public events and activities at the community center.</main><script>'
            tail = b'</script></html>'
            return prefix + b' ' * (size - len(prefix) - len(tail)) + tail
        def request(req, timeout):
            data = pages[req.full_url]
            response = MagicMock()
            response.__enter__.return_value = response
            response.headers.get_content_charset.return_value = 'utf-8'
            response.read.side_effect = io.BytesIO(data).read
            response.geturl.return_value = req.full_url
            return response
        pages = {root: b'<main>Official community calendar and public announcements <a href="/events">Events</a></main>',
                 root+'robots.txt': b'User-agent: *\nAllow: /', events: html(2_490_980)}
        key = hashlib.sha256(root.encode()).hexdigest()[:16]
        prior = dict(batch=dict(BATCH, candidates=[dict(source_url=root,url=root)], gaps=['size_limit:'+key]),
                     coverage=dict(required=2,successful=1))
        self.addCleanup(intake.read.cache_clear)
        with patch.object(intake, 'public_host'), patch.object(c, 'build_opener') as opener, \
             patch.object(intake, 'build_opener', opener), patch.object(c, 'seeds', return_value=[root]):
            opener.return_value.open.side_effect = request
            updated = intake.recover_size_limits(prior['batch'],prior['coverage'],NOW)
            self.assertEqual(updated['coverage'],dict(required=2,successful=2))
            self.assertEqual(updated['batch']['gaps'],[])
            self.assertIn(dict(source_url=root,url=events),updated['batch']['candidates'])
            self.assertEqual(intake.read(events,verification=True).encode(),pages[events])
            for other in (events+'/', events+'?date=1', root+'other', root+'robots.txt', root):
                self.assertEqual(c.organizer_page_limit(other),2_000_000)
            pages[events] = html(3_000_001)
            with self.assertRaises(c.PageTooLarge):
                c.scan(root, time.monotonic()+10)
            with self.assertRaisesRegex(ValueError,'too large'):
                intake.read(events)
            pages[root+'robots.txt'] = b'User-agent: *\nDisallow: /events'
            with self.assertRaisesRegex(ValueError,'Access blocked'):
                c.scan(root, time.monotonic()+10)
        self.assertEqual(prior['coverage']['successful'],1)

    def test_reviewed_nbic_limit_and_existing_mcmc_feed(self):
        class Headers(dict):
            def get_content_charset(self):
                return 'utf-8'
        class Response:
            def __init__(self, url, text):
                self.url, self.raw, self.headers = url, text.encode(), Headers()
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return None
            def read(self, n):
                result, self.raw = self.raw[:n], self.raw[n:]
                return result
            def geturl(self):
                return self.url
        page = '<html><main>Official public programs and announcements for the community this month.</main><script>' + ' ' * 2_100_000 + '</script></html>'
        def request(req, timeout):
            self.assertEqual(timeout, 8)
            return Response(req.full_url, 'User-agent: *\nAllow: /' if req.full_url.endswith('/robots.txt') else page)
        with patch('cloud_discovery.public_host'), patch.object(c, 'build_opener') as opener:
            opener.return_value.open.side_effect = request
            self.assertEqual(len(c.scan('https://www.nbic.org/', time.monotonic() + 10)), 1)
            home = 'https://www.bmmasjid.org/'
            self.assertTrue(c.scan(home, time.monotonic() + 10))
            with patch.object(intake, 'build_opener', opener):
                intake.read.cache_clear()
                self.addCleanup(intake.read.cache_clear)
                self.assertEqual(intake.read(home, verification=True), page)
                with self.assertRaisesRegex(ValueError, 'too large'):
                    intake.read(home, limit=1024)
                with self.assertRaisesRegex(ValueError, 'too large'):
                    intake.read(home + 'other')
                seed = 'https://www.yaseen.org/'
                page += ' ' * (2_533_164 - len(page))
                self.assertTrue(c.scan(seed, time.monotonic()+10))
                self.assertEqual(intake.read(seed, verification=True), page)
                for other in (seed+'events', seed+'?view=1', seed+'robots.txt', seed.replace('www.', '')):
                    self.assertEqual(c.organizer_page_limit(other), 2_000_000)
                page += ' ' * (3_000_001 - len(page))
                with self.assertRaises(c.PageTooLarge):
                    c.scan(seed, time.monotonic()+10)
                with self.assertRaisesRegex(ValueError, 'too large'):
                    intake.read(seed)
                with self.assertRaisesRegex(ValueError, 'too large'):
                    c.scan(home, time.monotonic() + 10)
                with self.assertRaisesRegex(ValueError, 'too large'):
                    intake.read(home)
            with self.assertRaisesRegex(c.PageTooLarge, 'too large') as caught:
                c.scan('https://example.org/', time.monotonic() + 10)
            self.assertTrue(caught.exception.diagnostic.endswith(' seed 2000001 2000000'))
        for feed, valid in [({'status': 'connected', 'events': []}, True),
                            ({'status': 'connected', 'events': [{'title': 'Public program', 'datetime': '2027-01-01T19:00:00-05:00', 'location': 'MCMC'}]}, True),
                            ({'status': 'disconnected', 'events': []}, False),
                            ({'status': 'connected', 'events': [{'title': 'Public program', 'datetime': '2027-01-01T19:00:00'}]}, False)]:
            page = json.dumps(feed)
            with patch('cloud_discovery.public_host'), patch.object(c, 'build_opener') as opener:
                opener.return_value.open.side_effect = request
                if valid:
                    self.assertEqual(c.scan(c.MCMC_FEED, time.monotonic() + 10), [])
                else:
                    with self.assertRaises(ValueError):
                        c.scan(c.MCMC_FEED, time.monotonic() + 10)

    def test_isna_literal_asset_scan_is_bounded_and_requires_readable_facts(self):
        url = 'https://isna.net/upcoming-events'
        asset = 'https://isna.net/assets/index-fixture.js'
        page = '<html><body><div id="root"></div><script src="/assets/index-fixture.js"></script></body></html>'
        card = ('{buttons:`More Details`,buttonsUrl:`education-forum`,image:`/a.webp`,alt:`ISNA Education Forum`,'
                'list:[`Venue: Hilton Orange County/Costa Mesa`,`Address: 3050 Bristol St. Costa Mesa, CA 92626`,'
                '`Date: January 15-16, 2027`]}')
        bundle = 'UpcomingEventsList:[' + card + ']},next={}'
        class Response(io.BytesIO):
            headers = type('Headers', (), {'get_content_charset': lambda self: 'utf-8'})()
            def __init__(self, value, address):
                super().__init__(value.encode())
                self.address = address
            def geturl(self): return self.address
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None): return NOW
        for content, valid in [(bundle, True), (bundle.replace('2027', '2020'), True),
                               (bundle.replace('January 15-16, 2027', 'January 15'), False),
                               ('<html>Verify you are human</html>', False)]:
            responses = {url: page, asset: content, 'https://isna.net/robots.txt': 'User-agent: *\nAllow: /'}
            with patch('cloud_discovery.public_host'), patch.object(c, 'datetime', Clock), \
                 patch.object(c, 'build_opener') as opener:
                opener.return_value.open.side_effect = lambda request, **_: Response(responses[request.full_url], request.full_url)
                if valid:
                    self.assertEqual(c.scan(url, time.monotonic() + 5), [])
                else:
                    with self.assertRaises(ValueError): c.scan(url, time.monotonic() + 5)
                self.assertEqual([call.args[0].full_url for call in opener.return_value.open.call_args_list],
                                 ['https://isna.net/robots.txt', url, asset])
        # The linked asset uses the same robots, redirect and host checks as HTML.
        responses['https://isna.net/robots.txt'] = 'User-agent: *\nDisallow: /assets/'
        with patch('cloud_discovery.public_host'), patch.object(c, 'build_opener') as opener:
            opener.return_value.open.side_effect = lambda request, **_: Response(responses[request.full_url], request.full_url)
            with self.assertRaisesRegex(ValueError, 'Access blocked'): c.scan(url, time.monotonic() + 5)
            self.assertEqual(opener.return_value.open.call_count, 2)
        responses['https://isna.net/robots.txt'] = 'User-agent: *\nAllow: /'
        def redirect_asset(request, **_):
            if request.full_url == asset:
                raise HTTPError(asset, 302, '', {'Location': 'https://other.example/assets/index-other.js'}, None)
            return Response(responses[request.full_url], request.full_url)
        with patch('cloud_discovery.public_host'), patch.object(c, 'build_opener') as opener:
            opener.return_value.open.side_effect = redirect_asset
            with self.assertRaisesRegex(ValueError, 'Unexpected organizer redirect'): c.scan(url, time.monotonic() + 5)
            self.assertEqual(opener.return_value.open.call_count, 3)

    def test_scan_obeys_robots_rejects_challenges_and_allows_www_redirect(self):
        class Headers(dict):
            def get_content_charset(self):
                return 'utf-8'
        class Response:
            def __init__(self, url, text):
                self.url, self.raw, self.headers = url, text.encode(), Headers()
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return None
            def read(self, n):
                result, self.raw = self.raw[:n], self.raw[n:]
                return result
            def geturl(self):
                return self.url
        html = '<html><body>' + 'Official community announcements and calendar of public programs. ' * 3 + '</body></html>'
        for robots in ['<html>Just a moment</html>', 'User-agent: *\nDisallow: /', 'x' * 128001]:
            calls = []
            def open_request(req, timeout):
                calls.append(req.full_url)
                return Response(req.full_url, robots if req.full_url.endswith('/robots.txt') else html)
            with patch('cloud_discovery.public_host'), patch.object(c, 'build_opener') as opener:
                opener.return_value.open.side_effect = open_request
                with self.assertRaises(ValueError):
                    c.scan('https://example.org/', time.monotonic() + 10)
            self.assertEqual(calls, ['https://example.org/robots.txt'])
        calls = []
        def redirect(req, timeout):
            calls.append(req.full_url)
            if req.full_url.endswith('/robots.txt'):
                return Response(req.full_url, 'User-agent: *\nAllow: /')
            if req.full_url == 'https://example.org/':
                raise HTTPError(req.full_url, 301, 'moved', Headers(Location='https://www.example.org/'), None)
            return Response(req.full_url, html)
        with patch('cloud_discovery.public_host'), patch.object(c, 'build_opener') as opener:
            opener.return_value.open.side_effect = redirect
            result = c.scan('https://example.org/', time.monotonic() + 10)
        self.assertEqual(result, [{'source_url': 'https://www.example.org/', 'url': 'https://www.example.org/'}])
        self.assertIn('https://www.example.org/robots.txt', calls)

    def test_reviewed_move_requires_fresh_proof_inside_scan(self):
        import dynamic_organizers as moves
        import mosque_affiliations as registry
        root = 'https://new.example.org/'
        old = {'official_host':'old.example.org', '_reviewed_seed':root}
        page = '<html>Official community calendar of announcements and verified events</html>'
        class Response(io.BytesIO):
            headers = type('Headers', (), {'get_content_charset': lambda self: 'utf-8'})()
            def __init__(self, req, **kwargs):
                self.url = req.full_url
                super().__init__(b'User-agent: *\nAllow: /' if self.url.endswith('/robots.txt') else page.encode())
            def geturl(self):
                return self.url
        with patch('cloud_discovery.public_host'), patch.object(c, 'build_opener') as opener, \
             patch.dict(registry.REGISTRY, mosques=[old]), patch.object(moves, 'REVIEWED_MOVES', {'fixture':root}), \
             patch.object(moves, 'confirm_move', side_effect=[False,True]) as confirm:
            opener.return_value.open.side_effect = Response
            result = c.collect([root], budget=10)
            self.assertEqual(result['coverage']['successful'], 0)
            self.assertTrue(result['batch']['gaps'][0].startswith('redirect_rejected:'))
            self.assertEqual(c.collect([root], budget=10)['coverage']['successful'], 1)
            confirm.assert_called_with(old, root, page)

    def test_links_are_official_and_bounded(self):
        body = '<a href="/events/family">Event</a><a href="https://evil.org/events">other</a><a href="javascript:alert(1)">bad</a><a href="/events/flyer.jpg">image</a>'
        self.assertEqual(c.event_links(body, 'https://example.org/'), ['https://example.org/events/family'])

    def test_native_proof_exact_hash_and_partial_coverage(self):
        result = deepcopy(RESULT)
        result['coverage']['successful'] = 24
        status, files = c.proof({}, RUN, ENV, NOW, result)
        record = status['scheduled']['2026-12-02']
        self.assertEqual(record['event'], 'schedule')
        self.assertEqual(record['outcome'], 'success')
        self.assertEqual(record['coverage']['successful'], 24)
        self.assertEqual(record['receipt_sha256'], hashlib.sha256(files['discovery-batch.json'].encode()).hexdigest())
        self.assertEqual(set(files), {'discovery.json', 'discovery-batch.json'})
        with self.assertRaisesRegex(ValueError, 'already recorded'):
            c.proof(status, RUN, ENV, NOW, result)

    def test_manual_rerun_forgery_and_wrong_clock_cannot_produce_proof(self):
        for changes in [{'GITHUB_EVENT_NAME': 'workflow_dispatch'}, {'GITHUB_RUN_ATTEMPT': '2'},
                        {'GITHUB_SHA': 'b'*40}, {'SCHEDULE_EXPRESSION': '0 4 * * *'}]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                c.proof({}, RUN, dict(ENV, **changes), NOW, RESULT)

    def test_native_intake_empty_partial_stale_and_digest(self):
        status, files = c.proof({}, RUN, ENV, NOW, RESULT)
        def read(url):
            return files[url.rsplit('/', 1)[-1]]
        self.assertEqual(intake.native_intake(NOW, read, ENV)[0], [])
        bad = dict(files, **{'discovery-batch.json': files['discovery-batch.json'] + ' '})
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            intake.native_intake(NOW, lambda url: bad[url.rsplit('/', 1)[-1]], ENV)
        with self.assertRaises((ValueError, KeyError)):
            intake.native_intake(datetime(2026, 12, 3, 8, tzinfo=UTC), read, ENV)
        current = status['scheduled']['2026-12-02']
        current['attempt'] = '2'
        files['discovery.json'] = json.dumps(status)
        with self.assertRaises(ValueError):
            intake.native_intake(NOW, read, ENV)

    def test_atomic_status_update_preserves_other_stage_files(self):
        calls = []
        def api(method, path, value=None):
            calls.append((method, path, value))
            if path.startswith('/git/ref/'):
                return {'object': {'sha': 'a'*40}}
            if path.startswith('/contents/'):
                raise ApiError(404)  # Public receipt predates the new discovery file.
            if path.startswith('/git/commits/'):
                return {'tree': {'sha': 'b'*40}}
            return {'sha': 'c'*40}
        status = publish_files(api, 'discovery.json', lambda prev: c.proof(prev, RUN, ENV, NOW, RESULT), 'Discovery receipt')
        tree = next(value for method, path, value in calls if path == '/git/trees')
        self.assertEqual(tree['base_tree'], 'b'*40)
        self.assertEqual({x['path'] for x in tree['tree']}, {'discovery.json', 'discovery-batch.json'})
        self.assertFalse(calls[-1][2]['force'])

    def test_limits_are_hard_process_and_workflow_bounds(self):
        source = Path(c.__file__).read_text()
        workflow = (Path(c.__file__).parent / '.github/workflows/pages.yml').read_text()
        self.assertIn('timeout=runtime_budget(now, env) + 15', source)
        self.assertIn('max_workers=24', source)
        self.assertIn('timeout=8', source)
        discovery = workflow.split('  discover:', 1)[1].split('  due:', 1)[0]
        self.assertIn('timeout-minutes: 185', discovery)


if __name__ == '__main__':
    unittest.main()
