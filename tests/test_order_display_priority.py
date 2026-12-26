"""Order-history display yields to booking without changing official safeguards."""
from datetime import timedelta
import threading
import time
import unittest
from unittest.mock import Mock, patch

from orders import OrderSnapshot, ReconcileResult, fetch_orders, _record
from policies import now
from scheduling import Plan
from test_orders import raw, api_for
import test_gui as fixture


class OrderDisplayPriorityTests(unittest.TestCase):
    setUp = fixture.WindowTests.setUp
    tearDown = fixture.WindowTests.tearDown

    def pump(self, condition):
        end = time.monotonic() + 4
        while not condition() and time.monotonic() < end:
            fixture.pump_background_event(self.app)
            time.sleep(.01)
        self.assertTrue(condition())

    def test_start_interrupts_slow_history_after_current_http_and_preserves_rows(self):
        a, v = self.app, self.app.features.orders
        a.client.account = 'isolated'
        old = _record(raw('saved', 2), {})
        v.account = a.client.account
        v._merge((old,))
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        api = api_for([[raw('one', 2), raw('two', 2)], []])

        def detail(*args):
            entered.set()
            release.wait(3)
            return {'status': 1, 'data': {'details': [{}]}}

        api.order_details.side_effect = detail
        saver = Mock()

        def factory(booking):
            def read(progress, partial):
                try:
                    result = fetch_orders(api, progress=progress, on_records=partial)
                    read.save_history = saver
                    return result
                finally:
                    finished.set()
            read.safe_to_unlock = lambda: True
            return read

        v.reader_factory = factory
        v.refresh()
        self.pump(entered.is_set)
        a.features.prewarm.set(False)
        a.work = Mock(return_value=True)
        a.start()
        self.assertTrue(a.monitoring)
        self.assertFalse(v.loading)
        self.assertIn(old, v.records)
        release.set()
        self.pump(finished.is_set)
        # Wait for App._drain to deliver the cancelled reader's real callback.
        self.pump(lambda:not a.notice_busy)
        self.assertEqual(api.order_details.call_count, 1)
        a.client.reconcile_orders.assert_not_called()
        saver.assert_not_called()
        self.assertIn(old, v.records)

    def test_monitor_open_and_refresh_use_cache_then_allow_normal_refresh_after_stop(self):
        a, v = self.app, self.app.features.orders
        a.client.account = 'isolated'
        old = _record(raw('saved', 2), {})
        v.history_load = lambda key: {'records': [old.__dict__]}
        v.run_async = Mock(return_value=True)
        v.reader_factory = Mock()
        a.monitoring = True
        v.open_cached()
        v.refresh(active_only=True)
        self.assertIn(old, v.records)
        self.assertIn('任务结束后可刷新', v.status.get())
        v.run_async.assert_not_called()
        v.reader_factory.assert_not_called()
        a.monitoring = False
        v.refresh()
        v.run_async.assert_called_once()

    def test_plan_pauses_only_preflight_window_and_reuses_only_recent_matching_validation(self):
        a, f = self.app, self.app.features
        when = now().replace(microsecond=0) + timedelta(minutes=10)
        f.plan = Plan(dict(enabled=True, mode='once', once=when.isoformat(), preflight_minutes=5))
        with patch.object(f, 'current_time', return_value=when - timedelta(minutes=6)):
            self.assertEqual(f.orders_priority_reason(), '')
        with patch.object(f, 'current_time', return_value=when - timedelta(minutes=4)):
            self.assertIn('计划', f.orders_priority_reason())
        with patch.object(f, 'current_time', return_value=when + timedelta(minutes=16)):
            self.assertEqual(f.orders_priority_reason(), '')

        scope = (a.client.STADIUM, a.client.VENUE)
        f._plan_validation = (a.client, a.generation, scope, when.isoformat(), when, 100)
        with patch.object(f, 'current_time', return_value=when + timedelta(seconds=5)), patch('desktop_features.time.monotonic', return_value=105):
            self.assertTrue(f.take_plan_preflight(a.client, when + timedelta(minutes=15)))
        self.assertIsNone(f._plan_validation)
        for changed_scope, age in [(scope, 95), (('other', 'venue'), 5)]:
            f._plan_validation = (a.client, a.generation, changed_scope, when.isoformat(), when, 100)
            with patch.object(f, 'current_time', return_value=when + timedelta(seconds=age)), patch('desktop_features.time.monotonic', return_value=100 + age):
                self.assertFalse(f.take_plan_preflight(a.client, when + timedelta(minutes=15)))

    def test_cancelled_reader_never_waits_for_booking_lock(self):
        v = self.app.features.orders
        booking = Mock(_lock=threading.Lock())
        booking._lock.acquire()
        cancelled = threading.Event()
        cancelled.set()
        from orders import OrdersError
        with self.assertRaises(OrdersError):
            with v._reader_lock(booking, cancelled):
                self.fail('must not enter reconciliation')
        booking._lock.release()

    def test_scheduled_start_consumes_fresh_preflight_once_and_rechecks_old_result(self):
        from booking import Booking
        a, f = self.app, self.app.features
        a.client = Booking('isolated', 'priority', state_path=self.task_temp.name + '/orders.db')
        a.client.query = Mock(return_value=[])
        a.advance = Mock()
        a.prepare_solver = Mock(return_value=Mock())
        f.validate_client = Mock()
        fixture.WindowTests.sync_worker(self)
        moment = now().replace(microsecond=0)
        deadline = moment + timedelta(minutes=15)
        with patch.object(f, 'current_time', return_value=moment):
            f._plan_validation = (a.client, a.generation, (16, 14), moment.isoformat(), moment, time.monotonic())
            a.start(context={'mode': 'scheduled', 'deadline': deadline})
            self.assertTrue(a.monitoring)
            f.validate_client.assert_not_called()
            a.client.query.assert_called_once()
            a.stop()
            f._plan_validation = (a.client, a.generation, (16, 14), moment.isoformat(), moment - timedelta(seconds=120), time.monotonic() - 120)
            a.start(context={'mode': 'scheduled', 'deadline': deadline})
            f.validate_client.assert_called_once()

    def test_scheduled_start_reuses_fresh_warm_and_stages_preopening_refresh(self):
        from booking import Booking
        a, f = self.app, self.app.features
        a.client = Booking('isolated', 'priority', state_path=self.task_temp.name + '/orders.db')
        a.client.query = Mock(return_value=[])
        a.client.warm_hot_path = Mock()
        a.advance = Mock()
        a.prepare_solver = Mock(return_value=Mock())
        f.validate_client = Mock()
        fixture.WindowTests.sync_worker(self)
        moment = now().replace(microsecond=0)
        deadline = moment + timedelta(minutes=15)
        with patch.object(f, 'current_time', return_value=moment):
            f._plan_validation = (a.client, a.generation, (16, 14), moment.isoformat(), moment, time.monotonic())
            f._plan_warmed = (a.client, a.generation, (16, 14), moment.isoformat(), moment, time.monotonic())
            a.start(context={'mode': 'scheduled', 'deadline': deadline})
            self.assertTrue(a.monitoring)
            f.validate_client.assert_not_called()
            a.client.warm_hot_path.assert_not_called()
            a.stop()
            f._plan_warmed = (a.client, a.generation, (16, 14), moment.isoformat(), moment - timedelta(seconds=60), time.monotonic() - 60)
            a.start(context={'mode': 'scheduled', 'deadline': deadline})
            a.client.warm_hot_path.assert_called_once()

        # Verify T-60s refresh, T-25s warm, T-5s keepalive trigger in tick().
        opening = now().replace(microsecond=0) + timedelta(minutes=1)
        f.plan = Plan(dict(enabled=True, mode='once', once=opening.isoformat(), preflight_minutes=5))
        f.completed_plans.clear()
        f.preflight_done.add(opening.isoformat())
        f.preflight_refresh_done.clear()
        f.warm_done.clear()
        f.keepalive_done.clear()
        a.monitoring = False
        a.busy = False
        a.submitting = False
        a.client.warm_hot_path.reset_mock()
        a.client.api.get_venue_config = Mock(return_value={'status': 1})
        f.validate_client.reset_mock()
        with patch('desktop_features.now', return_value=opening - timedelta(seconds=60)):
            f.tick()
            self.assertEqual(f.validate_client.call_count, 1)
            self.assertIsNotNone(f._plan_validation)
        with patch('desktop_features.now', return_value=opening - timedelta(seconds=25)):
            f.tick()
            a.client.warm_hot_path.assert_called_once()
            self.assertIsNotNone(f._plan_warmed)
        with patch('desktop_features.now', return_value=opening - timedelta(seconds=5)):
            f.tick()
            a.client.api.get_venue_config.assert_called_once()
