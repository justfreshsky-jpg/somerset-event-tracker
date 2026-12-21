"""Synthetic paired publications. Never contact the publisher or an organizer."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import discovery
import health_receipt
import refresh
import public_sources

FIRST = datetime(2026,12,21,8,33,tzinfo=timezone.utc)
LATER = FIRST + timedelta(minutes=35)
ENV = dict(GITHUB_EVENT_NAME='repository_dispatch', GITHUB_SHA='a'*40,
           GITHUB_RUN_ATTEMPT='1', GITHUB_RUN_ID='102')
ROLE = dict(id='mcmc', name='Fixture', url='https://example.org/events', state='NJ', tz='America/New_York')
OTHER = dict(ROLE,id='iceb')
ROW = dict(id='fixture',title='Class',url=ROLE['url'],start='2026-12-23',city='Edison',venue='1 Example Street')

class MorningRoleTests(unittest.TestCase):
    def setUp(self):
        def read(key, now):
            if key==OTHER['id']:
                raise TimeoutError()
            return [ROW]
        self.before=refresh.build_catalog([ROLE,OTHER],read,[],FIRST)
        self.previous=dict(run_id='101',attempt='1',event='repository_dispatch',commit='a'*40,
            started_at='2026-12-21T08:32:00Z',completed_at='2026-12-21T08:42:00Z',outcome='success',
            receipt_sha256='b'*64,coverage=dict(required=2,successful=1))
        self.proof=dict(schema=1,stage='public',latest_deployment=self.previous,
                        scheduled={'2026-12-21':self.previous})
        patcher=patch('mosque_affiliations.source_state',return_value='approved')
        self.state=patcher.start()
        self.addCleanup(patcher.stop)

    def selection(self,env=ENV,now=LATER):
        from morning_roles import proven_roles
        return proven_roles(self.before,self.proof,[ROLE,OTHER,discovery.SOURCE],now,env)

    def test_recovery_rechecks_gaps_keeps_first_success_and_original_expiry(self):
        def read(key,now):
            self.assertEqual(key,'iceb')
            return []
        earlier=self.selection()
        self.assertEqual(set(earlier),{'mcmc'})
        result=refresh.build_catalog([ROLE,OTHER],read,[self.before],LATER,earlier=earlier)
        self.assertEqual(result['events'],self.before['events'])
        saved=result['sources'][0]
        self.assertEqual(saved['last_attempt'],FIRST.isoformat())
        self.assertEqual(saved['last_success'],FIRST.isoformat())
        self.assertEqual(saved['morning_check']['run_id'],'101')
        self.assertEqual(health_receipt.effective_coverage(result['sources'],LATER.isoformat(),ENV),
                         {'required':2,'successful':2})
        for env in [None,dict(ENV,GITHUB_RUN_ID='101'),dict(ENV,GITHUB_EVENT_NAME='push'),dict(ENV,GITHUB_RUN_ATTEMPT='2')]:
            self.assertEqual(health_receipt.effective_coverage(result['sources'],LATER.isoformat(),env)['successful'],1)
        for change in [dict(id='daily-discovery'),dict(last_success=LATER.isoformat()),
                       dict(last_attempt=LATER.isoformat()),dict(status='error'),dict(morning_check={})]:
            self.assertEqual(health_receipt.effective_coverage([dict(saved,**change)],LATER.isoformat(),ENV)['successful'],0)

    def test_no_stale_push_manual_replay_changed_grant_or_different_commit(self):
        for change in [dict(GITHUB_SHA='c'*40),dict(GITHUB_RUN_ID='101'),dict(GITHUB_RUN_ATTEMPT='2'),
                       dict(GITHUB_EVENT_NAME='workflow_dispatch'),dict(GITHUB_EVENT_NAME='push')]:
            self.assertEqual(self.selection(dict(ENV,**change)),{})
        for now in [FIRST-timedelta(minutes=1), LATER+timedelta(days=1), FIRST+timedelta(hours=2)]:
            self.assertEqual(self.selection(now=now),{})
        for change in [dict(event='push'),dict(attempt='2'),dict(outcome='failure'),dict(receipt_sha256=None),
                       dict(completed_at='2026-12-21T11:00:00Z')]:
            with patch.dict(self.previous,change):
                self.assertEqual(self.selection(),{})
        with patch.dict(self.proof,scheduled={}):
            self.assertEqual(self.selection(),{})
        row=self.before['sources'][0]
        for change in [dict(url='https://elsewhere.example/'),dict(status='error'),
                       dict(last_success=LATER.isoformat()),dict(morning_check={})]:
            with patch.dict(row,change):
                self.assertEqual(self.selection(),{})
        with patch.dict(self.before['events'][0],expires_at=LATER.isoformat()):
            self.assertEqual(self.selection(),{})
        self.state.return_value='expired_or_invalid'
        self.assertEqual(self.selection(),{})

    def test_original_empty_is_a_real_result_and_never_repopulates_from_local(self):
        self.before['events']=[]
        self.before['sources'][0]['event_count']=0
        earlier=self.selection()
        self.assertEqual(set(earlier),{'mcmc'})
        self.assertEqual(refresh.build_catalog([ROLE],self.fail,[self.before],LATER,earlier=earlier)['events'],[])

    def test_full_calendar_iceb_gets_a_late_transport_check(self):
        import time
        calls=[]
        def fetch(key,now):
            calls.append(key)
            if len(calls)==1:
                raise TimeoutError()
            return []
        with patch.object(public_sources.time,'sleep'):
            get=public_sources.collect_direct([OTHER],LATER,fetch,time.monotonic()+90)
            self.assertEqual(get('iceb',LATER),[])
        self.assertEqual(calls,['iceb','iceb'])

    def test_iceb_paging_inherits_late_deadline(self):
        import time
        clocks=[]
        def read(url,**kwargs):
            clocks.append(public_sources._recovery_deadline.get())
            if len(clocks)==1:
                raise TimeoutError()
            return 'No events' + ('<a href="/events/?pno=2">More</a>' if len(clocks)==2 else '')
        cutoff=time.monotonic()+55
        with patch.object(public_sources,'read_public',side_effect=read),patch.object(public_sources.time,'sleep'):
            get=public_sources.collect_direct([OTHER],LATER,public_sources.fetch_events,cutoff)
            self.assertEqual(get('iceb',LATER),[])
        self.assertEqual(clocks,[None,cutoff,cutoff])
