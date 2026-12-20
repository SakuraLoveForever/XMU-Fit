"""Queue display dates and cancellation receipts with synthetic account storage."""
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
import test_queue_engine as fixture
from queue_engine import QueueEngine


class QueueReceiptStatusTests(TestCase):
    setUp = fixture.QueueTests.setUp
    save = fixture.QueueTests.save
    rows = fixture.QueueTests.rows

    def weekly(self, **changes):
        self.save(dict(mode="weekly", date="", weekdays=list(range(7)), time="06:59", advance=1, **changes))
        self.task = self.engine._sync()["tasks"][0]
        return self.task["id"]

    def record(self, day, status="success", **extra):
        data = deepcopy(self.engine._sync())
        data["results"].setdefault(day, {})[self.task["id"]] = dict(status=status, message="预约成功 · 13:00-14:00 10", **extra)
        self.engine._store(data)

    def view(self, clock):
        return self.engine.snapshot(datetime.fromisoformat(clock))["tasks"][0]

    def test_midnight_rolls_operation_day_without_recreating_task(self):
        self.weekly()
        self.record("2026-12-21")
        self.engine.message = "预约成功 · 13:00-14:00 10"
        before = deepcopy(self.engine._sync())
        self.assertEqual(self.view("2026-12-20T23:59:59")["display_date"], "2026-12-21")
        row = self.view("2026-12-21T00:00:00")
        self.assertEqual((row["display_date"], row["status"], row["message"]), ("2026-12-22", "waiting", ""))
        self.assertNotIn("预约成功", self.engine.snapshot(datetime(2026,12,21))["message"])
        self.assertEqual(self.engine._sync(), before)
        self.assertEqual(self.task["time"], "06:59")
        self.assertEqual(self.task["times"], ["08:30-10:00"])

    def test_today_history_is_neutral_without_current_order_evidence(self):
        self.weekly()
        self.record("2026-12-21")
        row = self.view("2026-12-20T18:00:00")
        self.assertEqual(row["status"], "recorded")
        self.assertIn("当前预约状态请查我的预约", row["message"])
        self.assertNotIn("receipt", row)

    def test_unresolved_and_inflight_results_remain_visible(self):
        self.weekly()
        self.record("2026-12-21", "unknown")
        self.assertEqual(self.view("2026-12-21T00:00:00")["status"], "unknown")
        self.engine.active = dict(self.task, date="2026-12-21", _planned_start="2026-12-20T23:58:00")
        self.engine._active_owner = self.engine.owner
        self.assertEqual(self.view("2026-12-21T00:01:00")["display_date"], "2026-12-21")

    def test_retry_window_spanning_midnight_is_preserved_only_if_attempted(self):
        self.weekly()
        self.task["time"] = "23:58"
        self.record("2026-12-21", "retry")
        self.assertEqual(self.view("2026-12-21T00:01:00")["display_date"], "2026-12-21")
        self.assertEqual(self.view("2026-12-21T00:03:00")["display_date"], "2026-12-22")

    def test_fallback_retry_uses_actual_window_across_midnight(self):
        first, backup = self.save(
            dict(mode="weekly", date="", weekdays=list(range(7)), time="23:58", advance=1),
            dict(mode="weekly", date="", weekdays=list(range(7)), time="23:58", advance=1, fallback=True))
        self.engine.command("queue_start", {})
        self.assertEqual(self.engine.tick(datetime(2026,12,20,23,58))["id"], first)
        self.engine.finish("failed", "明确失败", datetime(2026,12,21,0,2))
        fallback = self.engine.tick(datetime(2026,12,21,0,2))
        self.assertEqual((fallback["id"], fallback["date"]), (backup, "2026-12-21"))
        self.assertEqual(fallback["deadline"], "2026-12-21T00:07:00")
        self.engine.finish("retry", "暂无名额", datetime(2026,12,21,0,2))
        row = self.engine.snapshot(datetime(2026,12,21,0,4))["tasks"][1]
        self.assertEqual((row["status"],row["display_date"]), ("retry","2026-12-21"))
        self.assertEqual(row["display_start"],"2026-12-21T00:02:00")
        self.assertEqual(self.engine.tick(datetime(2026,12,21,0,4))["date"],"2026-12-21")
        self.engine.finish("retry", "暂无名额", datetime(2026,12,21,0,4))
        row = self.engine.snapshot(datetime(2026,12,21,0,7))["tasks"][1]
        self.assertEqual((row["status"],row["display_date"]),("waiting","2026-12-22"))

    def test_display_retry_window_honors_entry_midnight_and_monotonic_expiry(self):
        self.weekly()
        self.task["time"] = "23:58"
        self.task["advance"] = 0
        self.record("2026-12-20", "retry")
        self.assertEqual(self.view("2026-12-21T00:01:00")["display_date"],"2026-12-21")
        self.task = self.engine._sync()["tasks"][0]
        self.task["advance"] = 1
        key=(self.engine.owner,self.task["id"],"2026-12-21","2026-12-20T23:58:00")
        self.record("2026-12-21","retry")
        self.engine._window_deadlines[key]=100.
        with patch("queue_engine.time.monotonic",return_value=101.):
            self.assertEqual(self.view("2026-12-21T00:01:00")["display_date"],"2026-12-22")

    def test_skip_weekdays_and_unattempted_expired_window(self):
        self.weekly()
        self.task["skip"] = ["2026-12-22"]
        self.assertEqual(self.view("2026-12-21T00:00:00")["display_date"], "2026-12-23")
        self.task["weekdays"] = [4]
        self.assertEqual(self.view("2026-12-21T00:00:00")["display_date"], "2026-12-25")
        self.task["weekdays"] = list(range(7))
        self.task["skip"] = []
        self.assertEqual(self.view("2026-12-21T07:06:00")["display_date"], "2026-12-23")

    def test_precise_cancellation_changes_display_without_rearming(self):
        self.weekly()
        receipt = dict(order=self.engine.receipt_key("order-fixture"), time="13:00-14:00", stadium="13", venue="11", area="10")
        self.record("2026-12-21", receipt=receipt)
        row = NS(order_id="order-fixture", date="2026-12-21", time="13:00-14:00", stadium_id="13", venue_id="11", area_id="10")
        self.assertFalse(self.engine.cancel_receipt("other-account", row))
        self.assertFalse(self.engine.cancel_receipt("A", NS(**dict(vars(row), order_id="different"))))
        self.assertTrue(self.engine.cancel_receipt("A", row))
        self.assertEqual(self.view("2026-12-20T12:00:00")["status"], "cancelled")
        self.assertTrue(self.engine._sync()["results"]["2026-12-21"][self.task["id"]]["status"] == "success")
        self.assertFalse(self.engine.cancel_receipt("A", row))
        self.engine.running = True
        self.assertIsNone(self.engine.tick(datetime(2026,12,20,6,59)))
        self.assertNotIn("order-fixture", repr(self.engine.snapshot(datetime(2026,12,20,12))))

    def test_old_success_without_receipt_is_not_guessed_cancelled(self):
        self.weekly()
        self.record("2026-12-21")
        row=NS(order_id="anything", date="2026-12-21", time="13:00-14:00", stadium_id="13", venue_id="11", area_id="10")
        self.assertFalse(self.engine.cancel_receipt("A", row))
        self.assertEqual(self.view("2026-12-20T12:00:00")["status"], "recorded")

    def test_qualification_message_not_hidden_when_next_day_waits(self):
        self.weekly()
        self.record("2026-12-21")
        self.engine.message="首选场馆资格需要处理，请在官方小程序核对"
        self.assertEqual(self.engine.snapshot(datetime(2026,12,21))["message"], self.engine.message)


