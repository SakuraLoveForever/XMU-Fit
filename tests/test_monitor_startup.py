"""Isolated monitor startup: real Tk worker, synthetic school responses."""
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import Mock, patch

from booking import Booking, RetryLater
from orders import fetch_orders
from test_orders import raw, api_for
import test_gui as gui


class MonitorStartupTests(unittest.TestCase):
    def setUp(self):
        gui.WindowTests.setUp(self)
        self.net = patch("requests.sessions.Session.request", side_effect=AssertionError("offline"))
        self.net.start()
        self.client = Booking("synthetic", "monitor-user", state_path=Path(self.task_temp.name)/"test.db")
        self.client.api = Mock()
        self.app.client = self.client
        self.app.features.prewarm.set(False)
        self.app.features.notifications.set(False)
        self.app.storage_load = lambda key: {"sid":"synthetic", "uid":"monitor-user"} if key=="session" else {}
        self.app.poll = Mock()
        self.release = threading.Event()

    def tearDown(self):
        self.release.set()
        if self.app.monitoring:
            self.app.stop()
        self.pump(lambda: not self.app.busy)
        self.net.stop()
        gui.WindowTests.tearDown(self)

    def pump(self, condition):
        end = time.monotonic()+4
        while not condition() and time.monotonic()<end:
            self.app.update()
            time.sleep(.01)
        self.assertTrue(condition(), self.app.status.get())

    def lock(self):
        with self.client._db() as db:
            db.execute("insert into orders values(?,?,?)",(self.client.account,"2026-12-18","unknown"))
            db.execute("insert into order_meta values(?,?,?,?,?)",(self.client.account,"2026-12-18","19:30-21:00","67","local"))

    def test_42_rows_last_page_active_one_detail_and_full_manual_history(self):
        rows = [raw(str(i),2 if i%2 else 3) for i in range(40)]
        rows.extend([raw("no-show",4,audit_status_text="未核销"),raw("active")])
        pages = [rows[i:i+10] for i in range(0,len(rows),10)]+[[]]
        self.client.api = api_for(pages)
        snapshot = self.client.reconcile_monitor().snapshot
        self.assertTrue(snapshot.history_omitted)
        self.assertEqual((snapshot.pages,snapshot.active_count),(6,1))
        self.client.api.order_details.assert_called_once_with("active","")
        self.assertEqual(self.client.day_state("2026-12-18"),"success")
        manual=api_for(pages)
        self.assertEqual(len(fetch_orders(manual).records),42)
        self.assertEqual(manual.order_details.call_count,42)

    def test_cancel_needs_full_history_and_no_conflict(self):
        self.lock()
        pages=[[raw("old",2)],[raw("local",3)],[]]
        self.client.api=api_for(pages)
        self.client.api.order_details.side_effect=TimeoutError()
        with self.assertRaises(RetryLater):self.client.reconcile_monitor()
        self.assertEqual(self.client.day_state("2026-12-18"),"unknown")
        self.client.api=api_for([[raw("local",3),raw("conflict",4,audit_status_text="未核销")],[]])
        self.assertFalse(self.client.reconcile_monitor().unlocked)
        self.client.api=api_for(pages)
        result=self.client.reconcile_monitor()
        self.assertFalse(result.snapshot.history_omitted)
        self.assertEqual(self.client.api.order_details.call_count,2)
        self.assertEqual(result.unlocked,("2026-12-18",))

    def test_partial_page_or_missing_active_detail_blocks_monitor(self):
        self.lock()
        for pages in ([[raw("local",3)],[raw("local",3)]],[[raw("active")],[]]):
            self.client.api=api_for(pages)
            if not pages[1]:self.client.api.order_details.side_effect=TimeoutError()
            with self.assertRaises(RetryLater):self.client.reconcile_monitor()
            self.assertEqual(self.client.day_state("2026-12-18"),"unknown")

    def test_real_worker_stages_and_cancellation(self):
        self.client.api=api_for([[raw()],[raw()],[]])
        def blocked(*args):
            self.release.wait(4)
            return {"status":1,"data":{"details":[{}]}}
        self.client.api.order_details.side_effect=blocked
        self.app.start()
        self.assertIn("验证学校登录",self.app.status.get())
        self.pump(lambda:"订单详情" in self.app.status.get())
        self.assertTrue(self.app.busy)
        self.app.stop()
        self.release.set()
        self.pump(lambda:not self.app.busy)
        self.app.poll.assert_not_called()
        self.assertIn("停止",self.app.status.get())
        self.assertIsNone(self.client.day_state("2026-12-18"))

    def test_model_label_only_while_loading_and_poll_after_success(self):
        self.client.api=api_for([[],[]])
        self.app.solver=None
        with patch.object(self.app,"prepare_solver",side_effect=lambda:self.release.wait(4) and Mock()):
            self.app.start()
            self.pump(lambda:"加载本地验证码模型" in self.app.status.get())
            self.assertEqual(self.client.api.my_subscribe.call_count,2)
            self.release.set()
            self.pump(lambda:self.app.poll.called)
            self.assertFalse(self.app.initializing)

    def test_retry_preserves_specific_failure_and_does_not_poll(self):
        self.client.api=api_for([[raw()],[raw()],[]])
        self.client.api.order_details.side_effect=TimeoutError()
        self.app.start()
        self.pump(lambda:not self.app.busy)
        self.assertIn("详情不全",self.app.status.get())
        self.assertIn("重新检查",self.app.status.get())
        self.assertTrue(self.app.initializing)
        self.app.stop_day(self.app.target_dates[0])
        self.app.poll.assert_not_called()
        self.assertFalse(self.app.submitting)
