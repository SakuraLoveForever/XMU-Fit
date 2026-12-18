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
