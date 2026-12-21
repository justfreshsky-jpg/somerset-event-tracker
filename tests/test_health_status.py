import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest

from health_status import ApiError, BRANCH, REPOSITORY, merge_status, publish


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 30, 14, 25, tzinfo=timezone.utc)
        self.env = dict(GITHUB_REPOSITORY=REPOSITORY, GITHUB_REF='refs/heads/main',
                        GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='1', GITHUB_EVENT_NAME='schedule',
                        GITHUB_SHA='a' * 40, VERIFY_RESULT='success', PUBLISH_RESULT='success',
                        PUBLISH_RECEIPT='b' * 64, PUBLISH_COVERAGE='23/23')
        self.run = dict(id=123, run_attempt=1, event='schedule', head_sha='a' * 40,
                        head_branch='main', path='.github/workflows/pages.yml',
                        created_at='2026-11-30T14:17:00Z', run_started_at='2026-11-30T14:18:00Z')

    def merge(self, previous=None):
        return merge_status(previous or {}, self.run, self.env, self.now)

    def test_later_partial_publication_tracks_actual_automatic_delivery(self):
        self.env['PUBLISH_COVERAGE'] = '22/29'
        first = self.merge()
        self.env.update(GITHUB_RUN_ID='124', PUBLISH_COVERAGE='28/29', PUBLISH_RECEIPT='c'*64)
        self.run.update(id=124, created_at='2026-11-30T14:47:00Z', run_started_at='2026-11-30T14:48:00Z')
        self.now += timedelta(minutes=30)
        recovered = self.merge(first)
        day = '2026-11-30'
        self.assertEqual(recovered['scheduled'][day], recovered['latest_deployment'])
        self.assertEqual(recovered['scheduled'][day]['coverage'], {'successful':28,'required':29})
        self.env['PUBLISH_COVERAGE'] = '20/29'
        self.assertEqual(self.merge(first)['scheduled'][day]['coverage']['successful'],20)
        self.env['PUBLISH_RESULT'] = 'failure'
        self.assertEqual(self.merge(first)['scheduled'],first['scheduled'])
        self.env.update(PUBLISH_RESULT='success', GITHUB_RUN_ATTEMPT='2')
        self.run['run_attempt'] = 2
        self.assertEqual(self.merge(first)['scheduled'],first['scheduled'])

    def test_successful_automatic_and_valid_unchanged_revision(self):
        first = self.merge()
        self.assertEqual(first['scheduled']['2026-11-30']['outcome'], 'success')
        self.assertEqual(first['latest_deployment']['coverage'], {'required': 23, 'successful': 23})
        self.now += timedelta(days=1)
        self.run.update(id=124, created_at='2026-12-01T14:17:00Z', run_started_at='2026-12-01T14:18:00Z')
        self.env['GITHUB_RUN_ID'] = '124'
        second = self.merge(first)
        self.assertEqual(second['latest_deployment']['receipt_sha256'], 'b' * 64)
        self.assertEqual(len(second['scheduled']), 2)

    def test_partial_coverage_is_reported_honestly(self):
        self.env['PUBLISH_COVERAGE'] = '22/23'
        self.assertEqual(self.merge()['latest_deployment']['coverage'], {'required': 23, 'successful': 22})

    def test_failure_cancelled_and_skipped_preserve_last_success(self):
        first = self.merge()
        for verify, publication, outcome in [('failure', 'skipped', 'failure'), ('success', 'failure', 'failure'),
                                              ('cancelled', 'skipped', 'cancelled'), ('success', 'skipped', 'skipped')]:
            with self.subTest(outcome=outcome, verify=verify):
                self.now += timedelta(days=1)
                day = self.now.date().isoformat()
                self.run.update(created_at=day+'T14:17:00Z', run_started_at=day+'T14:18:00Z')
                self.env.update(VERIFY_RESULT=verify, PUBLISH_RESULT=publication, PUBLISH_RECEIPT='', PUBLISH_COVERAGE='')
                current = self.merge(first)
                self.assertEqual(current['latest_deployment'], first['latest_deployment'])
                self.assertEqual(current['scheduled'][day]['outcome'], outcome)
                self.assertIsNone(current['scheduled'][day]['receipt_sha256'])

    def test_manual_rerun_does_not_replace_failed_original_schedule(self):
        self.env.update(VERIFY_RESULT='failure', PUBLISH_RESULT='skipped')
        original = self.merge()
        self.run['run_attempt'] = 2
        self.env.update(GITHUB_RUN_ATTEMPT='2', VERIFY_RESULT='success', PUBLISH_RESULT='success')
        self.now += timedelta(hours=1)
        rerun = self.merge(original)
        self.assertEqual(rerun['scheduled']['2026-11-30']['outcome'], 'failure')
        self.assertEqual(rerun['scheduled']['2026-11-30']['attempt'], '1')
        self.assertEqual(rerun['latest_deployment']['attempt'], '2')
        self.assertEqual(self.merge()['scheduled'], {})

    def test_push_and_manual_run_never_create_automatic_evidence(self):
        for event in ('push', 'workflow_dispatch'):
            self.run['event'] = self.env['GITHUB_EVENT_NAME'] = event
            result = self.merge()
            self.assertEqual(result['scheduled'], {})
            self.assertEqual(result['latest_deployment']['event'], event)

    def test_one_second_github_clock_inversion_preserves_original_evidence(self):
        self.env.update(VERIFY_RESULT='failure', PUBLISH_RESULT='skipped')
        original = self.merge()
        self.run.update(run_attempt=2, created_at='2026-11-30T14:20:01Z',
                        run_started_at='2026-11-30T14:20:00Z')
        self.env.update(GITHUB_RUN_ATTEMPT='2', VERIFY_RESULT='success', PUBLISH_RESULT='success')
        result = self.merge(original)
        self.assertEqual(result['scheduled'], original['scheduled'])
        self.assertEqual(result['latest_deployment']['started_at'], self.run['run_started_at'])
        self.assertEqual(result['latest_deployment']['attempt'], '2')
        # The shared discovery/publication validator also accepts native attempts.
        self.run['run_attempt'] = 1
        self.env['GITHUB_RUN_ATTEMPT'] = '1'
        self.assertEqual(self.merge()['scheduled']['2026-11-30']['started_at'],
                         self.run['run_started_at'])

    def test_clock_tolerance_rejects_larger_inversions_and_future_timestamps(self):
        for created, started in [
            ('2026-11-30T14:20:02Z', '2026-11-30T14:20:00Z'),
            ('2026-11-30T14:25:01Z', '2026-11-30T14:25:00Z'),
            ('2026-11-30T14:25:00Z', '2026-11-30T14:25:01Z'),
            ('invalid', '2026-11-30T14:20:00Z'),
        ]:
            with self.subTest(created=created, started=started), self.assertRaises(ValueError):
                merge_status({}, dict(self.run, created_at=created, run_started_at=started),
                             self.env, self.now)

    def test_status_whitelists_fields_and_prunes_to_seven_dates(self):
        first = self.merge()
        first['private'] = 'must not appear'
        first['latest_deployment']['name'] = 'must not appear'
        first['latest_deployment']['coverage']['source_names'] = ['must not appear']
        first['scheduled'] = {str(self.now.date()-timedelta(days=i)): deepcopy(first['scheduled']['2026-11-30']) for i in range(9)}
        result = self.merge(first)
        self.assertEqual(len(result['scheduled']), 7)
        self.assertNotIn('must not appear', json.dumps(result))

    def test_identity_and_timestamp_mismatches_fail_closed(self):
        for field, invalid in [('id', 999), ('head_sha', 'c'*40), ('head_branch', 'other'),
                               ('event', 'push'), ('run_attempt', 2), ('path', '.github/workflows/other.yml'),
                               ('run_started_at', '2026-12-01T14:18:00Z')]:
            with self.subTest(field=field):
                run = dict(self.run, **{field: invalid})
                with self.assertRaises(ValueError):
                    merge_status({}, run, self.env, self.now)
        self.env['GITHUB_REF'] = 'refs/pull/1/merge'
        with self.assertRaises(ValueError):
            self.merge()

    def test_success_requires_valid_digest_and_coverage(self):
        for updates in ({'PUBLISH_RECEIPT': ''}, {'PUBLISH_COVERAGE': ''}, {'PUBLISH_COVERAGE': '24/23'}, {'PUBLISH_COVERAGE': '0/0'}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                merge_status({}, self.run, dict(self.env, **updates), self.now)

    def test_original_attempt_receipt_is_immutable(self):
        original = self.merge()
        self.env.update(VERIFY_RESULT='failure', PUBLISH_RESULT='skipped')
        self.assertEqual(self.merge(original)['scheduled'], original['scheduled'])

    def test_orphan_status_branch_has_only_one_file_and_no_force_push(self):
        calls, content = [], {}
        def api(method, path, payload=None):
            calls.append((method, path, payload))
            if method == 'GET':
                raise ApiError(404)
            if path == '/git/trees':
                self.assertEqual([x['path'] for x in payload['tree']], ['public.json'])
                content.update(json.loads(payload['tree'][0]['content']))
            if path == '/git/commits':
                self.assertEqual(payload['parents'], [])
            return {'sha': 'c'*40}
        saved = publish(api, self.run, self.env, self.now)
        self.assertEqual(saved, content)
        self.assertEqual(calls[-1][2]['ref'], 'refs/heads/'+BRANCH)
        self.assertNotIn('force', calls[-1][2])

    def test_conflicting_update_rereads_and_preserves_concurrent_original_evidence(self):
        previous = json.loads(json.dumps(self.merge()))
        previous['scheduled']['2026-11-30']['outcome'] = 'failure'
        previous['scheduled']['2026-11-30']['coverage'] = None
        previous['scheduled']['2026-11-30']['receipt_sha256'] = None
        attempts, writes = 0, []
        def api(method, path, payload=None):
            nonlocal attempts
            if path.startswith('/git/ref/'):
                attempts += 1
                return {'object': {'sha': str(attempts)*40}}
            if path.startswith('/git/commits/'):
                return {'tree': {'sha': 'd'*40}}
            if path.startswith('/contents/'):
                value = {} if attempts == 1 else previous
                return {'encoding': 'base64', 'content': base64.b64encode(json.dumps(value).encode()).decode()}
            if path == '/git/trees':
                writes.append(json.loads(payload['tree'][0]['content']))
            if method == 'PATCH':
                self.assertFalse(payload['force'])
                if attempts == 1:
                    raise ApiError(409)
            return {'sha': 'c'*40}
        result = publish(api, self.run, self.env, self.now)
        self.assertEqual(attempts, 2)
        self.assertEqual(result['scheduled']['2026-11-30']['outcome'], 'failure')
        self.assertEqual(len(writes), 2)

    def test_workflow_keeps_schedule_and_write_scope_in_receipt_only(self):
        source = (Path(__file__).parents[1]/'.github/workflows/pages.yml').read_text()
        self.assertIn("cron: '30 07 * * *'", source)
        self.assertIn("cron: '5 09 * * *'", source)
        self.assertEqual(source.count("cron:"), 8)
        self.assertNotIn("timezone:", source)
        before, after = source.split('\n  receipt:', 1)
        discovery, publishing = before.split('\n  due:', 1)
        self.assertIn('contents: write', discovery)
        self.assertNotIn('contents: write', publishing)
        self.assertIn('needs: [due, verify, publish]', after)
        self.assertIn("always() && needs.due.outputs.refresh == 'true' && github.event_name != 'pull_request'", after)
        self.assertIn('contents: write', after)
        self.assertIn('persist-credentials: false', after)


if __name__ == '__main__':
    unittest.main()
