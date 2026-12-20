"""Transient reads retain preflight, while authentication and resume revalidate."""
from datetime import datetime, timedelta
from unittest.mock import Mock, patch
import unittest
import time
import test_gui as fixture
import test_opening_preflight as opening
import test_captcha_guard_integration as captcha
from booking import RetryLater, AuthenticationExpired


class MonitorRecoveryTests(unittest.TestCase):
    setUp = opening.OpeningPreflightTests.setUp
    tearDown = opening.OpeningPreflightTests.tearDown

    def ready(self):
        self.now.return_value = datetime.fromisoformat('2026-12-18T12:00:00+08:00')
        self.app.monitoring = True
        self.app.last_poll_clock = (time.time(),time.monotonic())
        self.app.last_validation_clock = self.app.last_poll_clock

    def test_transient_query_failures_do_not_repeat_order_scan(self):
        self.ready()
        self.app.client.query.side_effect = [RetryLater('查询网络异常'),RetryLater('查询网络异常'),[]]
        self.app.last_poll_clock = self.app.last_validation_clock = (995.,995.)
        with patch.object(fixture.gui.time,'time',return_value=1000.), patch.object(fixture.gui.time,'monotonic',return_value=1000.):
            self.app.poll()
            self.app.poll()
            self.app.poll()
        self.assertEqual(self.app.client.query.call_count,3)
        self.app.features.validate_client.assert_not_called()

    def test_expired_query_renews_once_then_checks_locks(self):
        self.ready()
        self.app.client.query.side_effect = [AuthenticationExpired('登录失效'),[]]
        self.app.poll()
        self.app.features.validate_client.assert_called_once()
        self.assertTrue(self.app.features.validate_client.call_args.kwargs['renew_expired'])
        self.assertEqual(self.app.client.query.call_count,2)

    def test_repeated_expiry_does_not_renew_twice(self):
        self.ready()
        self.app.client.query.side_effect = AuthenticationExpired('登录失效')
        self.app.poll()
        self.app.features.validate_client.assert_called_once()
        self.assertEqual(self.app.client.query.call_count,2)

    def test_server_backoff_schedules_without_query(self):
        self.ready()
        with patch.object(fixture.gui.time,'monotonic',return_value=1000.):
            self.app.client.client.retry_not_before = 1010.
            self.app.poll()
        self.app.client.query.assert_not_called()
        self.assertIsNotNone(self.app.timer)

    def test_new_session_rechecks_order_evidence(self):
        self.ready()
        self.app._monitor_session_generation = self.app.client.client.session_generation - 1
        self.app.poll()
        self.app.features.validate_client.assert_called_once()

    def test_server_backoff_never_extends_deadline(self):
        self.ready()
        self.app.run_deadline = self.now.return_value - timedelta(seconds=1)
        self.app.client.client.retry_not_before = time.monotonic() + 60
        self.app.poll()
        self.assertFalse(self.app.monitoring)
        self.app.client.query.assert_not_called()

    def test_expired_preflight_revalidates_even_when_queries_recent(self):
        self.ready()
        self.app.last_validation_clock = (time.time()-301,time.monotonic()-301)
        self.app.poll()
        self.app.features.validate_client.assert_called_once()

    def test_stop_during_renewal_prevents_second_query(self):
        self.ready()
        self.app.client.query.side_effect = AuthenticationExpired('登录失效')
        self.app.features.validate_client.side_effect = lambda *a,**kw:self.app.cancel_event.set()
        self.app.poll()
        self.assertEqual(self.app.client.query.call_count,1)


class MonitorPrecheckRecoveryTests(unittest.TestCase):
    setUp = captcha.CaptchaGuardIntegrationTests.setUp
    tearDown = captcha.CaptchaGuardIntegrationTests.tearDown
    pump = captcha.CaptchaGuardIntegrationTests.pump

    def attempt(self):
        self.app.features.validate_client = Mock()
        self.app.advance = Mock()
        self.client.api.get_intervals.reset_mock()
        self.client.api.choose_verify.side_effect = [{'status':-1,'info':'登录失效'},{'status':1}]
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:not self.app.busy and not self.app.submitting)

    def test_precheck_auth_renews_requeries_and_submits_once(self):
        self.attempt()
        self.app.features.validate_client.assert_called_once()
        self.assertTrue(self.app.features.validate_client.call_args.kwargs['renew_expired'])
        self.client.api.get_intervals.assert_called_once()
        self.client.api.add_order.assert_called_once()
        self.assertFalse(self.errors)

    def test_second_precheck_expiry_is_not_renewed_twice(self):
        self.app.features.validate_client = Mock()
        self.app.advance = Mock()
        self.client.api.choose_verify.return_value = {'status':-1,'info':'登录失效'}
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.app.features.validate_client.assert_called_once()
        self.assertEqual(self.client.api.choose_verify.call_count,2)
        self.client.api.add_order.assert_not_called()

    def test_recovery_finds_new_same_sport_order_and_never_submits(self):
        self.app.features.validate_client = Mock(side_effect=lambda *a,**kw:None)
        self.app.advance = Mock()
        self.client.day_state = Mock(return_value=None)
        self.client.sport_locks = Mock(return_value={'18:00-19:30':'success'})
        self.client.api.choose_verify.return_value = {'status':-1,'info':'登录失效'}
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.client.api.add_order.assert_not_called()
        self.assertTrue(self.errors)

    def test_recovery_after_deadline_never_submits(self):
        def renew(*a,**kw):self.app.run_deadline=self.app.features.current_time()-timedelta(seconds=1)
        self.app.features.validate_client=Mock(side_effect=renew)
        self.app.advance=Mock()
        self.client.api.choose_verify.return_value={'status':-1,'info':'登录失效'}
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.client.api.add_order.assert_not_called()

    def test_unknown_submit_never_renews(self):
        self.app.features.validate_client=Mock()
        self.app.advance=Mock()
        self.client.api.add_order.return_value={'status':0,'outcome_unknown':True}
        self.app.automatic(self.app.slots[0],self.app.generation)
        self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.client.api.add_order.assert_called_once()
        self.app.features.validate_client.assert_not_called()

    def test_recovered_ocr_crosses_deadline_without_final_submit(self):
        self.app.features.validate_client=Mock()
        self.app.advance=Mock()
        self.client.api.choose_verify.side_effect=[{'status':-1,'info':'登录失效'},{'status':1}]
        def solve(_image):
            self.app.run_deadline=self.app.features.current_time()-timedelta(seconds=1)
            return 'AB12'
        self.app.solver.solve.side_effect=solve
        target=self.app.slots[0]
        self.app.automatic(target,self.app.generation)
        self.pump(lambda:not self.app.busy and not self.app.submitting)
        self.app.features.validate_client.assert_called_once()
        self.client.api.add_order.assert_not_called()
        self.assertIsNone(self.client.slot_state(target))
