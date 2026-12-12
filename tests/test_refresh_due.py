from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import unittest
from refresh_due import already_updated
from health_receipt import FILES
from health_status import merge_status


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 30, 16, 17, tzinfo=timezone.utc)
        self.assets = {name: name.encode() for name in FILES}
        self.assets['health.json'] = json.dumps({'files': {
            name: hashlib.sha256(value).hexdigest() for name, value in self.assets.items()
        }}).encode()
        record = dict(run_id='123', attempt='1', event='schedule', commit='a'*40,
                      started_at='2026-11-30T14:17:00Z', completed_at='2026-11-30T14:25:00Z',
                      outcome='success', coverage={'required': 30, 'successful': 30},
                      receipt_sha256=hashlib.sha256(self.assets['health.json']).hexdigest())
        self.status = dict(schema=1, stage='public', scheduled={'2026-11-30': record},
                           latest_deployment=deepcopy(record))

    def test_only_early_source_push_waits_for_valid_discovery(self):
        from unittest.mock import patch
        from refresh_due import push_ready
        early = datetime(2026, 12, 12, 5, 5, tzinfo=timezone.utc)
        with patch('cloud_discovery.native_intake', side_effect=ValueError('unavailable')) as intake:
            self.assertFalse(push_ready({'GITHUB_EVENT_NAME':'push'}, early))
            self.assertTrue(push_ready({'GITHUB_EVENT_NAME':'repository_dispatch'}, early))
            self.assertTrue(push_ready({'GITHUB_EVENT_NAME':'push'}, early.replace(hour=9)))
            self.assertEqual(intake.call_count, 1)
        with patch('cloud_discovery.native_intake', return_value=([], early, {})):
            self.assertTrue(push_ready({'GITHUB_EVENT_NAME':'push'}, early))

    def check(self):
        return already_updated(self.status, self.now, self.assets.__getitem__)

    def test_recovery_checks_publisher_ui_and_both_catalog_destinations(self):
        from unittest.mock import patch
        from refresh_due import PUBLISHER, VIEWER, read_public
        with patch('refresh_due.read_asset') as read:
            read.side_effect = lambda origin, name: b'home' if origin == VIEWER else b'events'
            self.assertEqual(read_public('index.html'), b'events')
            read.assert_called_once_with(PUBLISHER, 'index.html')
            for name in ('health.json', 'events.json', 'catalog/us-NJ.json'):
                with self.assertRaisesRegex(ValueError, 'differs'):
                    read_public(name)
            read.return_value = b'matching'
            read.side_effect = None
            self.assertEqual(read_public('events.json'), b'matching')

    def test_eastern_window_across_dst(self):
        from refresh_due import in_refresh_window
        for day, hours in [('2026-12-01', [8, 9]), ('2027-03-14', [7, 8]), ('2027-11-07', [8, 9])]:
            for hour in [7, 8, 9, 10]:
                at = datetime.fromisoformat(f'{day}T{hour:02}:30:00+00:00')
                self.assertEqual(in_refresh_window(at), hour in hours)

    def test_verified_update_and_no_change_skip_more_publications(self):
        self.assertTrue(self.check())
        self.status['latest_deployment']['event'] = 'push'
        self.assertTrue(self.check())

    def test_manual_and_incomplete_automatic_evidence_do_not_skip(self):
        record = self.status['scheduled']['2026-11-30']
        record['attempt'] = '2'
        self.assertFalse(self.check())
        record['attempt'] = '1'
        record['coverage']['successful'] = 29
        self.assertFalse(self.check())
        record['coverage']['successful'] = 30
        record['outcome'] = 'failure'
        self.assertFalse(self.check())

    def test_stale_receipt_and_individual_asset_do_not_skip(self):
        self.assets['events.json'] = b'old catalog'
        self.assertFalse(self.check())
        self.assets['health.json'] = b'old receipt'
        self.assertFalse(self.check())

    def test_future_time_and_previous_day_proof_do_not_skip(self):
        self.status['latest_deployment']['completed_at'] = '2026-11-30T23:00:00Z'
        self.assertFalse(self.check())
        self.status['latest_deployment']['completed_at'] = '2026-11-30T14:25:00Z'
        self.status['scheduled']['2026-11-30']['started_at'] = '2026-11-29T14:17:00Z'
        self.assertFalse(self.check())

    def test_missing_proof_and_network_errors_reach_recovery_fallback(self):
        self.status['scheduled'] = {}
        with self.assertRaises(KeyError):
            self.check()

    def test_unreadable_receipt_enables_recovery_without_writing_status(self):
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import refresh_due
        with TemporaryDirectory() as folder:
            output = Path(folder) / 'output'
            with patch.dict('os.environ', {'GITHUB_EVENT_NAME': 'schedule',
                    'GITHUB_TOKEN': 'test-double', 'GITHUB_OUTPUT': str(output)}):
                with patch('refresh_due.in_refresh_window', return_value=True), patch('refresh_due.api_client', side_effect=OSError('offline')):
                    refresh_due.main()
            self.assertTrue(output.read_text().endswith('refresh=true\n'))

    def test_later_native_schedule_recovers_failed_day_but_not_manual_rerun(self):
        from health_status import REPOSITORY
        self.status['scheduled']['2026-11-30']['outcome'] = 'failure'
        run = dict(id=456, run_attempt=1, event='schedule', head_sha='a'*40,
                   head_branch='main', path='.github/workflows/pages.yml',
                   created_at='2026-11-30T15:17:00Z', run_started_at='2026-11-30T15:18:00Z')
        env = dict(GITHUB_REPOSITORY=REPOSITORY, GITHUB_REF='refs/heads/main',
                   GITHUB_RUN_ID='456', GITHUB_RUN_ATTEMPT='1', GITHUB_EVENT_NAME='schedule',
                   GITHUB_SHA='a'*40, VERIFY_RESULT='success', PUBLISH_RESULT='success',
                   PUBLISH_RECEIPT='b'*64, PUBLISH_COVERAGE='30/30')
        recovered = merge_status(self.status, run, env, self.now)
        self.assertEqual(recovered['scheduled']['2026-11-30']['run_id'], '456')
        run['run_attempt'] = 2
        env['GITHUB_RUN_ATTEMPT'] = '2'
        manual = merge_status(self.status, run, env, self.now)
        self.assertEqual(manual['scheduled']['2026-11-30']['outcome'], 'failure')


