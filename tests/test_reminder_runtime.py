"""Reminder scheduling uses synthetic official orders and isolated local stores."""
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import Mock, patch

import test_gui as fixtures
from orders import OfficialOrder, OrderSnapshot
from reminders import BJ, ReminderService
from reminder_context import ReadonlyOrders, ReminderSession


class ReminderRuntimeTests(unittest.TestCase):
    def setUp(self):
        fixtures.WindowTests.setUp(self)
        self.app.client.account = 'a' * 64
        self.f = self.app.features
        self.f.prewarm.set(False)
        self.f.auto_resume.set(False)
        self.app.solver = Mock()
        self.f.capture_reminder_session(dict(sid='synthetic-session', uid='synthetic-user'))
        self.moment = datetime(2030, 1, 7, 19, 0, tzinfo=BJ)
        self.order = OfficialOrder('synthetic-order', '', '2030-01-07', '19:30-21:00',
                                   '周一', '翔安', '翔安健身房', '16', '14', '67', 'active', '有效预约')
        self.book = SimpleNamespace(account=self.app.client.account,
                                    fetch_orders=Mock(return_value=OrderSnapshot((self.order,), True, 1)))
        self.f.new_reminder_booking = Mock(return_value=self.book)
        self.service = self.f.reminders
        self.service.booking_factory = self.f.new_reminder_booking
        self.service.clock = lambda: self.moment
        self.service.configure(True, 30, True, False)
        self.fake_mono = 1000.0
        self.clock_patch = patch('desktop_features.time.monotonic', side_effect=lambda: self.fake_mono)
        self.clock_patch.start()
        self.after_patch = patch.object(self.app, 'after', return_value=None)
        if self.f.timer:
            self.app.after_cancel(self.f.timer)
        self.after_patch.start()

    def tearDown(self):
        self.after_patch.stop()
        self.clock_patch.stop()
        fixtures.WindowTests.tearDown(self)

    def turn(self):
        self.f.tick()

    def finish(self):
        if self.service.thread:
            self.service.thread.join(2)
            self.assertFalse(self.service.thread.is_alive())

    def test_ticks_check_independently_once_per_minute_and_publish_desktop_notice(self):
        with patch.object(self.app, 'work', side_effect=AssertionError('booking lane must stay free')):
            self.turn()
            self.finish()
            self.turn()
            notice = self.f.reminder_notice_for_view()
            self.assertIn('2030-01-07 19:30-21:00', notice['text'])
            self.assertEqual(self.app.status.get(), notice['text'])
            calls = self.book.fetch_orders.call_count
            for _ in range(58):
                self.fake_mono += 1
                self.turn()
            self.assertEqual(self.book.fetch_orders.call_count, calls)
            self.fake_mono += 2
            self.turn()
            self.finish()
            self.assertGreater(self.book.fetch_orders.call_count, calls)
            self.assertEqual(self.service.events.qsize(), 0)
            self.assertEqual(self.f.reminder_notice_for_view()['id'], notice['id'])

    def test_blocked_official_read_never_blocks_ticks_or_starts_parallel_workers(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def read():
            entered.set()
            release.wait(2)
            return OrderSnapshot((), True, 1)

        self.book.fetch_orders.side_effect = read
        started = time.perf_counter()
        self.turn()
        self.assertLess(time.perf_counter() - started, .3)
        try:
            self.assertTrue(entered.wait(1))
            self.fake_mono += 61
            self.turn()
            self.book.fetch_orders.assert_called_once()
        finally:
            release.set()
            self.finish()

    def test_desktop_notice_is_hidden_after_disable_account_change_and_entry_time(self):
        self.turn()
        self.finish()
        self.turn()
        self.assertTrue(self.f.reminder_notice_for_view())
        original = self.f._reminder_session
        self.f._reminder_session = ReminderSession('different', 'different', 'b' * 64)
        self.assertFalse(self.f.reminder_notice_for_view())
        self.f._reminder_session = original
        self.assertTrue(self.f.reminder_notice_for_view())
        self.service.configure(False, 30, True, False)
        self.assertFalse(self.f.reminder_notice_for_view())
        self.service.configure(True, 30, True, False)
        self.moment += timedelta(minutes=31)
        self.assertFalse(self.f.reminder_notice_for_view())

    def test_cancelled_incomplete_and_unknown_orders_do_not_generate_a_notice(self):
        for order, complete in ((replace(self.order, state='cancelled'), True),
                                (self.order, False), (replace(self.order, state='unknown'), True)):
            self.book.fetch_orders.return_value = OrderSnapshot((order,), complete, 1)
            self.turn()
            self.finish()
            self.turn()
            self.assertFalse(self.f.reminder_notice_for_view())
            self.fake_mono += 61

    def test_published_desktop_notice_disappears_when_official_order_is_cancelled(self):
        self.turn()
        self.finish()
        self.turn()
        self.assertTrue(self.f.reminder_notice_for_view())
        self.book.fetch_orders.return_value = OrderSnapshot((replace(self.order, state='cancelled'),), True, 1)
        self.fake_mono += 61
        self.turn()
        self.finish()
        self.assertFalse(self.f.reminder_notice_for_view())

    def test_all_authorized_channels_send_once_and_booking_progress_is_preserved(self):
        sent = []
        self.service.sender = lambda *_: sent.append('feishu')
        self.service.extra_sender = lambda channel, *_: sent.append(channel)
        self.service.channel_enabled = lambda _: True
        self.service.configure(True, 30, True, True, wechat=True, system=True, email=True, serverchan=True)
        self.app.submitting = True
        self.app.status.set('正在提交合成预约')
        try:
            self.turn()
            self.finish()
            self.turn()
            self.assertTrue(self.f.reminder_notice_for_view())
            self.assertEqual(self.app.status.get(), '正在提交合成预约')
            self.assertEqual(sorted(sent), ['email', 'feishu', 'serverchan', 'system', 'wechat'])
            self.fake_mono += 61
            self.turn()
            self.finish()
            self.assertEqual(len(sent), 5)
        finally:
            self.app.submitting = False

    def test_account_switch_during_slow_read_never_delivers_old_account_message(self):
        entered, release = threading.Event(), threading.Event()

        def read():
            entered.set()
            release.wait(2)
            return OrderSnapshot((self.order,), True, 1)

        self.book.fetch_orders.side_effect = read
        self.turn()
        try:
            self.assertTrue(entered.wait(1))
            self.f._reminder_session = ReminderSession('different', 'different', 'b' * 64)
        finally:
            release.set()
            self.finish()
        self.assertEqual(self.service.events.qsize(), 0)
        self.assertFalse(self.f.reminder_notice_for_view())

    def test_reloaded_enabled_settings_report_enabled(self):
        restarted = ReminderService(self.service.path)
        try:
            self.assertTrue(restarted.enabled)
            self.assertIn('已启用', restarted.status)
        finally:
            restarted.close()

    def test_multiple_notices_remain_visible_and_acknowledgement_does_not_hide_newer_messages(self):
        second = replace(self.order, order_id='another-synthetic-order', time='19:20-20:00')
        self.book.fetch_orders.return_value = OrderSnapshot((self.order, second), True, 1)
        self.turn()
        self.finish()
        self.turn()
        current = self.f.reminder_notice_for_view()
        self.assertIn(self.order.time, current['text'])
        self.assertIn(second.time, current['text'])
        self.f.dismiss_reminder_notice('stale-id')
        self.assertEqual(self.f.reminder_notice_for_view(), current)
        self.f.dismiss_reminder_notice(current['id'])
        self.assertFalse(self.f.reminder_notice_for_view())
        self.assertNotIn('2030-01-07', self.app.status.get())
        self.fake_mono += 61
        self.turn()
        self.finish()
        self.turn()
        self.assertFalse(self.f.reminder_notice_for_view())

    def test_account_reset_drops_reminder_status_without_changing_booking_progress(self):
        self.turn()
        self.finish()
        self.turn()
        self.f.clear_reminder_notice()
        self.assertNotIn('2030-01-07', self.app.status.get())
        self.app.status.set('正在预约')
        self.f.clear_reminder_notice()
        self.assertEqual(self.app.status.get(), '正在预约')

    def test_worker_start_and_reminder_errors_leave_plan_tick_running(self):
        with patch('reminders.threading.Thread.start', side_effect=RuntimeError('synthetic-start-failure')):
            self.assertFalse(self.service.check_async(self.book))
        with patch.object(self.service, 'check_async', side_effect=RuntimeError('synthetic-worker-failure')), \
                patch.object(self.f, 'expire_plans') as plans:
            self.turn()
            plans.assert_called_once()
        self.assertIn('预约任务继续运行', self.service.status)


class ReadonlyReminderTests(unittest.TestCase):
    def test_reads_live_active_projection_and_closes_http_session(self):
        session = ReminderSession('synthetic-session', 'synthetic-user', 'a' * 64)
        with patch('xdty_booking.api.ApiClient') as client, patch('xdty_booking.api.XdtyApi') as api, \
                patch('orders.fetch_orders', return_value=OrderSnapshot((), True, 1)) as fetch:
            ReadonlyOrders(session).fetch_orders()
        fetch.assert_called_once_with(api.return_value, active_only=True)
        client.return_value.session.close.assert_called_once()
