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
        self.assertEqual(calls, [(3, 6), (3, 8)])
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

    def test_successful_get_intervals_proves_active_context_and_force_reactivates(self):
        self.api._warmed_stadium = None
        self.api._interval_confirmed = None
        self.api.get_intervals(14, 13)
        self.assertTrue(self.api.has_active_context(13))
        self.calls.clear()
        check = Mock()
        self.api.prepare_candidate_context(13, check)
        self.assertEqual(self.calls, [])
        check.assert_called_once()
        # Forced recovery clears interval confirmation and re-runs getStadiumDetails.
        self.api.prepare_candidate_context(13, check, force=True)
        self.assertEqual(self.calls, ['getStadiumDetails'])

    def test_booking_prepare_skips_redundant_activation_and_recovers_on_choose_verify_param_error(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from booking import Booking, DEFAULT_COURT
        with TemporaryDirectory() as tmp:
            booking = Booking('fixture-sid', 'fixture-uid', state_path=Path(tmp) / 'orders.db', multi=True)
            booking.use_court(DEFAULT_COURT)
            calls = []
            choose_calls = 0

            def post(path, **kwargs):
                nonlocal choose_calls
                name = path.rsplit('/', 1)[-1]
                calls.append((name, kwargs.get('timeout')))
                resp = Mock(status_code=200)
                if name == 'getInterval':
                    resp.json.return_value = dict(status=1, info='查询成功', data=dict(
                        venue_id='14', date_list=[], time_slot_list=[dict(
                            date='2099-01-01', time_range='19:30-21:00', start_time='19:30', end_time='21:00',
                            week='4', week_name='周四', slots=[dict(
                                column_id='67', date='2099-01-01', area_name='爱秋体育馆健身房',
                                interval_id='101', price='0', selected=0, max_count=30, status='available'
                            )]
                        )]
                    ))
                elif name == 'chooseVerify':
                    choose_calls += 1
                    resp.json.return_value = (dict(status=0, info='参数错误')
                                              if choose_calls == 1 else dict(status=1, info=''))
                elif name == 'getStadiumDetails':
                    resp.json.return_value = dict(status=1, data={})
                return resp

            def get(path, **kwargs):
                calls.append((path.rsplit('/', 1)[-1], kwargs.get('timeout')))
                resp = Mock(status_code=200, headers={'content-type': 'image/png'}, content=b'\x89PNG\r\n\x1a\nfake')
                return resp

            booking.client.post = Mock(side_effect=post)
            booking.client.get = Mock(side_effect=get)
            slots = booking.query()
            self.assertEqual(calls, [('getInterval', (3, 8))])
            calls.clear()
            with booking.fast_path():
                image = booking.prepare(slots[0])
            self.assertTrue(image.startswith(b'\x89PNG'))
            # Skipped redundant getStadiumDetails first; recovered once chooseVerify returned 参数错误.
            self.assertEqual([name for name, _ in calls], ['chooseVerify', 'getStadiumDetails', 'chooseVerify', 'captcha'])
            self.assertEqual(calls[0][1], (3, 15))
            self.assertEqual(calls[1][1], (3, 6))
            self.assertEqual(calls[3][1], (3, 8))

    def test_duplicate_phpsessid_cookies_do_not_crash_check_login_or_add_order(self):
        from xdty_booking.api.client import ApiClient
        client = ApiClient()
        jar = client.session.cookies
        jar.set('PHPSESSID', 'old-root', domain='', path='/')
        jar.set('PHPSESSID', 'old-domain', domain='xdty.xmu.edu.cn', path='/')
        api = XdtyApi(client)
        resp = Mock(status_code=200, cookies={}, headers={'Set-Cookie': 'PHPSESSID=new-sid; Path=/'})
        resp.json.return_value = {'status': 1, 'data': {'order_id': '999'}}
        client.post = Mock(return_value=resp)
        result = api.add_order(
            13, 14, '爱秋', '健身', '健身房', '2099-01-01', '4', '周四',
            '19:30-21:00', 'dup-cookie-101', '67', 'ABCD',
        )
        self.assertEqual(result['status'], 1)
        ok, sid, _ = api.check_login({'token': 'tok'})
        self.assertTrue(ok)
        self.assertEqual(sid, 'new-sid')