class ReceiptRunnerTests(TestCase):
    def test_real_success_has_hashed_receipt_and_retry_clears_it(self):
        import test_queue_runner as fixture
        case=fixture.QueueRunnerTests("test_isolated_court_and_lobby")
        case.setUp()
        try:
            done=Mock()
            case.runner.attempt(case.task,done)
            self.assertEqual(done.call_args.args[0],"success")
            receipt=case.runner.receipt
            self.assertEqual(receipt["order"],QueueEngine.receipt_key("123"))
            self.assertEqual((receipt["stadium"],receipt["venue"],receipt["area"]),("9","8","23"))
            self.assertNotIn("123",str(receipt["order"]))
            case.runner.attempt(case.task,Mock())
            self.assertIsNone(case.runner.receipt)
        finally:
            case.tearDown()
            case.doCleanups()

    def test_confirmed_cancel_reaches_queue_without_extra_requests(self):
        import test_sports_desk as fixture
        case=fixture.SportsDeskTests("test_exact_cancel_and_recheck_before_removing_selection")
        case.setUp()
        try:
            engine=Mock()
            case.app.booking_queue=NS(engine=engine)
            case.test_exact_cancel_and_recheck_before_removing_selection()
            engine.cancel_receipt.assert_called_once_with(case.b.account,case.row)
        finally:
            case.tearDown()
            case.doCleanups()

    def test_official_reconciliation_only_updates_complete_unconflicted_cancellations(self):
        import test_sports_desk as fixture
        from desktop_features import DesktopFeatures
        from orders import OrderSnapshot, ReconcileResult
        from dataclasses import replace
        case=fixture.SportsDeskTests("test_template_times_without_applying_court")
        case.setUp()
        try:
            engine=Mock()
            case.app.booking_queue=NS(engine=engine)
            cancelled=replace(case.row,state="cancelled")
            f=case.app.features
            for complete,omitted,rows in [(False,False,(cancelled,)),(True,True,(cancelled,)),(True,False,(cancelled,case.row))]:
                f.apply_reconciliation(ReconcileResult(OrderSnapshot(rows,complete,1,history_omitted=omitted)))
                engine.cancel_receipt.assert_not_called()
            f.apply_reconciliation(ReconcileResult(OrderSnapshot((cancelled,),True,1)))
            engine.cancel_receipt.assert_called_once_with(case.b.account,cancelled)
            engine.cancel_receipt.side_effect=OSError("isolated persistence error")
            f.apply_reconciliation(ReconcileResult(OrderSnapshot((cancelled,),True,1)))
        finally:
            case.tearDown()
            case.doCleanups()
