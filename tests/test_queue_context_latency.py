"""Offline request-count checks for context timeouts during alternating queries."""
import unittest
from unittest.mock import Mock, patch

from requests import ReadTimeout, ConnectionError
from xdty_booking.api.endpoints import XdtyApi


class ContextLatencyTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock(session_generation=1)
        self.api = XdtyApi(self.client, uid='fixture')
        self.clock = self.enterContext(patch('xdty_booking.api.endpoints.time.monotonic', return_value=100))
        self.fail_details = False
        self.parameter_error = False
        self.calls = []

        def post(path, **kwargs):
            self.calls.append(path.rsplit('/', 1)[-1])
            if path.endswith('getStadiumDetails'):
                if self.fail_details:
                    raise ReadTimeout('fixture')
                payload = dict(status=1, data={})
            elif self.parameter_error:
                payload = dict(status=0, info='参数错误')
            else:
                payload = dict(status=1, data=dict(venue_id='14', time_slot_list=[]))
            response = Mock(status_code=200)
            response.json.return_value = payload
            return response
        self.client.post.side_effect = post
        self.api.warm_context(13)
        self.api.warm_context(16)
        self.api._requires_context_generation = 1
        self.calls.clear()

    def poll(self, stadium):
        if not self.api.can_query_without_warm(stadium):
            try:
                self.api.warm_context(stadium)
            except ReadTimeout:
                pass  # Booking.warm_hot_path tolerates failed query-only warming.
        return self.api.get_intervals(14, stadium)

    def test_alternating_timeout_skips_repeated_query_only_warming(self):
        self.fail_details = True
        self.api._warmed_stadium = None
        for stadium in (13, 16) * 5:
            self.assertEqual(self.poll(stadium).status, 1)
        self.assertEqual(self.calls.count('getStadiumDetails'), 2)
        self.assertEqual(self.calls.count('getInterval'), 10)
        self.assertIsNone(self.api._warmed_stadium)
        # Submission activation ignores the read-only cooldown.
        with self.assertRaises(ReadTimeout):
            self.api.warm_context(13)
        self.assertEqual(self.calls.count('getStadiumDetails'), 3)
        self.calls.clear()
        with patch.object(self.api, 'can_query_without_warm', return_value=False):
            for stadium in (13, 16) * 5:
                self.poll(stadium)
        self.assertEqual(self.calls.count('getStadiumDetails'), 10)
        self.assertEqual(self.calls.count('getInterval'), 10)

    def test_cooldown_expires_and_session_change_invalidates_it(self):
        self.fail_details = True
        self.poll(13)
        self.assertTrue(self.api.can_query_without_warm(13))
        self.clock.return_value = 130
        self.assertFalse(self.api.can_query_without_warm(13))
        self.poll(13)
        self.client.session_generation = 2
        self.assertFalse(self.api.can_query_without_warm(13))
        self.poll(13)
        self.assertFalse(self.api.can_query_without_warm(13))
        self.assertEqual(self.calls.count('getStadiumDetails'), 3)

    def test_parameter_rejection_repairs_immediately_and_stops_probing_on_timeout(self):
        self.fail_details = True
        self.poll(13)
        self.parameter_error = True
        self.calls.clear()
        with self.assertRaises(ReadTimeout):
            self.poll(13)
        self.assertEqual(self.calls, ['getInterval', 'getStadiumDetails'])
        self.assertFalse(self.api.can_query_without_warm(13))

    def test_successful_repair_returns_to_normal_strict_context(self):
        self.fail_details = True
        self.poll(13)
        self.fail_details = False
        self.parameter_error = True
        original = self.client.post.side_effect
        def response(path, **kwargs):
            result = original(path, **kwargs)
            if path.endswith('getStadiumDetails'):
                self.parameter_error = False
            return result
        self.client.post.side_effect = response
        self.calls.clear()
        self.assertEqual(self.poll(13).status, 1)
        self.assertEqual(self.calls, ['getInterval', 'getStadiumDetails', 'getInterval'])
        self.assertTrue(self.api.can_query_without_warm(13))
        self.api.warm_context(16)
        self.assertFalse(self.api.can_query_without_warm(13))

    def test_uninitialized_venue_and_connection_errors_do_not_enable_cooldown(self):
        self.fail_details = True
        with self.assertRaises(ReadTimeout):
            self.api.warm_context(99)
        self.assertFalse(self.api.can_query_without_warm(99))
        self.client.post.side_effect = ConnectionError('fixture')
        with self.assertRaises(ConnectionError):
            self.api.warm_context(13)
        self.assertFalse(self.api.can_query_without_warm(13))
