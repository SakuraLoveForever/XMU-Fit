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

    def test_strict_alternating_context_failure_sends_one_activation_per_round(self):
        from booking import Booking, RetryLater
        booking = Booking.__new__(Booking)
        booking.api, booking.client = self.api, self.client
        self.api._warmed_stadium = None
        self.fail_details = True
        self.parameter_error = True
        for stadium in (13, 16):
            with self.assertRaises(ReadTimeout):
                self.poll(stadium)
        self.calls.clear()
        for stadium in (13, 16) * 5:
            booking.STADIUM = stadium
            with self.assertRaises(RetryLater):
                booking.warm_hot_path(query_only=True)
            self.assertFalse(self.api.can_query_without_warm(stadium))
        self.assertEqual(self.calls, ['getStadiumDetails'] * 10)
        # A successful exact activation immediately restores normal query flow.
        self.fail_details = self.parameter_error = False
        booking.warm_hot_path(query_only=True)
        self.assertEqual(self.api.get_intervals(14, 16).status, 1)
        self.assertEqual(self.calls[-2:], ['getStadiumDetails', 'getInterval'])
        self.assertFalse(self.api.context_probe_rejected(16))

    def test_selected_context_gets_one_longer_read_retry_before_yielding(self):
        self.api._warmed_stadium = None
        original = self.client.post.side_effect
        calls = []
        def post(path, **kwargs):
            calls.append(kwargs['timeout'])
            if len(calls) == 1:
                raise ReadTimeout('fixture')
            return original(path, **kwargs)
        self.client.post.side_effect = post
        check = Mock()
        self.api.prepare_candidate_context(13, check)
        self.assertEqual(calls, [(2, 3), (2, 5)])
        self.assertEqual(self.api._warmed_stadium, 13)
        self.assertEqual(check.call_count, 3)
        # Reusing the same active scope does not send another activation.
        self.api.prepare_candidate_context(13, check)
        self.assertEqual(len(calls), 2)

    def test_selected_context_timeout_is_bounded_and_checks_stop_before_retry(self):
        from booking import Cancelled
        self.api._warmed_stadium = None
        self.fail_details = True
        with self.assertRaises(ReadTimeout):
            self.api.prepare_candidate_context(13, Mock())
        self.assertEqual(self.calls, ['getStadiumDetails'] * 2)
        self.calls.clear()
        with self.assertRaises(Cancelled):
            self.api.prepare_candidate_context(13, Mock(side_effect=[None, Cancelled('到期')]))
        self.assertEqual(self.calls, ['getStadiumDetails'])

    def test_old_generation_response_never_confirms_new_session(self):
        original = self.client.post.side_effect
        def post(path, **kwargs):
            result = original(path, **kwargs)
            self.client.session_generation = 2
            return result
        self.client.post.side_effect = post
        from requests import HTTPError
        with self.assertRaises(HTTPError):
            self.api.get_stadium_details(13)
        self.assertIsNone(self.api._warmed_stadium)
        self.assertFalse(self.api.can_query_without_warm(13))

    def test_selected_retry_never_activates_a_changed_session(self):
        from requests import HTTPError
        self.api._warmed_stadium = None
        def post(path, **kwargs):
            self.client.session_generation = 2
            raise ReadTimeout('fixture')
        self.client.post.side_effect = post
        with self.assertRaises(HTTPError):
            self.api.prepare_candidate_context(13, Mock())
        self.assertEqual(self.client.post.call_count, 3)  # Two fixture warmups, one failed read.
        self.assertIsNone(self.api._warmed_stadium)

    def test_rejected_scope_does_not_disable_other_scope_query_cooldown(self):
        self.fail_details = True
        self.poll(13)
        self.poll(16)
        self.api._rejected_contexts = {(13, 1): 130}
        self.assertFalse(self.api.can_query_without_warm(13))
        self.assertTrue(self.api.can_query_without_warm(16))
        self.clock.return_value = 130
        self.poll(13)
        self.assertTrue(self.api.can_query_without_warm(13))
