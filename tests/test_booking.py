import base64
from dataclasses import replace
import hashlib
import hmac
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from booking import Booking, SafeError, Slot, CaptchaError, Cancelled, RetryLater, notify, validate_hook
import threading
from xdty_booking.core.models import IntervalResponse, SlotItem, TimeSlotGroup


HOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/example-token"
PNG = b"\x89PNG\r\n\x1a\nexample-image"


class BookingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "orders.db"
        self.b = Booking("test-session", "test-user", state_path=self.path)
        self.raw = SlotItem("67", "2026-12-18", "爱秋体育馆健身房", "id1", 0, 9, 10, "available", is_lock=1)
        self.group = TimeSlotGroup("19:30-20:00", "19:30", "20:00", "2026-12-18", "5", "周五", [self.raw])
        self.response = IntervalResponse(1, "ok", "14", [], [self.group])
        self.b.api = Mock()
        self.b.api.get_intervals.return_value = self.response
        self.b.api.choose_verify.return_value = {"status": 1}
        self.b.api.get_captcha.return_value = PNG
        self.b.api.add_order.return_value = {"status": 1}
        self.slot = self.b.query()[0]

    def test_live_mapping_and_full_or_course_locked(self):
        self.assertEqual(self.slot.key, ("2026-12-18", "19:30-20:00", "id1", "67"))
        self.assertEqual(self.slot.remaining, 1)  # available is_lock=1 is actual server behavior
        self.raw.selected = 10
        self.assertEqual(self.b.query()[0].remaining, 0)
        self.raw.selected = 0
        self.raw.select_type = 0
        self.assertEqual(self.b.query()[0].remaining, 0)

    def test_wrong_venue_and_auth_failure(self):
        self.response.venue_id = "6"
        with self.assertRaises(SafeError):
            self.b.query()
        self.response.status = 0
        with self.assertRaises(SafeError):
            self.b.query()

    def test_no_fallback_or_other_area(self):
        self.group.time_range = "19:30-21:00"
        with self.assertRaises(SafeError):
            self.b.prepare(self.slot)
        self.b.api.add_order.assert_not_called()
        self.raw.column_id = "68"
        self.assertEqual(self.b.query(), [])

    def test_bad_dates_or_duplicate_are_rejected(self):
        self.group.date = self.raw.date = "20261218"
        with self.assertRaises(SafeError):
            self.b.query()
        self.group.date = self.raw.date = "2026-12-18"
        self.group.slots.append(self.raw)
        with self.assertRaises(SafeError):
            self.b.query()

    def test_paid_or_locked_slot_never_prepared(self):
        for price in [5, float("nan"), float("inf")]:
            self.raw.price = price
            with self.assertRaises(SafeError):
                self.b.prepare(self.slot)
        self.b.api.choose_verify.assert_not_called()
        self.raw.price = 0
        self.raw.status = "locked"
        with self.assertRaises(SafeError):
            self.b.prepare(self.slot)

    def test_precheck_reject_and_captcha_html(self):
        self.b.api.choose_verify.return_value = {"status": 0}
        with self.assertRaises(SafeError):
            self.b.prepare(self.slot)
        self.b.api.get_captcha.assert_not_called()
        self.b.api.choose_verify.return_value = {"status": 1}
        self.b.api.get_captcha.return_value = b"<html>login</html>"
        with self.assertRaises(SafeError):
            self.b.prepare(self.slot)
        self.b.api.add_order.assert_not_called()

    def test_submit_needs_fresh_manual_captcha(self):
        with self.assertRaises(SafeError):
            self.b.submit(self.slot, "abcd")
        self.b.prepare(self.slot)
        with self.assertRaises(SafeError):
            self.b.submit(self.slot, "")
        self.b._prepared_at -= 121
        with self.assertRaises(SafeError):
            self.b.submit(self.slot, "abcd")
        self.b.api.add_order.assert_not_called()

    def test_capacity_rechecked_after_captcha(self):
        self.b.prepare(self.slot)
        self.raw.selected = 10
        with self.assertRaises(SafeError):
            self.b.submit(self.slot, "abcd")
        self.b.api.add_order.assert_not_called()

    def test_success_exact_fields_and_durable_day_dedup(self):
        self.assertEqual(self.b.prepare(self.slot), PNG)
        self.b.submit(self.slot, "abcd")
        self.assertTrue(self.slot._confirmed)
        kwargs = self.b.api.add_order.call_args.kwargs
        self.assertEqual(kwargs["interval_time"], "19:30-20:00")
        self.assertEqual(kwargs["area_id"], "67")
        again = Booking("new-session", "test-user", state_path=self.path)
        again.api = self.b.api
        with self.assertRaises(SafeError):
            again.prepare(replace(self.slot, interval_id="another"))
        self.assertEqual(self.b.api.add_order.call_count, 1)

    def test_timeout_and_malformed_response_block_restart_retry(self):
        for result in [None, {"status": 0, "outcome_unknown": True}, {"status": 1, "duplicate": True}]:
            with self.subTest(result=result):
                with self.b._db() as db:
                    db.execute("DELETE FROM orders")
                self.b.prepare(self.slot)
                self.b.api.add_order.return_value = result
                with self.assertRaises(SafeError):
                    self.b.submit(self.slot, "abcd")
                with self.assertRaises(SafeError):
                    self.b.prepare(self.slot)
        with self.b._db() as db:
            db.execute("DELETE FROM orders")
        self.b.prepare(self.slot)
        self.b.api.add_order.side_effect = TimeoutError("sensitive-token")
        with self.assertRaises(SafeError) as ctx:
            self.b.submit(self.slot, "abcd")
        self.assertNotIn("sensitive-token", str(ctx.exception))
        again = Booking("sid2", "test-user", state_path=self.path)
        with self.assertRaises(SafeError):
            again.prepare(self.slot)

    def test_definite_failure_allows_manual_retry_no_confirmation(self):
        self.b.prepare(self.slot)
        self.b.api.add_order.return_value = {"status": 0}
        with self.assertRaises(SafeError):
            self.b.submit(self.slot, "abcd")
        self.assertFalse(self.slot._confirmed)
        self.b.prepare(self.slot)

    def test_temporarily_closed_query_waits_but_auth_failure_stops(self):
        self.response.status = 0
        for text in ["暂未开放", "系统维护", "请求频繁"]:
            self.response.info = text
            with self.assertRaises(RetryLater):
                self.b.query()
        self.response.info = "登录失效"
        with self.assertRaises(SafeError) as raised:
            self.b.query()
        self.assertNotIsInstance(raised.exception, RetryLater)

    def test_capacity_race_in_precheck_waits_without_submitting(self):
        for text in ["已满", "满员", "请求频繁", "该场次已被预约", "已被占用", "余量不足", "系统繁忙"]:
            self.b.api.choose_verify.return_value = {"status": 0, "info": text}
            with self.assertRaises(RetryLater):
                self.b.prepare(self.slot)
        self.b.api.choose_verify.return_value = {"status": 0, "info": "每个账号每天最多只能预约1个时段(2026-12-19)"}
        with self.assertRaises(SafeError) as raised:
            self.b.prepare(self.slot)
        self.assertNotIsInstance(raised.exception, RetryLater)
        self.b.api.get_captcha.assert_not_called()
        self.b.api.add_order.assert_not_called()

    def test_stop_after_journal_before_http_clears_unsent_order(self):
        self.b.prepare(self.slot)
        event = Mock()
        event.is_set.side_effect = [False, True]
        with self.assertRaises(Cancelled):
            self.b.submit(self.slot, "abcd", cancel_event=event)
        self.b.api.add_order.assert_not_called()
        with self.b._db() as db:
            self.assertEqual(db.execute("SELECT * FROM orders").fetchall(), [])

    def test_automatic_ocr_then_exact_submit(self):
        solver = Mock()
        solver.solve.return_value = "a2cd"
        self.b.auto_book(self.slot, solver, threading.Event())
        self.assertTrue(self.slot._confirmed)
        solver.solve.assert_called_once_with(PNG)
        self.assertEqual(self.b.api.add_order.call_args.kwargs["captcha"], "a2cd")

    def test_automatic_ocr_errors_never_submit_placeholder(self):
        solver = Mock()
        solver.solve.side_effect = ["", "long-code", CaptchaError("bad")]
        event = Mock()
        event.is_set.return_value = False
        event.wait.return_value = False
        with self.assertRaises(CaptchaError):
            self.b.auto_book(self.slot, solver, event)
        self.assertEqual(self.b.api.get_captcha.call_count, 3)
        self.b.api.add_order.assert_not_called()

    def test_explicit_captcha_rejection_gets_fresh_image(self):
        solver = Mock()
        solver.solve.side_effect = ["abcd", "xyzt"]
        self.b.api.add_order.side_effect = [{"status": 0, "info": "验证码错误"}, {"status": 1}]
        event = Mock()
        event.is_set.return_value = False
        event.wait.return_value = False
        self.b.auto_book(self.slot, solver, event)
        self.assertEqual(self.b.api.get_captcha.call_count, 2)
        self.assertEqual(self.b.api.add_order.call_count, 2)
        self.assertTrue(self.slot._confirmed)

    def test_unknown_automatic_result_never_retries(self):
        solver = Mock()
        solver.solve.return_value = "abcd"
        self.b.api.add_order.side_effect = TimeoutError()
        with self.assertRaises(SafeError):
            self.b.auto_book(self.slot, solver, threading.Event())
        self.assertEqual(self.b.api.add_order.call_count, 1)
        with self.assertRaises(SafeError):
            self.b.prepare(self.slot)

    def test_stop_during_recognition_prevents_submit(self):
        event = threading.Event()
        solver = Mock()
        def solve(image):
            event.set()
            return "abcd"
        solver.solve.side_effect = solve
        with self.assertRaises(Cancelled):
            self.b.auto_book(self.slot, solver, event)
        self.b.api.add_order.assert_not_called()

    def test_capacity_after_recognition_waits_next_poll(self):
        solver = Mock()
        def solve(image):
            self.raw.selected = self.raw.max_count
            return "abcd"
        solver.solve.side_effect = solve
        with self.assertRaises(RetryLater):
            self.b.auto_book(self.slot, solver, threading.Event())
        self.b.api.add_order.assert_not_called()

    def test_webhook_validation_and_success_only(self):
        validate_hook(HOOK)
        for bad in ["http://open.feishu.cn/open-apis/bot/v2/hook/x", HOOK + "?secret=x",
                    HOOK + "#x", HOOK.replace("open.feishu.cn", "evil.com"),
                    HOOK.replace("open.feishu.cn", "open.feishu.cn@evil.com")]:
            with self.assertRaises(SafeError):
                validate_hook(bad)
        with patch("booking.requests.Session") as session:
            with self.assertRaises(SafeError):
                notify(HOOK, "", self.slot)
            session.assert_not_called()

    def test_webhook_signature_and_rejected_delivery(self):
        self.b.prepare(self.slot)
        self.b.submit(self.slot, "abcd")
        with patch("booking.requests.Session") as factory, patch("booking.time.time", return_value=123):
            session = factory.return_value.__enter__.return_value
            response = session.post.return_value
            response.json.return_value = {"code": 0}
            notify(HOOK, "secret", self.slot)
            kwargs = session.post.call_args.kwargs
            self.assertFalse(kwargs["allow_redirects"])
            self.assertEqual(kwargs["json"]["sign"], base64.b64encode(hmac.new(b"123\nsecret", b"", hashlib.sha256).digest()).decode())
            self.assertIn(self.slot.time, kwargs["json"]["content"]["text"])
            response.json.return_value = {"code": 19021}
            with self.assertRaises(SafeError):
                notify(HOOK, "secret", self.slot)

    def test_fast_path_skips_redundant_get_interval_and_uses_short_retry(self):
        solver = Mock()
        solver.solve.side_effect = ["?", "xyzt"]
        event = Mock()
        event.is_set.return_value = False
        event.wait.return_value = False
        self.b.api.get_intervals.reset_mock()
        with self.b.fast_path():
            self.b.auto_book(self.slot, solver, event)
        self.b.api.get_intervals.assert_not_called()
        event.wait.assert_called_once_with(0.12)
        self.assertEqual(self.b.api.add_order.call_count, 1)
        self.assertTrue(self.slot._confirmed)

    def test_fast_path_still_blocks_paid_or_full_slot_locally(self):
        with self.b.fast_path():
            with self.assertRaises(RetryLater):
                self.b.prepare(replace(self.slot, remaining=0))
            with self.assertRaises(SafeError):
                self.b.prepare(replace(self.slot, price=5))
        self.b.api.choose_verify.assert_not_called()
        self.b.api.add_order.assert_not_called()

    def test_fast_submit_reuses_prevalidation_after_slow_captcha(self):
        with self.b.fast_path():
            self.b.prepare(self.slot)
            self.b._query_at -= 6
            self.b.api.get_intervals.reset_mock()
            self.b.api.get_intervals.side_effect = AssertionError('redundant query')
            self.b.submit(self.slot, 'abcd')
        self.b.api.get_intervals.assert_not_called()
        self.b.api.add_order.assert_called_once()

    def test_fast_prepare_refreshes_an_old_query_before_prevalidation(self):
        self.b._query_at -= 6
        self.b.api.get_intervals.reset_mock()
        with self.b.fast_path():
            self.b.prepare(self.slot)
        self.b.api.get_intervals.assert_called_once()

    def test_fast_submit_rejects_changed_session_or_prevalidated_metadata(self):
        for change in ('session', 'court', 'price', 'remaining', 'area_name'):
            with self.subTest(change=change):
                with self.b.fast_path():
                    self.b.prepare(self.slot)
                    selected = self.slot
                    if change == 'session':
                        self.b.client.set_session_token('renewed-session')
                    elif change == 'court':
                        self.b.court = dict(self.b.court, stadium_name='changed')
                    else:
                        selected = replace(self.slot, **{change: {'price': 5, 'remaining': 0, 'area_name': 'changed'}[change]})
                    self.b._query_at -= 6
                    self.b.api.get_intervals.reset_mock()
                    with self.assertRaises(SafeError):
                        self.b.submit(selected, 'abcd')
                    self.b.api.get_intervals.assert_not_called()
        self.b.api.add_order.assert_not_called()

    def test_fast_submit_expiry_and_cancellation_still_block_http(self):
        with self.b.fast_path():
            self.b.prepare(self.slot)
            self.b._prepared_at -= 121
            with self.assertRaises(SafeError):
                self.b.submit(self.slot, 'abcd')
            self.b.prepare(self.slot)
            event = threading.Event()
            event.set()
            with self.assertRaises(Cancelled):
                self.b.submit(self.slot, 'abcd', cancel_event=event)
        self.b.api.add_order.assert_not_called()

    def test_fast_submit_unknown_order_is_not_repeated(self):
        self.b.api.add_order.side_effect = TimeoutError('lost response')
        solver = Mock()
        solver.solve.return_value = 'abcd'
        with self.b.fast_path():
            with self.assertRaises(SafeError):
                self.b.auto_book(self.slot, solver)
            with self.assertRaises(SafeError):
                self.b.auto_book(self.slot, solver)
        self.b.api.add_order.assert_called_once()

    def test_prevalidation_rejects_session_change_during_captcha_fetch(self):
        def captcha():
            self.b.client.set_session_token('renewed-session')
            return PNG
        self.b.api.get_captcha.side_effect = captcha
        with self.b.fast_path(), self.assertRaises(SafeError):
            self.b.prepare(self.slot)
        self.assertIsNone(self.b._prepared)
        self.b.api.add_order.assert_not_called()

    def test_warm_hot_path_swallows_nonfatal_error(self):
        self.b.api.warm_context.side_effect = RuntimeError("transient")
        self.b.warm_hot_path()
        self.b.api.warm_context.assert_called_once_with(self.b.STADIUM)


if __name__ == "__main__":
    unittest.main()
