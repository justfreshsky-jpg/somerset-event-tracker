import socket
import ssl
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

import public_sources as sources
from source_policy import RejectRedirect

URL='https://mcmcnj.org/events-calendar/'

class SourceTransportRetryTests(unittest.TestCase):
    def response(self, body=b'public fixture'):
        response=MagicMock()
        response.__enter__.return_value=response
        response.geturl.return_value=URL
        response.read.return_value=body
        response.headers.get_content_charset.return_value='utf-8'
        return response

    def test_one_retry_recovers_only_typed_transient_transport_errors(self):
        for reason in (TimeoutError('fixture'),ConnectionResetError('fixture'),socket.gaierror(socket.EAI_AGAIN,'fixture')):
            with self.subTest(reason=type(reason).__name__),patch.object(sources,'build_opener') as builder,patch.object(sources.time,'sleep') as sleep:
                builder.return_value.open.side_effect=[URLError(reason),self.response()]
                self.assertEqual(sources._read(URL),'public fixture')
                self.assertEqual(builder.return_value.open.call_count,2)
                self.assertTrue(all(call.kwargs['timeout']==15 for call in builder.return_value.open.call_args_list))
                self.assertTrue(all(isinstance(call.args[0],RejectRedirect) for call in builder.call_args_list))
                sleep.assert_called_once_with(1)

    def test_persistent_failure_stops_after_second_attempt(self):
        error=URLError(TimeoutError('fixture'))
        with patch.object(sources,'build_opener') as builder,patch.object(sources.time,'sleep') as sleep:
            builder.return_value.open.side_effect=error
            with self.assertRaises(URLError) as raised:sources._read(URL)
            self.assertIs(raised.exception,error)
            self.assertEqual(builder.return_value.open.call_count,2)
            sleep.assert_called_once_with(1)

    def test_read_timeout_closes_response_before_retry(self):
        first=self.response();first.read.side_effect=TimeoutError('fixture')
        with patch.object(sources,'build_opener') as builder,patch.object(sources.time,'sleep'):
            builder.return_value.open.side_effect=[first,self.response(b'complete')]
            self.assertEqual(sources._read(URL,binary=True),b'complete')
            first.__exit__.assert_called_once()
            self.assertEqual(builder.return_value.open.call_count,2)

    def test_access_identity_permanent_dns_and_unknown_errors_are_never_retried(self):
        errors=[HTTPError(URL,code,'fixture',{},None) for code in (401,403,404,429,500,503)]
        errors += [URLError(ssl.SSLCertVerificationError(1,'fixture')),
                   URLError(ssl.SSLError(1,'fixture')),
                   URLError(socket.gaierror(socket.EAI_NONAME,'fixture')),
                   URLError('timed out'),
                   ValueError('Organizer redirect requires renewed access review'),
                   ValueError('Organizer disallows automated access')]
        for error in errors:
            with self.subTest(error=type(error).__name__),patch.object(sources,'build_opener') as builder,patch.object(sources.time,'sleep') as sleep:
                builder.return_value.open.side_effect=error
                with self.assertRaises(type(error)):sources._read(URL)
                self.assertEqual(builder.return_value.open.call_count,1)
                sleep.assert_not_called()

    def test_response_size_and_destination_guards_are_not_retried(self):
        for response in (self.response(b'x'*(sources.LIMIT+1)),self.response()):
            if len(response.read.return_value)<=sources.LIMIT:response.geturl.return_value='https://other.example/'
            with patch.object(sources,'build_opener') as builder,patch.object(sources.time,'sleep') as sleep:
                builder.return_value.open.return_value=response
                with self.assertRaises(ValueError):sources._read(URL)
                self.assertEqual(builder.return_value.open.call_count,1)
                sleep.assert_not_called()

