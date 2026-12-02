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
