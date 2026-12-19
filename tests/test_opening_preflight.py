"""Opening preparation and expensive reconciliation must not repeat each other."""
from datetime import datetime
from unittest.mock import Mock, patch
import unittest
from types import SimpleNamespace
import test_gui as fixture
from booking import Booking

gui = fixture.gui


class OpeningPreflightTests(unittest.TestCase):
    def setUp(self):
        fixture.WindowTests.setUp(self)
        self.app.client = Booking('isolated', 'offline', state_path=self.task_temp.name+'/orders.db')
        self.app.client.query = Mock(return_value=[])
        self.app.client.warm_hot_path = Mock()
        self.app.features.validate_client = Mock()
        self.app.prepare_solver = Mock(return_value=Mock())
        self.app.advance = Mock()
        self.clock = patch.object(self.app.features, 'current_time', return_value=datetime.fromisoformat('2026-12-18T06:58:00+08:00'))
        self.now = self.clock.start()
        fixture.WindowTests.sync_worker(self)

    def tearDown(self):
        self.clock.stop()
        fixture.WindowTests.tearDown(self)

    def test_preflight_finishes_before_open_without_query_and_open_queries_once(self):
        app = self.app
        app.start()
        app.features.validate_client.assert_not_called()
        self.now.return_value = datetime.fromisoformat('2026-12-18T06:59:00+08:00')
        app._begin_monitor_check()
        app.features.validate_client.assert_called_once()
        app.prepare_solver.assert_called_once()
        app.client.query.assert_not_called()
        self.assertFalse(app.initializing)
        self.now.return_value = datetime.fromisoformat('2026-12-18T07:00:00+08:00')
        app.poll()
        app.client.query.assert_called_once()
        app.features.validate_client.assert_called_once()

    def test_cross_midnight_arms_next_day_preflight_and_stop_cancels_it(self):
        app = self.app
        self.now.return_value = datetime.fromisoformat('2026-12-18T12:00:00+08:00')
        app.start()
        app.features.validate_client.reset_mock()
        app.client.query.reset_mock()
        self.now.return_value = datetime.fromisoformat('2026-12-19T00:00:01+08:00')
        app.poll()
        app.client.query.assert_not_called()
        self.now.return_value = datetime.fromisoformat('2026-12-19T06:59:00+08:00')
        app.poll()
        app.features.validate_client.assert_called_once()
        app.client.query.assert_not_called()
        app.stop()
        self.assertIsNone(app.timer)
        app._begin_monitor_check()
        app.features.validate_client.assert_called_once()

    def test_recent_successful_long_check_replaces_old_poll_but_sleep_revalidates(self):
        app = self.app
        self.now.return_value = datetime.fromisoformat('2026-12-18T12:00:00+08:00')
        app.monitoring = True
        app.last_poll_clock = (800., 800.)
        app.last_validation_clock = (995., 995.)
        with patch.object(gui.time, 'time', return_value=1000.), patch.object(gui.time, 'monotonic', return_value=1000.):
            app.poll()
        app.features.validate_client.assert_not_called()
        app.client.query.assert_called_once()
        with patch.object(gui.time, 'time', return_value=1200.), patch.object(gui.time, 'monotonic', return_value=1200.):
            app.poll()
        app.features.validate_client.assert_called_once()

    def test_failed_preflight_retries_before_open_and_preserves_initialization(self):
        app = self.app
        self.now.return_value = datetime.fromisoformat('2026-12-18T06:59:30+08:00')
        app.features.validate_client.side_effect = [gui.RetryLater('official incomplete'), None]
        app.start()
        self.assertTrue(app.initializing)
        self.assertIsNone(app._preflight_done_day)
        self.assertIsNone(app.last_validation_clock)
        app.client.query.assert_not_called()
        app._begin_monitor_check()
        self.assertEqual(app.features.validate_client.call_count, 2)
        self.assertFalse(app.initializing)
        app.client.query.assert_not_called()

    def test_auto_receipt_reader_omits_history_manual_reader_remains_full(self):
        from orders import OrderSnapshot
        app = self.app
        app.features._reminder_session = SimpleNamespace(account=app.client.account, sid='isolated', uid='offline')
        with patch('xdty_booking.api.ApiClient') as client, patch('orders.fetch_orders', return_value=OrderSnapshot((), True, 1)) as fetch:
            app.features.orders_reader(app.client, active_only=True)(None, None)
            self.assertEqual(fetch.call_args.kwargs['monitor_ids'], set())
            app.features.orders_reader(app.client)(None, None)
            self.assertIsNone(fetch.call_args.kwargs['monitor_ids'])
            self.assertEqual(client.return_value.session.close.call_count, 2)


if __name__ == '__main__':
    unittest.main()
