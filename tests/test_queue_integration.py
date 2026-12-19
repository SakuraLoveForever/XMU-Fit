"""Real lobby + queue bridge; all order calls are isolated."""
from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

from controller import Bridge
from policies import now
from queue_runtime import QueueRuntime
from test_sports_desk import SportsDeskTests


class QueueIntegrationTests(TestCase):
    setUp = SportsDeskTests.setUp
    tearDown = SportsDeskTests.tearDown

    def prepare(self, backup=False):
        a = self.app
        a.features.shared_times.set(True)
        a.selection.times = {self.tm}
        self.desk.template("template_create", {"title":"晚间健身"})
        template, = self.desk.templates()
        bridge = self.bridge = Bridge.__new__(Bridge)
        bridge.offline = False
        bridge.app, bridge.f, bridge.sports = a, a.features, self.desk
        bridge.snapshot = lambda: bridge.tasks.snapshot()
        bridge.tasks = a.booking_queue = QueueRuntime(a, self.desk, False)
        tomorrow = (now().date() + timedelta(days=1)).isoformat()
        task = dict(preset=template["id"], date=tomorrow, time=now().strftime("%H:%M"))
        result = bridge.dispatch(dict(action="queue_save", tasks=[task, dict(task, fallback=True)] if backup else [task]))
        self.assertNotIn("court", result["tasks"][0])
        self.assertEqual(result["tasks"][0]["times"], [self.tm])
        self.desk.template("template_delete", template)
        return bridge.tasks

    def test_snapshot_and_mutual_exclusion(self):
        q = self.prepare()
        a = self.app
        for attr in ("monitoring", "busy", "submitting", "draining"):
            with patch.object(a, attr, True), self.assertRaises(ValueError):
                self.bridge.dispatch({"action":"queue_start"})
        with patch.object(a.features.plan,"enabled",True), self.assertRaises(ValueError):
            self.bridge.dispatch({"action":"queue_start"})
        a.set_test_mode(True, 1)
        self.bridge.dispatch({"action":"queue_start"})
        for action in ("test_mode_set", "start", "refresh", "plan_save", "template_create", "book_now", "login"):
            with self.assertRaises(ValueError):
                self.bridge.dispatch(dict(action=action))
        q.runner.attempt = Mock()
        self.bridge.dispatch({"action":"queue_pause"})
        q.step()
        q.runner.attempt.assert_not_called()
        self.bridge.dispatch({"action":"queue_resume"})
        q.step()
        q.step()
        q.runner.attempt.assert_called_once()
        task, done = q.runner.attempt.call_args.args
        self.assertEqual(task["court"], a.client.court)
        self.assertIs(task["daily_limit"], a.daily_limit())
        done("unknown", "需核对")
        self.assertTrue(q.snapshot()["paused"])
        self.bridge.dispatch({"action":"queue_stop"})
        self.assertFalse(q.occupied)
        self.api.add_order.assert_not_called()

    def test_failure_dispatches_backup_without_waiting_for_tick(self):
        q = self.prepare(backup=True)
        q.runner.attempt = Mock()
        self.bridge.dispatch({"action":"queue_start"})
        q.step()
        task, done = q.runner.attempt.call_args.args
        self.assertFalse(task["fallback"])
        done("failed", "已满")
        self.assertEqual(q.runner.attempt.call_count, 2)
        backup, done = q.runner.attempt.call_args.args
        self.assertTrue(backup["fallback"])
        done("failed", "已满")
        q.step()
        self.assertEqual(q.runner.attempt.call_count, 2)
        self.assertFalse(q.engine.running)

    def test_offline_and_account_isolation(self):
        q = self.prepare()
        q.offline = True
        with self.assertRaises(ValueError):
            self.bridge.dispatch({"action":"queue_start"})
        self.b.account = "stranger"
        self.assertEqual(q.snapshot()["tasks"], [])

    def test_preopening_retries_reuse_validation_and_succeed_when_slots_open(self):
        from dataclasses import replace
        from datetime import datetime
        from orders import OrderSnapshot
        from policies import BEIJING

        q = self.prepare()
        a = self.app
        a.features.notify_success = Mock()
        a.solver.solve.return_value = "ABCD"
        self.api.choose_verify.return_value = {"status": 1}
        self.api.get_captcha.return_value = b"GIF89afake"
        self.api.add_order.return_value = {"status": 1, "data": {"order_id": "321"}}
        task = q.engine.snapshot()["tasks"][0]
        target_day = task["date"]
        start = datetime.fromisoformat(target_day).replace(hour=6, minute=59, tzinfo=BEIJING) - timedelta(days=1)
        self.bridge.dispatch(dict(action="queue_save", tasks=[dict(task, time="06:59", advance=1)]))
        self.bridge.dispatch({"action": "queue_start"})

        empty_group = replace(self.api.get_intervals.return_value.time_slot_list[0],
                              date=target_day,
                              slots=[replace(s, column_id=self.b.court["area_id"], date=target_day,
                                             status="closed", selected=0, max_count=1)
                                     for s in self.api.get_intervals.return_value.time_slot_list[0].slots[:1]])
        open_group = replace(self.api.get_intervals.return_value.time_slot_list[0],
                             date=target_day,
                             slots=[replace(s, column_id=self.b.court["area_id"], date=target_day,
                                            status="available", selected=0, max_count=1, select_type=1)
                                    for s in self.api.get_intervals.return_value.time_slot_list[0].slots[:1]])
        empty_resp = replace(self.api.get_intervals.return_value, venue_id=int(self.b.court["venue_id"]), time_slot_list=[empty_group])
        open_resp = replace(self.api.get_intervals.return_value, venue_id=int(self.b.court["venue_id"]), time_slot_list=[open_group])

        clock = [start]
        with patch("queue_runtime.now", side_effect=lambda: clock[0]), \
             patch("queue_runner.now", side_effect=lambda: clock[0]), \
             patch("identity.IdentityManager.validate", return_value=Mock(state="valid")) as validate_id, \
             patch("orders.fetch_orders", return_value=OrderSnapshot((), True, 1)) as fetch:
            self.api.get_intervals.return_value = empty_resp
            q.step()
            self.assertEqual(q.snapshot()["tasks"][0]["status"], "retry")
            self.assertEqual(validate_id.call_count, 1)
            self.assertEqual(fetch.call_count, 1)
            # Retry 5 seconds later before opening: reuses validation cleanly.
            clock[0] = start + timedelta(seconds=5)
            q.step()
            self.assertEqual(q.snapshot()["tasks"][0]["status"], "retry")
            self.assertEqual(validate_id.call_count, 1)
            self.assertEqual(fetch.call_count, 1)
            # At 07:00:00 slots open -> books immediately without another full sync.
            clock[0] = start + timedelta(minutes=1)
            self.api.get_intervals.return_value = open_resp
            q.step()
            self.assertEqual(q.snapshot()["tasks"][0]["status"], "success")
            self.assertEqual(validate_id.call_count, 1)
            self.assertEqual(self.api.add_order.call_count, 1)

    def test_queue_pauses_order_display_preflights_at_60s_and_keeps_session_alive(self):
        from dataclasses import replace
        from datetime import datetime
        from orders import OrderSnapshot
        from policies import BEIJING

        q = self.prepare()
        a = self.app
        a.features.notify_success = Mock()
        a.solver.solve.return_value = "ABCD"
        self.api.choose_verify.return_value = {"status": 1}
        self.api.get_captcha.return_value = b"GIF89afake"
        self.api.add_order.return_value = {"status": 1, "data": {"order_id": "654"}}
        task = q.engine.snapshot()["tasks"][0]
        target_day = task["date"]
        start = datetime.fromisoformat(target_day).replace(hour=7, minute=0, tzinfo=BEIJING) - timedelta(days=1)
        self.bridge.dispatch(dict(action="queue_save", tasks=[dict(task, time="07:00", advance=1)]))
        self.assertEqual(a.features.orders_priority_reason(), "")
        self.bridge.dispatch({"action": "queue_start"})
        self.assertIn("多任务", a.features.orders_priority_reason())

        open_group = replace(self.api.get_intervals.return_value.time_slot_list[0],
                             date=target_day,
                             slots=[replace(s, column_id=self.b.court["area_id"], date=target_day,
                                            status="available", selected=0, max_count=1, select_type=1)
                                    for s in self.api.get_intervals.return_value.time_slot_list[0].slots[:1]])
        self.api.get_intervals.return_value = replace(self.api.get_intervals.return_value,
                                                      venue_id=int(self.b.court["venue_id"]),
                                                      time_slot_list=[open_group])

        clock = [start - timedelta(hours=2)]
        with patch("queue_runtime.now", side_effect=lambda: clock[0]), \
             patch("queue_runner.now", side_effect=lambda: clock[0]), \
             patch("identity.IdentityManager.validate", return_value=Mock(state="valid")) as validate_id, \
             patch("orders.fetch_orders", return_value=OrderSnapshot((), True, 1)) as fetch:
            # Overnight waiting: keepalive fires once after 600s without calling fetch_orders.
            q._last_keepalive -= 601
            q.step()
            self.assertEqual(validate_id.call_count, 1)
            self.assertEqual(fetch.call_count, 0)
            # 30s before 07:00: preflight runs once for target_day.
            clock[0] = start - timedelta(seconds=30)
            q.step()
            self.assertEqual(validate_id.call_count, 2)
            self.assertEqual(fetch.call_count, 1)
            # Repeating step before 07:00 does not repeat preflight.
            q.step()
            self.assertEqual(validate_id.call_count, 2)
            self.assertEqual(fetch.call_count, 1)
            # At 07:00:00 sharp, task executes immediately reusing preflight validation.
            clock[0] = start
            q.step()
            self.assertEqual(q.snapshot()["tasks"][0]["status"], "success")
            self.assertEqual(validate_id.call_count, 2)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(self.api.add_order.call_count, 1)
