import errno
import hashlib
import json
import ssl
import unittest
from email.message import Message
from unittest.mock import patch
from urllib.error import URLError
import cloud_collect as c
import cloud_discovery as d
from public_sources import _temporary_transport
from source_policy import decode_public


class RecoveryTests(unittest.TestCase):
    def test_declared_and_legacy_html_encodings_without_replacing_invalid_bytes(self):
        headers = Message()
        for raw in [b'<html><meta charset="windows-1252"><body>\x93Events\x94</body></html>',
                    b'<html><body>\x93Events\x94</body></html>']:
            self.assertIn('“Events”', decode_public(raw, headers))
        headers['Content-Type'] = 'text/html; charset=utf-8'
        with self.assertRaises(UnicodeDecodeError):
            decode_public(b'<html>\x93Events\x94</html>', headers)
        with self.assertRaises(UnicodeDecodeError):
            decode_public(b'\xbb\xff\x00', Message())
        self.assertEqual(decode_public('مرحبا'.encode(), Message()), 'مرحبا')

    def test_temporary_socket_errors_do_not_admit_certificate_or_http_failures(self):
        self.assertTrue(_temporary_transport(URLError(OSError(errno.ETIMEDOUT, 'fixture'))))
        self.assertFalse(_temporary_transport(URLError(ssl.SSLError('fixture'))))

    def test_recovery_retains_successes_and_retries_only_failed_current_sources(self):
        urls = ['https://healthy.example/', 'https://retry.example/', 'https://held.example/']
        gap = lambda u: 'timeout:' + hashlib.sha256(u.encode()).hexdigest()[:16]
        previous = {'batch': {'version': 2, 'events': [],
                    'candidates': [{'source_url': u, 'url': u} for u in urls],
                    'gaps': [gap(urls[1]), gap(urls[2])]},
                    'coverage': {'required': 6, 'successful': 4}}
        calls = []
        def scan(url, deadline):
            calls.append(url)
            return [{'source_url': url, 'url': url + 'events'}]
        recovered = c.recover_collection(previous, urls[:2], scan)
        self.assertEqual(calls, [urls[1]])
        self.assertEqual(recovered['coverage'], {'required': 6, 'successful': 5})
        self.assertEqual(recovered['batch']['gaps'], [gap(urls[2])])
        self.assertIn(previous['batch']['candidates'][0], recovered['batch']['candidates'])
        self.assertIn(previous['batch']['candidates'][2], recovered['batch']['candidates'])
        self.assertEqual(previous['coverage']['successful'], 4)
        def fails(*args): raise TimeoutError()
        failed = c.recover_collection(previous, urls[:2], fails)
        self.assertEqual(failed['coverage'], previous['coverage'])
        self.assertEqual(len(failed['batch']['gaps']), 2)
        wrong = json.loads(json.dumps(previous))
        wrong['batch']['gaps'].append(wrong['batch']['gaps'][0])
        with self.assertRaises(ValueError): c.recover_collection(wrong, urls, scan)

    def test_event_verifier_retries_only_temporary_read_once(self):
        class Response:
            headers = Message()
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, limit): return b'official data'
        for error, succeeds in [(URLError(TimeoutError()), True), (URLError(ssl.SSLError()), False)]:
            d.read.cache_clear()
            with patch.object(d, 'public_host'), patch.object(d, 'build_opener') as opener, patch.object(d.time, 'sleep') as sleep:
                opener.return_value.open.side_effect = [error, Response()]
                if succeeds:
                    self.assertEqual(d.read('https://fixture.example/'), 'official data')
                    sleep.assert_called_once_with(1)
                else:
                    with self.assertRaises(URLError): d.read('https://fixture.example/')
                    sleep.assert_not_called()
                self.assertEqual(opener.return_value.open.call_count, 2 if succeeds else 1)
        d.read.cache_clear()

    def test_native_receipt_and_batch_use_one_immutable_revision(self):
        import base64
        from datetime import datetime, timezone
        import health_status
        now = datetime(2026, 12, 6, 9, 10, tzinfo=timezone.utc)
        batch = json.dumps({'version': 2, 'events': [], 'candidates': [], 'gaps': []})
        record = {'run_id': '123', 'attempt': '1', 'event': 'schedule', 'commit': 'a'*40,
                  'started_at': '2026-12-06T05:00:00Z', 'completed_at': '2026-12-06T05:10:00Z',
                  'outcome': 'success', 'coverage': {'required': 1, 'successful': 1},
                  'receipt_sha256': hashlib.sha256(batch.encode()).hexdigest()}
        files = {'discovery.json': json.dumps({'schema': 1, 'stage': 'discovery',
                    'scheduled': {'2026-12-06': record}}), 'discovery-batch.json': batch}
        calls = []
        def api(method, path):
            calls.append(path)
            if path == '/git/ref/heads/health-status': return {'object': {'sha': 'b'*40}}
            self.assertTrue(path.endswith('?ref=' + 'b'*40))
            name = path.split('/contents/')[1].split('?')[0]
            return {'encoding': 'base64', 'content': base64.b64encode(files[name].encode()).decode()}
        with patch.object(health_status, 'api_client', return_value=api):
            self.assertEqual(d.native_intake(now, env={'GITHUB_TOKEN': 'fixture'})[0], [])
            files['discovery-batch.json'] += ' '
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                d.native_intake(now, env={'GITHUB_TOKEN': 'fixture'})
        self.assertEqual(len(calls), 6)

class SharedCalendarReads(unittest.TestCase):
    def test_simultaneous_dates_share_one_policy_and_one_calendar_read(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from time import sleep
        dates=Barrier(6)
        page='https://fixture.example/events'
        calls=[]
        def read(url):
            calls.append(url)
            sleep(.03)
            return 'User-agent: *\nAllow: /' if url.endswith('robots.txt') else 'Calendar'
        def get(_):
            dates.wait(timeout=5)
            return d.read_page(page)
        d.read_page.cache_clear()
        self.addCleanup(d.read_page.cache_clear)
        with patch.object(d,'read',side_effect=read), ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(get,range(6))),['Calendar']*6)
        self.assertEqual(calls,['https://fixture.example/robots.txt',page])

    def test_timeout_fans_out_without_six_serial_attempts(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from time import sleep
        barrier=Barrier(6)
        page='https://fixture.example/calendar'
        def read(url):
            sleep(.06)
            raise TimeoutError()
        def get(_):
            barrier.wait(timeout=5)
            with self.assertRaises(TimeoutError):
                d.read_page(page)
        d.read_page.cache_clear()
        self.addCleanup(d.read_page.cache_clear)
        with patch.object(d,'read',side_effect=read) as transport, ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(get,range(6)))
            self.assertEqual(transport.call_count,1)
