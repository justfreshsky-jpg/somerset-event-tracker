from datetime import datetime, timezone
import hashlib, hmac, json, unittest
from cloud_collect import scheduled_day, runtime_budget
from directory_discovery import runtime_budget as directory_budget
from workspace_clock import verify

class EveningCycleTests(unittest.TestCase):
    def test_authenticated_stages_and_dst(self):
        for stamp,stage,schedule,day in [
            ('2026-12-08T22:03:00Z','directory','0 22 * * *','2026-12-09'),
            ('2027-03-13T22:03:00Z','directory','0 22 * * *','2027-03-14'),
            ('2027-03-14T21:03:00Z','directory','0 21 * * *','2027-03-15'),
            ('2026-12-09T07:03:00Z','discovery','0 7 * * *','2026-12-09'),
            ('2027-03-14T07:03:00Z','discovery','0 7 * * *','2027-03-14'),
            ('2027-03-15T06:03:00Z','discovery','0 6 * * *','2027-03-15')]:
            now=datetime.fromisoformat(stamp.replace('Z','+00:00'))
            from zoneinfo import ZoneInfo
            raw=json.dumps(dict(version=1,stage=stage,date=now.astimezone(ZoneInfo('America/New_York')).date().isoformat(),issued_at=stamp,id='a'*32))
            secret='b'*64
            event=dict(action='freshsky-clock',client_payload=dict(claim=raw,signature=hmac.new(secret.encode(),raw.encode(),hashlib.sha256).hexdigest()))
            self.assertEqual(verify(event,secret,now),(schedule,stage))
            self.assertEqual(scheduled_day(now,schedule),day)
            budget=directory_budget if stage=='directory' else runtime_budget
            self.assertGreater(budget(now,{'SCHEDULE_EXPRESSION':schedule}),0)
    def test_wrong_season_and_late_directory_are_rejected(self):
        now=datetime(2026,12,8,22,3,tzinfo=timezone.utc)
        self.assertIsNone(scheduled_day(now,'0 21 * * *'))
        self.assertIsNone(scheduled_day(datetime(2026,12,9,1,tzinfo=timezone.utc),'0 22 * * *'))

    def test_verified_approval_floor_is_signed_and_limited_to_this_cycle(self):
        now=datetime(2026,12,12,8,33,tzinfo=timezone.utc)
        claim=dict(version=1,stage='publication',date='2026-12-12',issued_at='2026-12-12T08:33:00.000Z',id='a'*32)
        secret='b'*64
        for floor,valid in [('2026-12-11T22:00:00.000Z',True),('2026-12-11T21:59:59.999Z',False),
                            ('2026-12-12T08:33:00.001Z',False),('invalid',False)]:
            raw=json.dumps(dict(claim,approval_floor=floor))
            signature=hmac.new(secret.encode(),raw.encode(),hashlib.sha256).hexdigest()
            event=dict(action='freshsky-clock',client_payload=dict(claim=raw,signature=signature))
            if valid:
                self.assertEqual(verify(event,secret,now),('30 8 * * *','publication'))
                event['client_payload']['claim']=raw.replace('22:00','23:00')
            with self.assertRaises(ValueError):
                verify(event,secret,now)
