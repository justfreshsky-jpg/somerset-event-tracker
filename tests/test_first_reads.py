"""Only fixtures. No real publication, network, or persistent state."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import URLError, HTTPError

import first_reads as first
import health_receipt
import morning_roles
import public_sources as ps
import refresh

START = datetime(2026, 12, 22, 8, 32, tzinfo=timezone.utc)
NOW = START + timedelta(seconds=40)
ENV = dict(GITHUB_EVENT_NAME='repository_dispatch', GITHUB_REF='refs/heads/main',
           GITHUB_REPOSITORY='justfreshsky-jpg/somerset-event-tracker',
           GITHUB_SHA='a'*40, GITHUB_RUN_ATTEMPT='1', GITHUB_RUN_ID='101')
SOURCE = next(s for s in ps.SOURCES if s['id']=='mcmc')
ROW = ps.event('Study group', '2026-12-23', city='Piscataway', venue='Hall', url=SOURCE['url'])
TIMEOUT = URLError(TimeoutError('timeout'))


class SplitReads(unittest.TestCase):
    def setUp(self):
        grant = patch('mosque_affiliations.source_state',return_value='approved')
        self.state = grant.start()
        self.addCleanup(grant.stop)

    def transfer(self, answer, now=START, env=ENV):
        def read(key, when):
            if key != 'mcmc':
                return []
            if isinstance(answer,Exception):
                raise answer
            return answer
        with patch.object(ps,'fetch_events', side_effect=read):
            return first.collect(now, env)

    def catalog(self, data, reader, prior=()):
        env = dict(ENV,FIRST_READS=data)
        result = first.receive(NOW,env)
        return refresh.build_catalog([SOURCE],reader,prior,NOW,initial=result)

    def test_new_facts_preserve_actual_time_and_are_not_requested_twice(self):
        payload = self.transfer([ROW])
        self.assertNotIn(ROW['title'],payload)
        result = self.catalog(payload,self.fail)
        self.assertEqual(result['events'],[refresh.normalize(ROW,SOURCE,START.isoformat())])
        source, = result['sources']
        self.assertEqual(source['last_success'],START.isoformat())
        coverage = health_receipt.effective_coverage
        self.assertEqual(coverage([source],NOW.isoformat(),ENV)['successful'],1)
        for env in (None,dict(ENV,GITHUB_RUN_ID='102'),dict(ENV,GITHUB_SHA='c'*40)):
            self.assertEqual(coverage([source],NOW.isoformat(),env)['successful'],0)

    def test_timeout_reaches_second_runner_but_access_and_parser_failures_do_not(self):
        from http.client import IncompleteRead
        for error in (TIMEOUT, IncompleteRead(b'short')):
            self.assertEqual(len(self.catalog(self.transfer(error),lambda *_:[ROW])['events']),1)
        prior = refresh.build_catalog([SOURCE],lambda *_:[ROW],[],START-timedelta(hours=3))
        for failure in [HTTPError(SOURCE['url'],403,'no',{},None), ValueError('policy'),
                        HTTPError(SOURCE['url'],429,'slow',{},None), URLError('invalid certificate')]:
            with self.subTest(failure=type(failure).__name__):
                result = self.catalog(self.transfer(failure),self.fail,[prior])
                self.assertEqual(result['sources'][0]['status'],'error')
                self.assertEqual(result['events'],prior['events'])
        result = self.catalog(self.transfer([]),self.fail,[prior])
        self.assertEqual(result['events'],[])
        self.assertEqual(result['sources'][0]['status'],'ok')

    def test_both_unreachable_retains_only_unexpired_prior_and_no_credit(self):
        prior = refresh.build_catalog([SOURCE],lambda *_:[ROW],[],START-timedelta(hours=3))
        def unavailable(*args):
            raise TIMEOUT
        result = self.catalog(self.transfer(TIMEOUT),unavailable,[prior])
        self.assertEqual(result['events'],prior['events'])
        self.assertEqual(health_receipt.effective_coverage(result['sources'],NOW.isoformat(),ENV)['successful'],0)
        prior['events'][0]['expires_at']=START.isoformat()
        self.assertFalse(self.catalog(self.transfer(TIMEOUT),unavailable,[prior])['events'])

    def test_no_credit_for_other_runs_replays_late_or_changed_inputs(self):
        raw = self.transfer([ROW])
        self.assertNotIn('mcmc',first.receive(NOW,ENV))
        for change in [dict(GITHUB_RUN_ID='102'),dict(GITHUB_EVENT_NAME='push'),
                       dict(GITHUB_SHA='0'*40),dict(GITHUB_RUN_ATTEMPT='2'),
                       dict(GITHUB_REF='refs/heads/other'),dict(GITHUB_EVENT_NAME='pull_request')]:
            self.assertFalse(first.receive(NOW,dict(ENV,FIRST_READS=raw,**change)))
        for stamp in [START-timedelta(seconds=1),START+timedelta(minutes=10)]:
            self.assertFalse(first.receive(stamp,dict(ENV,FIRST_READS=raw)))
        self.assertFalse(first.receive(NOW,dict(ENV,FIRST_READS=raw[:-6])))
        self.state.return_value='held'
        self.assertNotIn('mcmc',first.receive(NOW,dict(ENV,FIRST_READS=raw)))

    def test_verified_current_snapshot_can_survive_ordinary_morning_recovery(self):
        before=self.catalog(self.transfer([ROW]), self.fail)
        proof=dict(run_id='101',attempt='1',event='repository_dispatch',commit='a'*40,
            started_at='2026-12-22T08:31:00Z',completed_at='2026-12-22T08:40:00Z',outcome='success',
            receipt_sha256='b'*64,coverage=dict(required=2,successful=1))
        status=dict(schema=1,stage='public',latest_deployment=proof,scheduled={'2026-12-22':proof})
        later = NOW + timedelta(minutes=35)
        env = dict(ENV,GITHUB_RUN_ID='102')
        prior = morning_roles.proven_roles(before,status,[SOURCE],later,env)
        self.assertIn('mcmc',prior)
        recovered=refresh.build_catalog([SOURCE],self.fail,[before],later,earlier=prior)
        self.assertEqual(recovered['events'],before['events'])
        self.assertEqual(health_receipt.effective_coverage(recovered['sources'],later.isoformat(),env)['successful'],1)
        before['sources'][0]['first_check']['run_id']='200'
        self.assertFalse(morning_roles.proven_roles(before,status,[SOURCE],later,env))

    def test_no_new_jobs_or_automatic_checks_on_pr_or_recovery(self):
        workflow=(Path(__file__).parents[1]/'.github/workflows/pages.yml').read_text()
        self.assertIn('python3 first_reads.py',workflow)
        self.assertIn('needs.discover.outputs.first_reads',workflow)
        self.assertIn('github.event_name != \'pull_request\'',workflow)
        self.assertEqual(workflow.count('cron:'),8)
        for event in ('pull_request','workflow_dispatch'):
            self.assertFalse(first.allowed(dict(ENV,GITHUB_EVENT_NAME=event)))
        for minute in ('05','5'):
            self.assertFalse(first.allowed(dict(ENV,SCHEDULE_EXPRESSION=minute+' 09 * * *')))

    def test_transfer_keeps_approval_denials_on_late_delivery(self):
        denied = HTTPError(SOURCE['url'],403,'no',{},None)
        raw = self.transfer(denied)
        late = first.receive(NOW+timedelta(minutes=7),dict(ENV,FIRST_READS=raw))
        self.assertIn('mcmc',late)
        self.assertIsNone(late['mcmc'][2])
        self.assertNotIn('mcmc-jummah',late)

    def test_host_denial_propagates_across_roles_and_jobs(self):
        url = 'https://mcmcnj.org/robots.txt'
        def read(path, **kw):
            if path.startswith('https://mcmcnj.org/'):
                raise HTTPError(url,429,'limited',{},None)
            raise TIMEOUT
        with patch.object(ps,'_read',side_effect=read) as network:
            raw=first.collect(START,ENV)
            self.assertEqual(sum(call.args[0]==url for call in network.call_args_list),1)
            with ps.publication_access():
                result=first.receive(NOW,dict(ENV,FIRST_READS=raw))
                self.assertEqual(set(result),{'mcmc','mcmc-jummah'})
                with self.assertRaises(HTTPError):
                    ps.read_public(SOURCE['url'])
                self.assertEqual(sum(call.args[0]==url for call in network.call_args_list),1)

    def test_transport_has_only_three_attempts_including_second_runner_and_deferred_read(self):
        import time
        url = 'https://icnaconvention.org/robots.txt'
        source = first.SOURCES['icna-national']
        with patch.object(ps, 'build_opener') as network, patch.object(ps.time,'sleep'):
            network.return_value.open.side_effect=TIMEOUT
            raw=first.collect(START,ENV)
            with ps.publication_access():
                initial=first.receive(NOW,dict(ENV,FIRST_READS=raw))
                self.assertFalse(initial)
                reader=ps.collect_direct([source],NOW,ps.fetch_events,time.monotonic()+90)
                with self.assertRaises(URLError):
                    reader(source['id'],NOW)
            self.assertEqual(sum(call.args[0].full_url==url for call in network.return_value.open.call_args_list),3)

    def test_no_cross_date_or_secondhand_credit(self):
        midnight=datetime(2026,12,23,5,tzinfo=timezone.utc)
        raw=self.transfer([ROW],midnight-timedelta(seconds=10))
        self.assertFalse(first.receive(midnight,dict(ENV,FIRST_READS=raw)))
        result=self.catalog(self.transfer([ROW]), self.fail)
        row=result['sources'][0]
        for edited in (dict(row,id='iceb'),dict(row,morning_check={}),dict(row,last_success=NOW.isoformat())):
            self.assertEqual(health_receipt.effective_coverage([edited],NOW.isoformat(),ENV)['successful'],0)

    def test_oversize_never_turns_into_permission_to_retry_a_denied_origin(self):
        def read(key, when):
            if key=='mcmc':
                return [dict(ROW,title='Class '+str(i)) for i in range(180)]
            raise HTTPError('https://icnaconvention.org/',403,'stop',{},None)
        with patch.object(ps,'fetch_events',side_effect=read):
            data=first.collect(START,ENV)
        self.assertLess(len(data),66000)
        result=first.receive(NOW,dict(ENV,FIRST_READS=data))
        self.assertIsNone(result['icna-national'][2])
        self.assertIsNone(result['mcmc'][2])

    def test_real_parser_cancellation_and_change_vs_offline_receipt(self):
        from unittest.mock import Mock
        import json
        body=json.dumps({'status':'connected','events':[
          {'title':'New session','location':'MCMC','datetime':'2026-12-23T21:00:00+00:00'},
          {'title':'Cancelled session','location':'MCMC','datetime':'2026-12-23T23:00:00+00:00'}]})
        def read(url,**kwargs):
            if url.endswith('/v1/events'):
                return body
            if url.endswith('.pdf'):
                return b'changed timetable'
            return 'Annual convention cancelled.'
        with patch.object(ps,'read_public',side_effect=read):
            data=first.collect(START,ENV)
        initial=first.receive(NOW,dict(ENV,FIRST_READS=data))
        forbid=Mock(side_effect=AssertionError('duplicate'))
        result=refresh.build_catalog(list(first.SOURCES.values()),forbid,[],NOW,initial=initial)
        forbid.assert_not_called()
        self.assertEqual([e['title'] for e in result['events']],['New session'])
        self.assertEqual({s['id']:s['status'] for s in result['sources']},
                         {'mcmc':'ok','mcmc-jummah':'error','icna-national':'ok',
                          'iceb':'error','iceb-jummah':'error','mcnj-website':'error','icmc-mercer':'error',
                          'ismc':'error','mcsc':'error','tawheed-edison':'error',
                          'isbr':'error','ichc':'error'})
        self.assertEqual(health_receipt.effective_coverage(result['sources'],NOW.isoformat(),ENV),
                         {'required':12,'successful':2})

    def test_missing_expected_transfer_blocks_hosts_before_page_review(self):
        from mosque_coverage import inspect
        raw = self.transfer([ROW])
        for bad in ('',raw[:-4], self.transfer([ROW],env=dict(ENV,GITHUB_RUN_ID='77'))):
            env=dict(ENV, GITHUB_JOB='publish', SCHEDULE_EXPRESSION='30 08 * * *', FIRST_READS=bad)
            with ps.publication_access(),patch.object(ps,'_read') as read:
                initial = first.receive(NOW,env)
                self.assertEqual(set(initial),first.ROLES)
                self.assertTrue(all(row[2] is None for row in initial.values()))
                for url in ('https://mcmcnj.org/', 'https://icnaconvention.org/'):
                    inspect(url,ps.read_public)
                read.assert_not_called()
                prior=refresh.build_catalog([SOURCE],lambda *_:[ROW],[],START)
                out=refresh.build_catalog([SOURCE],self.fail,[prior],NOW,initial=initial)
                self.assertEqual(out['events'],prior['events'])
                self.assertEqual(out['sources'][0]['status'],'error')
        for minute in ('5','05'):
            env=dict(ENV,GITHUB_JOB='publish',SCHEDULE_EXPRESSION=minute+' 9 * * *')
            self.assertEqual(first.receive(NOW,env),{})

    def test_first_attempt_time_survives_hold(self):
        result=self.catalog(self.transfer(ValueError('changed')),self.fail)
        self.assertEqual(result['sources'][0]['last_attempt'],START.isoformat())

    def test_early_direct_roles_use_real_adapters_with_distinct_proofs(self):
        from test_local_program_sources import card
        from test_mosque_program_sources import directory, MCNJ_URL, URL
        home = 'https://www.icebnj.net/'
        mercer = 'https://icmcmasjid.org/'
        pages = {
            home+'events/': card('Family night', 'family-night', 'December 25, 2026'),
            home: 'First Jummah English Bayan: 12:00 pm Khutbah: 12:25 pm Iqamah: 12:30 pm '
                  'Second Jummah English Bayan: 1:00 pm Khutbah: 1:25 pm Iqamah: 1:30 pm',
            MCNJ_URL: directory('25 December, 2026'),
            URL: '<h1>Community Day</h1><article>Registration required.</article>',
            mercer: 'Islamic Circle of Mercer County',
            mercer+'our-events/': 'No events',
            mercer+'programs/': 'No programs',
        }
        with patch.object(ps, 'read_public', side_effect=lambda url, **kw: pages[url]):
            raw = first.collect(START, ENV)
        initial = first.receive(NOW, dict(ENV, FIRST_READS=raw))
        keys = {'iceb', 'iceb-jummah', 'mcnj-website', 'icmc-mercer'}
        self.assertTrue(keys <= initial.keys())
        sources = [s for s in ps.SOURCES if s['id'] in keys]
        result = refresh.build_catalog(sources, self.fail, [], NOW, initial=initial)
        self.assertEqual({e['url'] for e in result['events']}, {home, home+'events/family-night/', URL})
        self.assertEqual(health_receipt.effective_coverage(result['sources'], NOW.isoformat(), ENV),
                         {'successful': 4, 'required': 4})
        self.assertTrue(all(s['last_success'] == START.isoformat() for s in result['sources']))

    def test_detail_links_cannot_switch_organizers_or_use_open_redirects(self):
        for key in ('iceb', 'mcnj-website', 'icmc-mercer'):
            for url in ('https://www.icebnj.net.attacker.example/events/class/',
                        'https://mcnjonline.com/events/class/?next=https://example.org/',
                        'https://icmcmasjid.org/../private', 'https://icmcmasjid.org@other.example/'):
                with self.subTest(key=key, url=url), self.assertRaises(ValueError):
                    first.facts(key, [dict(ROW, url=url)], START.isoformat())

    def test_iceb_policy_denial_blocks_both_roles_and_preserves_original_expiry(self):
        calendar = 'https://www.icebnj.net/events/'
        robots = 'https://www.icebnj.net/robots.txt'
        def read(url, **kw):
            if url == robots:
                raise HTTPError(robots, 403, 'stop', {}, None)
            raise TIMEOUT
        with patch.object(ps, '_read', side_effect=read) as network:
            raw = first.collect(START, ENV)
            with ps.publication_access():
                initial = first.receive(NOW, dict(ENV, FIRST_READS=raw))
                self.assertEqual(set(initial), {'iceb', 'iceb-jummah'})
                with self.assertRaises(HTTPError):
                    ps.read_public(calendar)
            self.assertEqual(sum(c.args[0] == robots for c in network.call_args_list), 1)
        sources = [first.SOURCES[key] for key in initial]
        prior = refresh.build_catalog(sources[:1], lambda *_: [dict(ROW, url=calendar)], [], START)
        result = refresh.build_catalog(sources, self.fail, [prior], NOW, initial=initial)
        self.assertEqual(result['events'], prior['events'])
        self.assertEqual(health_receipt.effective_coverage(result['sources'], NOW.isoformat(), ENV)['successful'], 0)

    def test_early_budget_does_not_change_missing_robots_or_allow_extra_network(self):
        url = 'https://www.icebnj.net/events/'
        policy = 'https://www.icebnj.net/robots.txt'
        with patch.object(ps.time, 'monotonic', return_value=100) as clock, ps.publication_access(single_attempt=True):
            with patch.object(ps, '_read', side_effect=[HTTPError(policy, 404, 'missing', {}, None), 'events']):
                self.assertEqual(ps.read_public(url), 'events')
            clock.return_value = 166
            with patch.object(ps, 'build_opener') as network:
                with self.assertRaises(TimeoutError):
                    ps.read_public(url)
                network.assert_not_called()
        self.assertIsNone(ps._first_read_deadline)

    def test_iceb_roles_and_optional_audit_share_one_robots_timeout_per_pass(self):
        self.check_paired_policy(TIMEOUT)

    def test_short_policy_response_cannot_trigger_repeat_reads_for_a_second_role(self):
        from http.client import IncompleteRead
        self.check_paired_policy(IncompleteRead(b'User-agent: *'))

    def check_paired_policy(self, error):
        from http.client import IncompleteRead
        import time
        url = 'https://www.icebnj.net/robots.txt'
        sources = [first.SOURCES[k] for k in ('iceb', 'iceb-jummah')]
        with patch.object(ps, 'build_opener') as network, patch.object(ps.time, 'sleep'):
            network.return_value.open.side_effect = error
            raw = first.collect(START, ENV)
            with ps.publication_access():
                initial = first.receive(NOW, dict(ENV, FIRST_READS=raw))
                self.assertFalse(initial)
                with self.assertRaises((URLError, IncompleteRead)):
                    ps.read_public(sources[0]['url'])
                reader = ps.collect_direct(sources, NOW, ps.fetch_events, time.monotonic()+90)
                for source in sources:
                    with self.assertRaises((URLError, TimeoutError, IncompleteRead)):
                        reader(source['id'], NOW)
            urls = [c.args[0].full_url for c in network.return_value.open.call_args_list]
            self.assertEqual(urls.count(url), 3)
            self.assertTrue(all(u.endswith('/robots.txt') for u in urls))

    def test_drip_response_is_not_accepted_after_deadline(self):
        class Stream:
            length = 0
            def read1(self, size):
                clock.return_value = 155
                return b'late'
            def read(self, size):
                return self.read1(size)
        with patch.object(ps.time, 'monotonic', return_value=100) as clock:
            with self.assertRaises(TimeoutError):
                ps.checked_body(Stream(), 1000, deadline=150)

    def test_chunked_response_requires_complete_length_and_respects_ceiling(self):
        from http.client import IncompleteRead
        import time
        class Stream:
            def __init__(self, length):
                self.length = length
                self.chunks = iter([b'abc', b'de', b''])
            def read1(self, size):
                value = next(self.chunks)[:size]
                self.length -= len(value)
                return value
        deadline = time.monotonic()+5
        self.assertEqual(ps.checked_body(Stream(5), 8, deadline=deadline), b'abcde')
        self.assertEqual(ps.checked_body(Stream(5), 3, deadline=deadline), b'abcd')
        with self.assertRaises(IncompleteRead):
            ps.checked_body(Stream(6), 8, deadline=deadline)
