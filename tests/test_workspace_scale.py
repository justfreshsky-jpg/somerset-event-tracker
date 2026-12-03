import base64
import copy
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import io
import json
import unittest
from unittest.mock import patch

import cloud_collect as collector
import dynamic_organizers as dynamic
import organizer_approvals as approvals
import health_status
import workspace_clock as clock
from test_dynamic_organizers import profile, NOW, START, iso
import mosque_affiliations


class WorkspaceScaleTests(unittest.TestCase):
    def profiles(self, count):
        return [dict(profile(), id='directory-'+format(i,'020x'), official_host=f'mosque-{i}.org',
                     source_urls=[f'https://mosque-{i}.org/']) for i in range(count)]

    def test_thousands_of_minimal_approvals_survive_multipart_transfer(self):
        reviewed = copy.deepcopy(mosque_affiliations.REGISTRY['mosques'] + mosque_affiliations.ORGANIZERS)
        snapshot = dict(version=2, kind=approvals.KIND, approvals=approvals.initial(reviewed)['approvals'],
                        new_organizers=self.profiles(2000), automatic_run=dict(
                            id=str(int(START.timestamp()*1000))+'-123', trigger_source=approvals.TRIGGER,
                            started_at=iso(START), completed_at=iso(START+timedelta(seconds=30))))
        text = json.dumps(snapshot, separators=(',',':'))
        parts = [text[i:i+12000] for i in range(0,len(text),12000)]
        run = snapshot['automatic_run']['id']
        manifest = dict(version=3,kind='organizer-approval-manifest',run_id=run,parts=len(parts),sha256=hashlib.sha256(text.encode()).hexdigest())
        rows = [[iso(START),json.dumps(manifest)]] + [[iso(START),json.dumps(dict(version=3,kind='organizer-approval-part',run_id=run,index=i,text=t))] for i,t in enumerate(parts)]
        def encode(rows):
            f=io.StringIO();w=csv.writer(f);w.writerow(['run_started_at','public_event_batch_json']);w.writerows(rows);return f.getvalue()
        incoming = approvals.intake(encode(rows),reviewed,NOW)
        saved = approvals.merge(approvals.initial(reviewed),incoming,reviewed,NOW)
        self.assertEqual(len(saved['new_organizers']),2000)
        self.assertGreater(len(approvals.encoded(saved)[0]),128*1024)
        for bad in [rows[:-1], [rows[0],rows[2],rows[1],*rows[3:]], [rows[0],*rows[2:]]]:
            with self.assertRaises(ValueError): approvals.intake(encode(bad),reviewed,NOW)
        invalid=copy.deepcopy(rows);invalid[1][1]=invalid[1][1].replace('mosque-0.org','mosque-9.org')
        with self.assertRaises(ValueError): approvals.intake(encode(invalid),reviewed,NOW)

    def test_every_approved_seed_is_scanned_and_partial_stays_partial(self):
        urls=[f'https://mosque-{i}.org/' for i in range(2000)]
        def scan(url, deadline):
            if url==urls[-1]: raise OSError('fixture inaccessible')
            return [dict(source_url=url,url=url+'events/'+str(i)) for i in range(3)]
        result=collector.collect(urls,scan_fn=scan)
        self.assertEqual(result['coverage'],dict(required=2000,successful=1999))
        self.assertEqual(len(result['batch']['candidates']),5998)
        collector.validate_result(result)

    def test_large_github_content_uses_pinned_blob(self):
        raw=b'x'*1100000;sha='a'*40;calls=[]
        def api(method,path):
            calls.append(path);return dict(encoding='base64',content=base64.b64encode(raw).decode())
        self.assertEqual(health_status.content_bytes(api,dict(encoding='none',sha=sha,size=len(raw)),16000000),raw)
        self.assertEqual(calls,['/git/blobs/'+sha])

    def test_clock_signatures_dst_and_manual_proof(self):
        secret='a'*64
        for stamp,stage,schedule in [('2027-03-14T07:03:00Z','discovery','0 7 * * *'),('2027-03-15T06:03:00Z','discovery','0 6 * * *'),('2026-12-04T08:33:00Z','publication','30 8 * * *'),('2026-12-04T09:08:00Z','recovery','5 9 * * *')]:
            now=datetime.fromisoformat(stamp.replace('Z','+00:00'))
            claim=dict(version=1,stage=stage,date=stamp[:10],issued_at=stamp,id='f'*32)
            raw=json.dumps(claim);sig=hmac.new(secret.encode(),raw.encode(),hashlib.sha256).hexdigest()
            event=dict(action='freshsky-clock',client_payload=dict(claim=raw,signature=sig))
            self.assertEqual(clock.verify(event,secret,now),(schedule,stage))
            for t in [now-timedelta(seconds=1),now+timedelta(minutes=26)]:
                with self.assertRaises(ValueError):clock.verify(event,secret,t)
            with self.assertRaises(ValueError):clock.verify(event,'b'*64,now)
        self.assertFalse(clock.automatic({'GITHUB_EVENT_NAME':'workflow_dispatch','WORKSPACE_AUTOMATIC':'true'}))
        self.assertFalse(clock.automatic({'GITHUB_EVENT_NAME':'repository_dispatch'}))
        self.assertTrue(clock.automatic({'GITHUB_EVENT_NAME':'repository_dispatch','WORKSPACE_AUTOMATIC':'true'}))

    def test_late_discovery_preserves_publication_window(self):
        env={'SCHEDULE_EXPRESSION':'0 07 * * *'}
        self.assertEqual(collector.runtime_budget(datetime(2027,3,14,7,0,tzinfo=timezone.utc),env),1185)
        self.assertEqual(collector.runtime_budget(datetime(2026,12,4,7,0,tzinfo=timezone.utc),env),3600)
        self.assertEqual(collector.runtime_budget(datetime(2026,12,4,8,25,tzinfo=timezone.utc),env),0)

    def test_conditional_recovery_can_replace_partial_original_but_not_healthy_or_manual(self):
        from test_cloud_collect import ENV, RUN
        now = datetime(2026,12,2,9,7,tzinfo=timezone.utc)
        prior_result={'batch':{'version':2,'events':[],'candidates':[],'gaps':['deadline']},'coverage':{'required':2,'successful':1}}
        prior,_=collector.proof({},RUN,ENV,datetime(2026,12,2,7,3,tzinfo=timezone.utc),prior_result)
        env=dict(ENV,GITHUB_RUN_ID='777',SCHEDULE_EXPRESSION='5 9 * * *',PUBLIC_RECOVERY_DUE='true')
        run=dict(RUN,id=777,created_at='2026-12-02T09:05:00Z',run_started_at='2026-12-02T09:05:00Z')
        fixed={'batch':{'version':2,'events':[],'candidates':[],'gaps':[]},'coverage':{'required':2,'successful':2}}
        recovered,_=collector.proof(prior,run,env,now,fixed)
        self.assertEqual(recovered['scheduled']['2026-12-02']['run_id'],'777')
        self.assertFalse(collector.recovery_allowed(recovered['scheduled']['2026-12-02'],dict(run,id=778),dict(env,GITHUB_RUN_ID='778')))
        for extra in [dict(GITHUB_EVENT_NAME='workflow_dispatch'),dict(GITHUB_RUN_ATTEMPT='2'),dict(PUBLIC_RECOVERY_DUE='false')]:
            self.assertFalse(collector.recovery_allowed(prior['scheduled']['2026-12-02'],run,dict(env,**extra)))
