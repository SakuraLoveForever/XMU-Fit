"""Offline daily opening boundary checks with the real hidden Tk application."""
from datetime import datetime
import queue
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_gui as fixture

gui = fixture.gui


class DailyOpeningTests(unittest.TestCase):
    def setUp(self):
        fixture.WindowTests.setUp(self)
        self.clock = patch.object(self.app.features, 'current_time', return_value=datetime.fromisoformat('2026-12-18T06:59:59+08:00'))
        self.now = self.clock.start()

    def tearDown(self):
        self.clock.stop()
        fixture.WindowTests.tearDown(self)

    def test_default_start_waits_without_school_requests_and_stop_cancels_timer(self):
        self.assertEqual(self.app.monitor_start_var.get(), '07:00')
        with patch.object(self.app, 'work') as work:
            self.app.start()
            self.assertTrue(self.app.monitoring)
            self.assertTrue(self.app.initializing)
            self.assertIn('07:00', self.app.status.get())
            work.assert_not_called()
            self.assertEqual(str(self.app.stop_button['state']), 'normal')
            self.app.stop()
            self.assertIsNone(self.app.timer)
            self.assertFalse(self.app.monitoring)

    def test_custom_start_persists_and_opens_at_exact_beijing_minute(self):
        self.app.monitor_start_var.set('08:30')
        with patch.object(gui, 'save') as save:
            self.app.persist()
        self.assertEqual(save.call_args.args[1]['monitor_start'], '08:30')
        self.assertEqual(self.app.monitor_wait_seconds(datetime.fromisoformat('2026-12-18T00:29:59+00:00')), 1)
        self.assertEqual(self.app.monitor_wait_seconds(datetime.fromisoformat('2026-12-18T00:30:00+00:00')), 0)
        self.app.monitor_start_var.set('25:00')
        with self.assertRaises(gui.SafeError):
            self.app.persist()

    def test_midnight_poll_and_submit_wait_without_network_work(self):
        self.now.return_value = datetime.fromisoformat('2026-12-19T00:00:01+08:00')
        self.app.monitoring = True
        with patch.object(self.app, 'work') as work:
            self.app.poll()
            work.assert_not_called()
            self.app.automatic(fixture.slot(), self.app.generation)
            work.assert_not_called()
        self.assertIn('07:00', self.app.status.get())

    def test_scheduled_run_keeps_its_explicit_time(self):
        self.app.task_mode = 'scheduled'
        self.assertEqual(self.app.monitor_wait_seconds(), 0)
        self.assertFalse(self.app.wait_for_monitor_start(Mock()))

    def test_launch_before_open_accepts_empty_catalog_with_saved_selection(self):
        app = self.app
        app.runtime = Mock(settings={'auto_book_on_launch': True})
        app.client.account = 'offline'
        app.settings['selection_account'] = 'offline'
        app.settings['single_date'] = __import__('datetime').date.today().isoformat()
        app.client.query.return_value = []
        fixture.WindowTests.sync_worker(self)
        app._initial_refresh(app.client, app.generation)
        self.assertTrue(app.monitoring)
        self.assertIn('07:00', app.status.get())
        app.client.auto_book.assert_not_called()
        app.stop()
        app.settings['selection_account'] = 'different'
        app._initial_refresh(app.client, app.generation)
        self.assertFalse(app.monitoring)

    def test_launch_before_open_rejects_stale_date_and_empty_selection(self):
        app = self.app
        app.runtime = Mock(settings={'auto_book_on_launch': True})
        app.client.account = 'offline'
        app.settings['single_date'] = '2000-01-01'
        app.client.query.return_value = []
        fixture.WindowTests.sync_worker(self)
        app._initial_refresh(app.client, app.generation)
        self.assertFalse(app.monitoring)
        app.settings['single_date'] = __import__('datetime').date.today().isoformat()
        app.selection.times.clear()
        app._initial_refresh(app.client, app.generation)
        self.assertFalse(app.monitoring)

    def test_final_submission_guard_rechecks_clock_and_does_not_latch_global_stop(self):
        event = threading.Event()
        clock = Mock(return_value=datetime.fromisoformat('2026-12-18T23:59:59+08:00'))
        guard = gui.MonitorStartGuard(event, '07:00', clock)
        self.assertFalse(guard.is_set())
        clock.return_value = datetime.fromisoformat('2026-12-19T00:00:00+08:00')
        self.assertTrue(guard.is_set())
        self.assertTrue(guard.wait(0))
        self.assertFalse(event.is_set())
        clock.return_value = datetime.fromisoformat('2026-12-19T07:00:00+08:00')
        self.assertFalse(guard.is_set())

    def test_monitor_mode_preopen_keepalive_refreshes_behavior_cache(self):
        import tempfile
        from pathlib import Path
        from booking import Booking
        with tempfile.TemporaryDirectory() as tmp:
            booking = Booking('sid-1', 'uid-1', state_path=Path(tmp) / 'orders.sqlite3', multi=True)
            booking.use_court(dict(
                stadium_id='13', venue_id='11', category_id='3', area_id='29',
                user_range='[29,30]', stadium_name='翔安校区羽毛球场', project_name='羽毛球',
                campus='翔安', name='01', badminton_mode='time',
            ))
            booking.api.get_venue_config = Mock(return_value=dict(
                status=1, data=dict(info=dict(behavior_captcha=True, behavior_captcha_type='clickWord'))
            ))
            self.app.client = booking
            self.app.monitoring = True
            self.app._preflight_done_day = '2026-12-18'
            self.app._keepalive_done_day = None
            self.now.return_value = datetime.fromisoformat('2026-12-18T06:59:55+08:00')
            fixture.WindowTests.sync_worker(self)
            cb = Mock()
            self.assertTrue(self.app.wait_for_monitor_start(cb))
            booking.api.get_venue_config.assert_called_once()
            self.assertEqual(booking._cached_behavior_kind(), 'clickWord')
            self.assertEqual(self.app._keepalive_done_day, '2026-12-18')

    def test_stale_snapshot_handoff_repolls_immediately_and_monitor_fast_retries_full(self):
        import tempfile
        import time
        from pathlib import Path
        from dataclasses import replace
        from booking import Booking, CapacityFull
        from policies import SlotPolicy
        with tempfile.TemporaryDirectory() as tmp, patch('policies.now', side_effect=self.now):
            booking = Booking('sid-1', 'uid-1', state_path=Path(tmp) / 'orders.sqlite3', multi=True)
            booking.use_court(dict(
                stadium_id='13', venue_id='11', category_id='3', area_id='29',
                user_range='[29,30,41,42]', stadium_name='翔安校区羽毛球场', project_name='羽毛球',
                campus='翔安', name='01', badminton_mode='time',
            ))
            self.app.client = booking
            self.app.monitoring = True
            self.app.task_mode = 'monitor'
            self.app.target_dates = ['2026-12-27']
            self.app.selection.times = {'19:00-20:00', '20:00-21:00'}
            self.app.selection.priority = 'latest'
            self.app.features.shared_times.set(True)
            self.app.features.policy = SlotPolicy(['19:30-21:00'], cutoff_minutes=5)
            self.now.return_value = datetime.fromisoformat('2026-12-26T07:00:17+08:00')
            s_early = replace(fixture.slot(date='2026-12-27', time='19:00-20:00', remaining=1), column_id='29')
            s_late = replace(fixture.slot(date='2026-12-27', time='20:00-21:00', remaining=1), column_id='30')
            self.app.slots = [s_early, s_late]
            booking._candidate_slots = (
                s_early,
                replace(s_early, column_id='41'),
                replace(s_early, column_id='42'),
                s_late,
            )
            # 1) Stale _query_at (>5s) triggers immediate poll() instead of submitting stale court.
            booking._query_at = time.monotonic() - 10
            with patch.object(self.app, 'poll') as poll, patch.object(self.app, 'automatic') as automatic:
                self.app.advance(self.app.generation)
            poll.assert_called_once()
            automatic.assert_not_called()
            # 2) Fresh _query_at picks roomier 19:00-20:00 (3 free courts vs 1) despite unrelated gym ordered list.
            booking._query_at = time.monotonic()
            with patch.object(self.app, 'automatic') as automatic:
                self.app.advance(self.app.generation)
            automatic.assert_called_once()
            self.assertEqual(automatic.call_args.args[0].time, '19:00-20:00')
            # 3) Monitor mode CapacityFull in badminton time mode schedules 250ms fast retry.
            self.app.attempted_dates = {'2026-12-27'}
            self.app._scheduled_fast_retry = True
            with patch.object(self.app, 'after', return_value='fast-timer') as after:
                self.app.advance(self.app.generation)
            after.assert_called_once_with(250, self.app.poll)


class ExpectedWorkerOutcomeTests(unittest.TestCase):
    def test_cancel_and_retry_keep_callback_errors_without_exception_logs(self):
        from orders import OrdersError
        for error in (gui.Cancelled('stopped'), gui.RetryLater('retry'), OrdersError('cancelled', '旧查询已取消')):
            with self.subTest(error=type(error).__name__), patch.object(gui.logger, 'exception') as logged:
                app = SimpleNamespace(busy=False, notice_active=set(), events=queue.Queue())
                def fail():
                    raise error
                callback = Mock()
                self.assertTrue(gui.App.work(app, fail, callback))
                result = app.events.get(timeout=2)
                self.assertIs(result[0], callback)
                self.assertIs(result[2], error)
                logged.assert_not_called()


if __name__ == '__main__':
    unittest.main()
