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