if __name__ == '__main__':
    unittest.main()

class SeasonalCandidateTests(unittest.TestCase):
    def test_padded_registration_preserves_all_six_slots_and_discovery_routing(self):
        from pathlib import Path
        import re
        from refresh_due import normalize_schedule, SCHEDULES
        source = (Path(__file__).parents[1]/'.github/workflows/pages.yml').read_text()
        registered = re.findall(r"cron: '([^']+)'", source)
        self.assertEqual(len(registered), 8)
        self.assertEqual({normalize_schedule(value) for value in registered}, SCHEDULES)
        self.assertIn("needs.due.outputs.discovery == 'true'", source)

    def test_padded_hours_keep_publication_window_and_reject_other_schedules(self):
        from refresh_due import in_refresh_window, normalize_schedule
        for stamp, raw, expected in [
            ('2026-12-03T08:40:00+00:00', '30 8 * * *', True),
            ('2026-12-03T08:40:00+00:00', '30 7 * * *', False),
            ('2027-03-14T07:40:00+00:00', '30 7 * * *', True),
            ('2027-03-14T08:05:00+00:00', '5 8 * * *', True),
            ('2027-11-07T09:05:00+00:00', '5 9 * * *', True),
            ('2027-11-07T09:35:00+00:00', '5 9 * * *', False),
        ]:
            parts = raw.split()
            padded = ' '.join([parts[0], parts[1].zfill(2), *parts[2:]])
            for expression in (raw, padded):
                with self.subTest(stamp=stamp, expression=expression):
                    self.assertEqual(in_refresh_window(datetime.fromisoformat(stamp), expression), expected)
        for invalid in ('', '0 006 * * *', '0 6,7 * * *', '30 09 * * *', '5 24 * * *',
                        '0 06 * * 1', '0 06 * * * extra', ' 0 06 * * *'):
            with self.subTest(invalid=invalid):
                self.assertIsNone(normalize_schedule(invalid))
                self.assertFalse(in_refresh_window(datetime.fromisoformat('2026-12-03T08:40:00+00:00'), invalid))

    def test_recovery_target_and_seasonal_extras(self):
        from refresh_due import in_refresh_window
        at=lambda s:datetime.fromisoformat(s)
        self.assertTrue(in_refresh_window(at('2026-12-02T08:30:00+00:00'),'30 8 * * *'))
        self.assertTrue(in_refresh_window(at('2026-12-02T09:05:00+00:00'),'5 9 * * *'))
        self.assertFalse(in_refresh_window(at('2026-12-02T08:40:00+00:00'),'30 7 * * *'))
        self.assertTrue(in_refresh_window(at('2027-03-14T08:05:00+00:00'),'5 8 * * *'))
        self.assertFalse(in_refresh_window(at('2027-03-14T08:30:00+00:00'),'30 8 * * *'))
