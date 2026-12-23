"""Synthetic release pairs only. No network or real records."""
from datetime import timedelta
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import catalog_recovery as recovery
import catalog_export
import cloud_discovery as cloud
import health_receipt
import refresh
from test_discovery import EVENT, NOW, VERIFIED, d, rows


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.before = refresh.build_catalog([d.SOURCE], lambda *_: rows(), [], NOW)
        self.later = NOW + timedelta(hours=1)
        self.report = {'checked_at': self.later.isoformat()}

    def scan(self, events=(), resolved=(), before=None):
        with patch.object(cloud, 'REPORT', self.report), patch.object(cloud, 'RESOLVED_URLS', set(resolved)):
            return refresh.build_catalog([d.SOURCE], lambda *_: list(events),
                                         [before or self.before], self.later)

    def snapshot(self):
        state = dict(EVENT, state='VA', city='Richmond', coords=[37.5,-77.4])
        catalog = refresh.build_catalog([d.SOURCE], lambda *_: rows([state]), [], NOW)
        env = dict(GITHUB_RUN_ID='1', GITHUB_RUN_ATTEMPT='1', GITHUB_EVENT_NAME='schedule', GITHUB_SHA='a'*40)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in health_receipt.FILES:
                (root / name).write_text('')
            (root / 'events.json').write_text(json.dumps(catalog))
            catalog_export.export(root)
            receipt = health_receipt.receipt(root, env)
            files = {name: (root / name).read_bytes() for name in receipt['files']}
            files['health.json'] = json.dumps(receipt).encode()
            return files, hashlib.sha256(files['health.json']).hexdigest()

    def test_state_only_announcement_survives_missing_lead_and_repeated_outage(self):
        files, digest = self.snapshot()
        self.assertFalse(json.loads(files['events.json'])['events'])
        prior = recovery.assemble(files.__getitem__, digest)
        refresh.validate_live_catalog(prior)
        kept = self.scan(before=prior)
        self.assertEqual(kept['sources'][0]['status'], 'partial')
        self.assertEqual(kept['events'][0]['checked'], VERIFIED)
        self.assertEqual(self.report['retained_after_outage'], 1)
        self.assertEqual(kept['events'][0]['url'], EVENT['url'])
        def outage(*args):
            raise TimeoutError()
        later = refresh.build_catalog([d.SOURCE], outage, [kept], self.later + timedelta(hours=1))
        self.assertEqual(kept['events'], later['events'])

    def test_cloud_tracks_empty_separately_from_blocked_and_missing(self):
        import discovery_state
        lead = dict(source_url=EVENT['source_url'], url=EVENT['evidence_url'])
        with patch.object(cloud, 'reviewed_identity', return_value={'id':'fixture'}):
            for body in ('', '<title>Access Denied</title>'):
                with self.assertRaises(OSError):
                    cloud.structured_candidates(lead, fetch=lambda _:body)
        with patch.object(cloud, 'reviewed_identity', return_value=True), \
             patch.object(cloud, 'native_intake', return_value=([(lead, self.later)], self.later, {})), \
             patch.object(discovery_state, 'load', return_value=[]), patch.object(discovery_state, 'save'), \
             patch.object(cloud, 'structured_candidates', side_effect=[TimeoutError(), []]), \
             patch.object(cloud, 'RESOLVED_URLS', set()), patch.object(cloud, 'UNAVAILABLE_URLS', set()), \
             patch.object(cloud, 'REPORT', {}):
            for expected in (1, 0):
                result = refresh.build_catalog([d.SOURCE], lambda _, now: cloud.load(now),
                                               [self.before], self.later)
                self.assertEqual(len(result['events']), expected)
                self.assertEqual(result['sources'][0]['status'], 'partial' if expected else 'ok')

    def test_revisit_leads_require_active_same_organizer_and_current_scan(self):
        row = self.before['events'][0]
        source, page = row['source_url'], row['evidence_url']
        observations = [({'source_url': source, 'url': source}, self.later)]
        def leads(rows):
            return list(cloud.missing_evidence_pages(self.later, observations, rows))
        with patch.object(cloud, 'SKIPPED_MOSQUE_SOURCES', set()), \
             patch.object(cloud, 'reviewed_identity', return_value={'id':'fixture'}) as identity:
            self.assertEqual(leads([row, row]), [({'source_url':source, 'url':page}, self.later)])
            export = source.rstrip('/') + '/calendar/?ical=1'
            same_export = d.canonical_url(export)
            self.assertEqual(leads([dict(row,evidence_url=url) for url in (export,same_export)]),
                             [({'source_url':source, 'url':export}, self.later)])
            for changes in [dict(source_id='direct'),dict(status='cancelled'), dict(expires_at=VERIFIED),
                            dict(evidence_url='https://unrelated.org/page'), dict(evidence_url=source),
                            dict(source_url='https://example.org/unobserved'),
                            dict(evidence_url=source+'?token=x')]:
                self.assertEqual(leads([dict(row, **changes)]), [])
            # A fifth prior URL must still be checked when the shared reserve is idle.
            busy = [dict(row, evidence_url=page+str(i)) for i in range(12)]
            self.assertEqual(len(leads(busy)), 8)
            peers = []
            for i in range(1,9):
                home = f'https://example{i}.org/'
                observations.append((dict(source_url=home,url=home),self.later))
                peers.extend(dict(row,source_url=home,evidence_url=home+str(k)) for k in range(4))
            picked = leads(busy + peers)
            self.assertEqual(len(picked),32)
            self.assertEqual(sum(i['source_url']==source for i,_ in picked),4)
            del observations[1:]
            with patch.object(cloud, 'FAILED_SCAN_KEYS', {hashlib.sha256(source.encode()).hexdigest()[:16]}):
                # Even a non-mosque gap can have a self-link placeholder.
                self.assertEqual(leads([row]), [])
            cloud.SKIPPED_MOSQUE_SOURCES.add(source)
            self.assertEqual(leads([row]), [])
            cloud.SKIPPED_MOSQUE_SOURCES.clear()
            identity.return_value = None
            self.assertEqual(leads([row]), [])

    def test_export_recheck_preserves_path_but_uses_canonical_verdict(self):
        import discovery_state as retry
        source = EVENT['source_url']
        seed = dict(source_url=source, url=source)
        export = source.rstrip('/') + '/calendar/?ical=1'
        alias = dict(source_url=source, url=export.replace('/?ical=1','?ical=1'))
        prior = refresh.build_catalog([d.SOURCE], lambda *_: rows([dict(EVENT,evidence_url=export)]), [], NOW)
        seen = []
        def pages(item, **kwargs):
            seen.append(item['url'])
            if item['url'] == export and blocked:
                raise TimeoutError()
            return []
        with patch.object(cloud, 'reviewed_identity', return_value={'id':'fixture'}), \
             patch.object(cloud, 'native_intake', side_effect=lambda *_: ([(seed,self.later)] + ([(alias,self.later)] if conflict else []),self.later,{})), \
             patch.object(cloud, 'newly_approved_observations', return_value=([],{})), \
             patch.object(cloud, 'structured_candidates', side_effect=pages), \
             patch.object(retry, 'load', return_value=[]), patch.object(retry, 'save'):
            for blocked, conflict in [(False, False), (True, False), (True, True)]:
                seen.clear()
                result = refresh.build_catalog([d.SOURCE],
                    lambda _,now: cloud.load(now, prior_events=prior['events']), [prior], self.later)
                if conflict:
                    self.assertIn(alias['url'],seen)
                    self.assertEqual(result['sources'][0]['status'],'partial')
                self.assertIn(export, seen)
                self.assertEqual(len(result['events']), int(blocked))
                if blocked:
                    self.assertEqual(result['events'][0]['verified_at'], VERIFIED)
                verdicts = cloud.UNAVAILABLE_URLS if blocked else cloud.RESOLVED_URLS
                self.assertIn(d.canonical_url(export),verdicts)

    def test_rotated_announcement_has_to_be_verified_again(self):
        import discovery_state as retry
        source = EVENT['source_url']
        seed = dict(source_url=source, url=source)
        def pages(item, **kwargs):
            if item['url'] == source:
                return []
            candidate = dict(EVENT, url=EVENT['evidence_url'])
            return [{k: candidate.get(k, 'quote') for k in retry.CANDIDATE_FIELDS}]
        with patch.object(cloud, 'reviewed_identity', return_value={'id':'fixture'}), \
             patch.object(cloud, 'native_intake', side_effect=lambda *_: ([(seed, self.later)],self.later,{})), \
             patch.object(cloud, 'newly_approved_observations', return_value=([],{})), \
             patch('mosque_affiliations.evidence', return_value=True), \
             patch.object(cloud, 'structured_candidates', side_effect=pages), \
             patch.object(retry, 'load', return_value=[]), patch.object(retry, 'save'), \
             patch.object(cloud, 'verify', side_effect=[TimeoutError(), rows([dict(EVENT, verified_at=self.later.isoformat())], self.later)]) as verify:
            def collect(_, now):
                return cloud.load(now, prior_events=self.before['events'])
            kept = refresh.build_catalog([d.SOURCE], collect, [self.before], self.later)
            self.assertEqual(kept['events'][0]['verified_at'], VERIFIED)
            self.assertEqual(kept['sources'][0]['status'], 'partial')
            current = refresh.build_catalog([d.SOURCE], collect, [self.before], self.later)
            self.assertEqual(current['events'][0]['verified_at'], self.later.isoformat())
            self.assertEqual(current['sources'][0]['status'], 'ok')
            self.assertEqual(verify.call_count, 2)

    def test_incomplete_or_mixed_release_cannot_be_baseline(self):
        files, digest = self.snapshot()
        for name in files:
            if name in {'health.json','catalog-index.json','events.json','catalog/us-VA.json'}:
                with self.subTest(name=name), self.assertRaises(ValueError):
                    recovery.assemble(dict(files, **{name: files[name]+b' '}).__getitem__, digest)
        del files['catalog/us-VA.json']
        with self.assertRaises(KeyError):
            recovery.assemble(files.__getitem__, digest)
        with self.assertRaises(ValueError):
            recovery.repair_rows(self.before, b'wrong archive')

    def test_shared_calendar_mixed_verdicts_do_not_withdraw_unrelated_dates(self):
        import discovery_state as retry
        first = dict(EVENT, url='https://example.org/detail/one')
        second = dict(EVENT, id='other', title='Other event', url='https://example.org/detail/two')
        missing = dict(EVENT, id='third', title='Third event', url='https://example.org/detail/three')
        prior = refresh.build_catalog([d.SOURCE], lambda *_: rows([first,second,missing]), [], NOW)
        page = dict(source_url=EVENT['source_url'], url=EVENT['evidence_url'])
        def candidate(event):
            return {k: event.get(k, 'quote') for k in retry.CANDIDATE_FIELDS}
        a, b = candidate(first), candidate(second)
        changed = dict(first, time='9:30 PM', verified_at=self.later.isoformat())
        def verify(item, now):
            if item['title'] == second['title']:
                raise TimeoutError()
            return rows([changed], now)
        def simulate(blocked, decision):
            cached = retry.merge([(a,NOW),(b,NOW)], [], NOW)
            with patch.object(cloud, 'native_intake', return_value=([(page,self.later)],self.later,{})), \
                 patch.object(cloud, 'newly_approved_observations', return_value=([],{})), \
                 patch.object(cloud, 'reviewed_identity', return_value={'id':'fixture'}), \
                 patch('mosque_affiliations.evidence', return_value=True), \
                 patch.object(cloud, 'structured_candidates', side_effect=TimeoutError() if blocked else [[a,b]]), \
                 patch.object(cloud, 'verify', side_effect=decision), \
                 patch.object(retry, 'load', return_value=cached), patch.object(retry, 'save'), \
                 patch.object(cloud, 'REPORT', {}), patch.object(cloud,'UNAVAILABLE_URLS',set()), \
                 patch.object(cloud, 'RESOLVED_URLS',set()), patch.object(cloud, 'PARTIAL_CALENDARS',{}), \
                 patch.object(cloud, 'CANCELLED_EVENTS',[]):
                return refresh.build_catalog([d.SOURCE],lambda _,t:cloud.load(t),[prior],self.later)
        result = simulate(True, verify)
        self.assertEqual(result['sources'][0]['status'],'partial')
        self.assertEqual({e['title']:e['checked'] for e in result['events']},
                         {first['title']:self.later.isoformat(),second['title']:VERIFIED,missing['title']:VERIFIED})
        self.assertEqual([e['time'] for e in result['events'] if e['title']==first['title']],['9:30 PM'])
        # A complete new index can withdraw the missing third item, even when
        # a different item on that index temporarily cannot be checked.
        result = simulate(False, verify)
        self.assertEqual({e['title'] for e in result['events']},{first['title'],second['title']})
        def cancelled(item, now):
            if item['title']==first['title']:
                raise cloud.VerifiedCancellation('cancelled')
            raise TimeoutError()
        self.assertEqual({e['title'] for e in simulate(True,cancelled)['events']},
                         {second['title'],missing['title']})
        def identity_lost(item, now):
            if item['title']==first['title']:
                raise ValueError('Organizer identity not found')
            raise TimeoutError()
        self.assertEqual(simulate(True,identity_lost)['events'],[])
        self.later += timedelta(days=8)
        self.assertEqual(simulate(True,cancelled)['events'],[])

    def test_mixed_calendar_does_not_restore_a_rescheduled_detail(self):
        prior = self.before['events'][0]
        url = prior['evidence_url']
        moved = dict(prior, start='2026-12-05', end='2026-12-05')
        with patch.object(cloud, 'RESOLVED_URLS',set()), patch.object(cloud, 'UNAVAILABLE_URLS',{url}), \
             patch.object(cloud, 'PARTIAL_CALENDARS',{url:(True,set(),cloud.calendar_keys(moved))}):
            self.assertTrue(cloud.calendar_resolved(url,prior,set()))

    def test_resolution_and_new_evidence_win_even_if_source_also_failed(self):
        with patch.object(cloud,'UNAVAILABLE_URLS',{EVENT['evidence_url']}):
            # Empty, withdrawn, or conflicting evidence is a decision.
            self.assertEqual(self.scan(resolved=[EVENT['evidence_url']])['events'], [])
            new = rows([dict(EVENT, verified_at=NOW.isoformat(), time='8:30 PM')])
            self.assertEqual([e['time'] for e in self.scan(new)['events']], ['8:30 PM'])
            self.assertEqual(self.scan(new)['events'][0]['checked'], NOW.isoformat())

    def test_retention_does_not_override_cancellation_or_expiry(self):
        with patch.object(cloud,'CANCELLED_EVENTS',[EVENT]), patch.object(cloud,'reviewed_identity',return_value=True):
            self.assertEqual(self.scan()['events'], [])
        self.later += timedelta(days=8)
        self.report['checked_at'] = self.later.isoformat()
        self.assertEqual(self.scan()['events'], [])

    def test_shared_link_for_multiple_dates_does_not_cancel_a_failed_occurrence(self):
        second = dict(EVENT, id='week-two', start='2026-12-05', end='2026-12-05')
        old = refresh.build_catalog([d.SOURCE],lambda *_:rows([EVENT,second]),[],NOW)
        url = EVENT['evidence_url']
        fresh = rows([dict(EVENT, verified_at=self.later.isoformat())], self.later)
        split = (False, cloud.calendar_keys(second), cloud.calendar_keys(EVENT))
        with patch.object(cloud,'UNAVAILABLE_URLS',{url}), patch.object(cloud,'PARTIAL_CALENDARS',{url:split}):
            retained=self.scan(fresh,before=old)
            self.assertEqual({e['start']:e['checked'] for e in retained['events']},
                             {'2026-12-04':self.later.isoformat(),'2026-12-05':VERIFIED})
            # A different date did not appear on the previous recurring list.
            # An ambiguous reschedule must still hold the previous copy.
            moved = dict(EVENT, start='2026-12-06',end='2026-12-06')
            split[2].update(cloud.calendar_keys(moved))
            self.assertEqual(len(self.scan(fresh,before=old)['events']),1)

    def test_morning_role_proof_must_describe_the_exact_deployment(self):
        files, digest = self.snapshot()
        receipt = json.loads(files['health.json'])
        original = {key: receipt[key] for key in ('commit','event','run_id','attempt','coverage')}
        for change in [dict(run_id='22'), dict(event='push'), dict(commit='f'*40), dict(coverage={})]:
            with self.assertRaisesRegex(ValueError, 'deployment identity'):
                recovery.assemble(files.__getitem__, digest, expected=dict(original, **change))
        self.assertEqual(recovery.assemble(files.__getitem__, digest, expected=original)['version'], 2)