class ReadIntegrityTests(unittest.TestCase):
    def test_calendar_tail_can_recover_once_before_any_body_is_cached(self):
        import cloud_discovery as cloud
        url = URL + '?ical=1'
        start = b'BEGIN:VCALENDAR\r\nVERSION:2.0\r\n'
        good = start + b'END:VCALENDAR'
        self.addCleanup(cloud.read.cache_clear)
        for first, second, count in [(start, good, 2), (start, start, 2), (good, None, 1),
                                    (b'<html>Access denied</html>', None, 1),
                                    (start + b'<html>Access denied</html>', None, 1),
                                    (start + b'BEGIN:VEVENT\nEND:VCALENDAR', None, 1)]:
            cloud.read.cache_clear()
            with self.subTest(body=first), patch.object(cloud,'public_host'), patch.object(cloud,'build_opener') as net, \
                    patch.object(cloud.time,'sleep'):
                response = SourceTransportRetryTests().response
                net.return_value.open.side_effect = [response(first), response(second)]
                body = cloud.read(url)
                self.assertEqual(net.return_value.open.call_count, count)
                if good in (first,second):
                    self.assertEqual(cloud.readable_document(body,url),good.decode())
                else:
                    with self.assertRaises((OSError,ValueError)):
                        cloud.readable_document(body,url)

    def test_cutoff_description_is_not_an_access_challenge(self):
        import cloud_discovery as cloud
        start = b'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n'
        partial = start + b'DESCRIPTION:Designed to challenge and develop skills\r\nEND:VEVENT\r\n'
        good = b'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR'
        self.addCleanup(cloud.read.cache_clear)
        for suffix in ('?ical=1', 'export', 'ical/', 'feed.ics'):
            url = URL + suffix
            with self.subTest(suffix=suffix), patch.object(cloud,'public_host'), patch.object(cloud,'build_opener') as net, patch.object(cloud.time,'sleep'):
                response = SourceTransportRetryTests().response
                net.return_value.open.side_effect = [response(partial), response(good)]
                self.assertEqual(cloud.read(url), good.decode())
                self.assertEqual(cloud.read(url), good.decode())
                self.assertEqual(net.return_value.open.call_count, 2)
        for extra in (b'challenge', b'Access denied', b'CAPTCHA', b'429', b'<html>', b'Verify you are human'):
            self.assertFalse(cloud.interrupted_calendar(URL+'?ical=1', (partial+extra).decode()))

    def test_calendar_failure_reports_shape_without_text(self):
        import cloud_discovery as cloud
        for body, code in [('<html>fixture-secret</html>', 'calendar_non_ical'),
                           ('BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:fixture-secret', 'calendar_cutoff'),
                           ('BEGIN:VCALENDAR\nBEGIN:VEVENT\nEND:VCALENDAR', 'calendar_malformed'),
                           ('BEGIN:VCALENDAR\nBEGIN:VEVENT\nEND:VEVENT\nEND:VCALENDAR', 'calendar_unsupported')]:
            with self.subTest(code=code), self.assertRaises(ValueError) as ctx:
                cloud.readable_document(body, URL+'?ical=1')
            self.assertEqual(str(ctx.exception), 'Incomplete calendar export')
            self.assertEqual(ctx.exception.reason, code)
            self.assertFalse(cloud.website_outage(ctx.exception))

    def test_short_http_body_cannot_clear_a_calendar_or_grant_access(self):
        from http.client import IncompleteRead
        import cloud_discovery as cloud
        for read in (sources._read, cloud.read):
            cloud.read.cache_clear()
            response=SourceTransportRetryTests().response(b'<p>No events</p>')
            response.length=100
            with patch.object(cloud,'public_host'),patch.object(cloud,'build_opener') as network, \
                 patch.object(sources,'build_opener',network),patch.object(sources.time,'sleep'):
                network.return_value.open.return_value=response
                with self.assertRaises(IncompleteRead):
                    read(URL)
            cloud.read.cache_clear()

    def test_short_body_can_recover_once_without_revisiting_denials(self):
        from http.client import IncompleteRead
        from time import monotonic
        from datetime import datetime, timezone
        now=datetime(2026,12,21,8,30,tzinfo=timezone.utc)
        source=next(s for s in sources.SOURCES if s['id']=='mcmc')
        calls=[]
        def fetch(key,stamp):
            calls.append(key)
            if len(calls)==1:
                raise IncompleteRead(b'',64)
            return []
        with patch.object(sources.time,'sleep'):
            reader=sources.collect_direct([source],now,fetch,monotonic()+90)
            self.assertEqual(reader('mcmc',now),[])
        self.assertEqual(calls,['mcmc','mcmc'])
