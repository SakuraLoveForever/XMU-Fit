"""Real queue worker, Booking guards and SQLite; no school traffic."""
from dataclasses import replace
from datetime import timedelta
import threading
import unittest
from unittest.mock import Mock, patch

from orders import OrderSnapshot
from policies import now
from queue_runner import QueueRunner
import test_sports_desk as fixture


class QueueRunnerTests(unittest.TestCase):
    tearDown = fixture.SportsDeskTests.tearDown

    def setUp(self):
        fixture.SportsDeskTests.setUp(self)
        self.runner = QueueRunner(self.app)
        self.app.features.notify_success = Mock()
        self.app.solver.solve.return_value = "ABCD"
        self.task = dict(id="first", date=self.day, times=[self.tm], priority="latest",
                         court=dict(self.b.court, stadium_id="9", venue_id="8", category_id="3",
                                    area_id="23", user_range="[23,24]", badminton_mode="time",
                                    project_name="羽毛球", stadium_name="思明风雨球馆"))
        self.api.choose_verify.return_value = {"status": 1}
        self.api.get_captcha.return_value = b"GIF89afake"
        self.api.add_order.return_value = {"status": 1, "data": {"order_id": "123"}}
        self.identity = self.enterContext(patch("identity.IdentityManager.validate", return_value=Mock(state="valid")))
        self.orders = self.enterContext(patch("orders.fetch_orders", return_value=OrderSnapshot((), True, 1)))

    def attempt(self, expected):
        done = Mock()
        self.runner.attempt(self.task, done)
        self.assertFalse(self.runner.busy)
        done.assert_called_once()
        status, message = done.call_args.args
        self.assertEqual(status, expected, message)
        return message

    def test_queue_registers_only_confirmed_test_order_for_task_court(self):
        self.app.set_test_mode(True, 6)
        self.api.my_subscribe.return_value = dict(status=1, data=[])
        self.attempt("success")
        state = self.app.test_cancellations.snapshot(self.b.account)
        self.assertEqual(state["pending"], 1)
        entry, = self.app.test_cancellations._rows(self.b.account)
        self.assertEqual((entry["stadium_id"],entry["venue_id"],entry["order_id"],entry["minutes"]), ("9","8","123",6))
        self.assertEqual(entry["old_ids"], [])

    def test_isolated_court_and_lobby(self):
        court, slots = self.b.court, self.app.slots
        self.b._court_rotation["lobby"] = 4
        self.b._prepared = "lobby"
        self.attempt("success")
        self.identity.assert_called_once()
        self.orders.assert_called_once()
        self.assertIs(self.b.court, court)
        self.assertEqual(self.b._court_rotation, {"lobby": 4})
        self.assertEqual(self.b._prepared, "lobby")
        self.assertIs(self.app.slots, slots)
        self.assertFalse(self.app.completed_dates)
        sent = self.api.add_order.call_args.kwargs
        self.assertEqual((sent["stadium_id"], sent["venue_id"], sent["area_id"]), (9, 8, "23"))
        self.app.features.notify_success.assert_called_once()

    def test_cross_campus_official_limit_and_opt_out(self):
        other = replace(self.row, stadium_id="99", venue_id="98", time="12:00-13:00")
        self.orders.return_value = OrderSnapshot((other,), True, 1)
        self.assertIn("已有官方预约", self.attempt("success"))
        self.api.add_order.assert_not_called()
        self.app.features.notify_success.assert_not_called()
        self.app.settings["daily_limits"] = {"3": False}
        self.attempt("success")
        self.attempt("success")
        self.api.add_order.assert_called_once()

    def test_saved_limit_is_independent_of_current_lobby(self):
        other = replace(self.row, stadium_id="99", venue_id="98", time="12:00-13:00")
        self.orders.return_value = OrderSnapshot((other,), True, 1)
        self.app.settings["daily_limits"] = {"3": False}
        self.task["daily_limit"] = True
        self.assertIn("已有官方预约", self.attempt("success"))
        self.api.add_order.assert_not_called()
        self.app.settings["daily_limits"]["3"] = True
        self.task["daily_limit"] = False
        self.attempt("success")
        self.api.add_order.assert_called_once()

    def test_incomplete_official_snapshot_and_expired_session(self):
        self.orders.return_value = OrderSnapshot((), False, 1)
        self.attempt("retry")
        self.identity.return_value = Mock(state="invalid", label="登录无效")
        self.attempt("failed")
        self.api.get_intervals.assert_not_called()

    def test_unknown_stops_even_when_daily_limit_disabled(self):
        self.app.settings["daily_limits"] = {"3": False}
        self.api.add_order.return_value = {"outcome_unknown": True, "status": 0}
        self.attempt("unknown")
        self.task["times"] = ["12:00-13:00"]
        self.attempt("unknown")
        self.api.add_order.assert_called_once()
        self.app.features.notify_success.assert_not_called()

    def test_badminton_rotation_after_explicit_rejection(self):
        group = self.api.get_intervals.return_value.time_slot_list[0]
        group.slots[1].price = 0
        self.api.add_order.side_effect = [{"status": 0, "info": "已满"}, {"status": 1}]
        self.attempt("success")
        self.assertEqual([c.kwargs["area_id"] for c in self.api.add_order.call_args_list], ["23", "24"])

    def test_fixed_court_any_time_priority_and_no_other_dates(self):
        self.task.update(times=[], any_time=True, priority="earliest")
        self.task["court"]["badminton_mode"] = "court"
        groups = self.api.get_intervals.return_value.time_slot_list
        early = replace(groups[0], time_range="09:00-10:00")
        groups.append(early)
        self.task["date"] = "2099-01-02"
        self.attempt("retry")
        self.task["date"] = self.day
        self.attempt("success")
        self.assertEqual(self.api.add_order.call_args.kwargs["interval_time"], early.time_range)

    def test_deadline_during_final_recheck(self):
        clock = now()
        self.task["deadline"] = (clock + timedelta(minutes=1)).replace(tzinfo=None).isoformat()
        with patch("queue_runner.now", return_value=clock) as current:
            def solve(image):
                current.return_value = clock + timedelta(minutes=1)
                return "ABCD"
            self.app.solver.solve.side_effect = solve
            self.attempt("retry")
        self.api.add_order.assert_not_called()
        self.app.solver.solve.side_effect = None
        self.attempt("success")

    def test_stop_during_solver_and_late_success(self):
        self.app.solver.solve.side_effect = lambda image: self.runner.stop() or "ABCD"
        self.attempt("retry")
        self.api.add_order.assert_not_called()
        self.app.solver.solve.side_effect = None
        self.api.add_order.side_effect = lambda **kwargs: self.runner.stop() or {"status": 1}
        self.attempt("success")
        self.app.features.notify_success.assert_called_once()

    def test_refused_work_and_owner_change_before_submit(self):
        with patch.object(self.app, "work", return_value=False):
            self.attempt("retry")
        self.identity.assert_not_called()

        def switch_owner(image):
            self.app.client = None
            return "ABCD"

        self.app.solver.solve.side_effect = switch_owner
        self.attempt("retry")
        self.api.add_order.assert_not_called()

    def test_async_busy_until_main_thread_callback(self):
        del self.app.work  # use App.work instead of the synchronous test fixture
        done = Mock()
        threads = []
        self.app.solver.solve.side_effect = lambda image: threads.append(threading.get_ident()) or "ABCD"
        self.runner.attempt(self.task, done)
        self.assertTrue(self.runner.busy)
        with self.assertRaises(RuntimeError):
            self.runner.attempt(self.task, done)
        callback, result, error, lane = self.app.events.get(timeout=5)
        self.assertFalse(lane)
        done.assert_not_called()
        self.assertTrue(self.runner.busy)
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads, [threading.get_ident()])
        self.app.busy = False
        callback(result, error)
        self.assertFalse(self.runner.busy)
        self.assertEqual(done.call_args.args[0], "success")

    def test_validation_targets_task_day_and_supports_skip_validate(self):
        events = []
        done = Mock()
        with patch.object(self.app.features, "validate_client", wraps=self.app.features.validate_client) as validate:
            self.runner.attempt(self.task, done, on_validated=lambda *args: events.append(args))
            self.assertEqual(validate.call_args.kwargs["target_days"], (self.day,))
            self.assertEqual(events, [(self.b, self.day, True)])
            done.reset_mock()
            validate.reset_mock()
            self.runner.attempt(self.task, done, skip_validate=True, on_validated=lambda *args: events.append(args))
            validate.assert_not_called()
            self.assertEqual(done.call_args.args[0], "success")
            self.assertIn("已有官方预约", done.call_args.args[1])

    def test_queue_success_enqueues_feishu_notice_for_multiple_tasks(self):
        self.app.features.notifications.set(True)
        self.app.hook.set("https://open.feishu.cn/open-apis/bot/v2/hook/test-key")
        with patch.object(self.app, "send_notices") as send_notices, \
             patch.object(self.app, "save_notices") as save_notices:
            self.attempt("success")
            self.assertIsNotNone(self.app.pending)
            self.assertEqual(self.app.pending[2].notice_owner, self.b.account)
            self.assertEqual(self.app.pending[2].confirmed_id, "")
            self.assertEqual(len(self.app.notice_queue), 0)
            self.assertEqual(send_notices.call_count, 1)
            self.assertEqual(save_notices.call_count, 1)

            # Second distinct task succeeds while first notice is still pending.
            self.app.settings["daily_limits"] = {"3": False}
            self.task["times"] = ["12:00-13:00"]
            second_group = replace(self.api.get_intervals.return_value.time_slot_list[0],
                                   time_range="12:00-13:00",
                                   slots=[replace(s, interval_id="99")
                                          for s in self.api.get_intervals.return_value.time_slot_list[0].slots])
            self.api.get_intervals.return_value = replace(self.api.get_intervals.return_value,
                                                          time_slot_list=[second_group])
            self.attempt("success")
            self.assertEqual(len(self.app.notice_queue), 1)
            self.assertEqual(self.app.notice_queue[0][2].time, "12:00-13:00")
            self.assertEqual(send_notices.call_count, 2)

            # Duplicate notice for the same slot is ignored.
            self.assertFalse(self.app.enqueue_feishu_notice(self.app.pending[2], self.b.account))
            self.assertEqual(len(self.app.notice_queue), 1)

    def test_query_network_retry_keeps_validation_cache(self):
        events = []
        done = Mock()
        self.api.get_intervals.side_effect = TimeoutError("read timeout")
        # When skip_validate=True, a post-validation query timeout must NOT clear cache.
        self.runner.attempt(self.task, done, skip_validate=True, on_validated=lambda *args: events.append(args))
        self.assertEqual(done.call_args.args[0], "retry")
        self.assertEqual(events, [])

        # When validation ran in this attempt and succeeded, query timeout keeps it valid.
        done.reset_mock()
        self.runner.attempt(self.task, done, skip_validate=False, on_validated=lambda *args: events.append(args))
        self.assertEqual(done.call_args.args[0], "retry")
        self.assertEqual(events, [(self.b, self.day, True)])

        # Pre-validation network error MUST clear cache.
        events.clear()
        done.reset_mock()
        self.identity.return_value = Mock(state="network", label="网络故障，已保留凭据")
        self.runner.attempt(self.task, done, skip_validate=False, on_validated=lambda *args: events.append(args))
        self.assertEqual(done.call_args.args[0], "retry")
        self.assertEqual(events, [(self.b, self.day, False)])

    def test_warm_context_skips_same_stadium_and_refreshes_on_switch(self):
        from xdty_booking.api.endpoints import XdtyApi
        client = Mock()
        api = XdtyApi(client, uid="u1")
        client.post.return_value.json.return_value = {"status": 1, "data": {}}
        api.warm_context(16)
        api.warm_context(16)
        self.assertEqual(client.post.call_count, 1)
        api.warm_context(13)
        self.assertEqual(client.post.call_count, 2)
        api.warm_context(13)
        self.assertEqual(client.post.call_count, 2)
        # Failed response resets warmed stadium so next call retries.
        client.post.return_value.json.return_value = {"status": 0}
        from requests import HTTPError
        with self.assertRaises(HTTPError):
            api.warm_context(16)
        self.assertEqual(client.post.call_count, 3)
        self.assertIsNone(api._warmed_stadium)
        with self.assertRaises(HTTPError):
            api.warm_context(16)
        self.assertEqual(client.post.call_count, 4)
