"""HTTP diagnostics preserve request semantics and reveal where time is spent."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import unittest
from unittest.mock import Mock, patch

import requests
from xdty_booking.api.client import ApiClient, ServerBackoff, _retry_after_seconds


class HttpTimingTests(unittest.TestCase):
    def test_backoff_blocks_all_routes_without_sending_and_expires(self):
        self.client.session.get = Mock(return_value=self.response(429, {'Retry-After': '12'}))
        self.client.session.post = Mock(return_value=self.response())
        with patch('xdty_booking.api.client.time.monotonic', return_value=100):
            self.client.get('read')
            with self.assertRaises(ServerBackoff):
                self.client.post('other')
        self.client.session.post.assert_not_called()
        with patch('xdty_booking.api.client.time.monotonic', return_value=113):
            self.client.post('other')
        self.client.session.post.assert_called_once()

    def test_generation_changes_only_with_session_and_clock_expires(self):
        self.client.set_session_token('fixture-one')
        self.client.set_session_token('fixture-one')
        self.assertEqual(self.client.session_generation, 1)
        self.client.set_session_token('fixture-two')
        self.assertEqual(self.client.session_generation, 2)
        self.client.server_offset_seconds = 1.5
        self.client._offset_at = 100
        with patch('xdty_booking.api.client.time.monotonic', return_value=110):
            self.assertEqual(self.client.booking_offset(), 1.5)
        with patch('xdty_booking.api.client.time.monotonic', return_value=221):
            self.assertEqual(self.client.booking_offset(), 0)
    def setUp(self):
        self.client = ApiClient()
        self.addCleanup(self.client.session.close)

    def response(self, status=200, headers=None):
        response = requests.Response()
        response.status_code = status
        response.elapsed = timedelta(seconds=2.5)
        response.headers.update(headers or {})
        response._content = b'{}'
        return response

    def test_headers_and_remaining_time_are_logged_without_request_data(self):
        response = self.response()
        self.client.session.post = Mock(return_value=response)
        with patch('xdty_booking.api.client.time.perf_counter', side_effect=[100, 102.53]), self.assertLogs('fitness', level='INFO') as logs:
            self.assertIs(self.client.post('orderDetails?sid=hidden', {'order_id': 'private'}), response)
        text = '\n'.join(logs.output)
        self.assertIn('elapsed_ms=2530.0 headers_ms=2500.0 after_headers_ms=30.0', text)
        self.assertNotIn('private', text)
        self.assertNotIn('hidden', text)
        self.assertEqual(self.client.session.post.call_count, 1)
        self.assertEqual(self.client.session.post.call_args.kwargs['timeout'], 10)

    def test_429_keeps_response_and_only_logs_safe_numeric_retry_after(self):
        for header, expected in [('12', '12'), ('private-token\nsecret=abc', 'unknown')]:
            self.client.retry_not_before = 0
            response = self.response(429, {'Retry-After': header})
            self.client.session.get = Mock(return_value=response)
            with self.assertLogs('fitness', level='INFO') as logs:
                self.assertIs(self.client.get('read'), response)
            text = '\n'.join(logs.output)
            self.assertIn('rate_limited=True retry_after_seconds=' + expected, text)
            self.assertNotIn('private-token', text)
            self.assertNotIn('secret=abc', text)
            self.client.session.get.assert_called_once()

    def test_redirect_header_time_is_included(self):
        response = self.response()
        redirect = self.response(302)
        redirect.elapsed = timedelta(seconds=.2)
        response.history = [redirect]
        self.client.session.get = Mock(return_value=response)
        with patch('xdty_booking.api.client.time.perf_counter', side_effect=[100, 102.8]), self.assertLogs('fitness', level='INFO') as logs:
            self.client.get('read')
        self.assertIn('headers_ms=2700.0 after_headers_ms=100.0', '\n'.join(logs.output))

    def test_service_unavailable_retry_hint_is_not_reported_as_proven_rate_limit(self):
        response = self.response(503, {'Retry-After': '30'})
        self.client.session.get = Mock(return_value=response)
        with self.assertLogs('fitness', level='INFO') as logs:
            self.assertIs(self.client.get('read'), response)
        self.assertIn('status=503 rate_limited=False retry_after_seconds=30', '\n'.join(logs.output))
        self.client.session.get.assert_called_once()

    def test_retry_after_date_is_numeric_and_invalid_values_are_omitted(self):
        future = datetime.now(timezone.utc) + timedelta(seconds=60)
        self.assertIn(_retry_after_seconds(format_datetime(future)), range(58, 61))
        for value in [None, 'token', '-3', '1.5', '9' * 100]:
            self.assertIsNone(_retry_after_seconds(value))

    def test_transport_failure_is_raised_once(self):
        self.client.session.post = Mock(side_effect=requests.ReadTimeout('timeout'))
        with self.assertLogs('fitness', level='ERROR') as logs, self.assertRaises(requests.ReadTimeout):
            self.client.post('read')
        self.assertIn('error_kind=read_timeout', logs.output[0])
        self.client.session.post.assert_called_once()

    def test_server_date_header_updates_clock_offset_safely(self):
        server_dt = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=3)
        response = self.response(200, {'Date': format_datetime(server_dt)})
        self.client.session.get = Mock(return_value=response)
        with patch('xdty_booking.api.client.time.perf_counter', side_effect=[10.0, 10.1]), \
                patch('xdty_booking.api.client.time.time', side_effect=[server_dt.timestamp() - 3.05, server_dt.timestamp() - 2.95]):
            self.client.get('read')
        self.assertIsNotNone(self.client.server_offset_seconds)
        self.assertAlmostEqual(self.client.server_offset_seconds, 3.0, delta=0.1)
        # Slow response (> 2s) must not overwrite an existing offset.
        self.client.session.get = Mock(return_value=self.response(200, {'Date': format_datetime(server_dt + timedelta(seconds=20))}))
        with patch('xdty_booking.api.client.time.perf_counter', side_effect=[20.0, 22.5]):
            self.client.get('read')
        self.assertAlmostEqual(self.client.server_offset_seconds, 3.0, delta=0.1)
        # Extreme outlier (> 300s) is ignored.
        self.client.session.get = Mock(return_value=self.response(200, {'Date': format_datetime(server_dt + timedelta(seconds=600))}))
        with patch('xdty_booking.api.client.time.perf_counter', side_effect=[30.0, 30.05]):
            self.client.get('read')
        self.assertAlmostEqual(self.client.server_offset_seconds, 3.0, delta=0.1)


if __name__ == '__main__':
    unittest.main()
