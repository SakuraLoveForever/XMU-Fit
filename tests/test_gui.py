import auth
"""离线界面验收，使用隐藏的真实 Tk 窗口和模拟 HTTP 后端。"""
from datetime import datetime, timedelta, timezone
import importlib.machinery
import importlib.util
from pathlib import Path
import unittest
import tempfile
import gc
import os
import _tkinter
from unittest.mock import Mock, patch

loader = importlib.machinery.SourceFileLoader("fitness_gui", str(Path(__file__).resolve().parents[1]/"backend"/"app.pyw"))
spec = importlib.util.spec_from_loader(loader.name, loader)
gui = importlib.util.module_from_spec(spec)
loader.exec_module(gui)


def slot(time=gui.DEFAULT_TIME, date="2026-12-18", remaining=3):
    return gui.Slot(date, time, remaining, "42", "67", "健身房", "5", "周五", 0)


def pump_background_event(app):
    """Deliver one timer/idle callback without entering native window events."""
    return app.tk.dooneevent(_tkinter.TIMER_EVENTS|_tkinter.IDLE_EVENTS|_tkinter.DONT_WAIT)


def destroy_window(app):
    if hasattr(app,"features"):app.features.close()
    # 映射窗口后的 update 会运行全局 Tk 事件队列，销毁测试窗口前取消其回调。
    for timer in app.tk.call("after", "info"):
        app.after_cancel(timer)
    app.destroy()


class SelectionTests(unittest.TestCase):
    def test_default_is_only_requested_time(self):
        self.assertEqual(gui.Selection().times, {"19:30-21:00"})

    def test_exact_date_time_and_capacity(self):
        target = slot()
        self.assertIs(gui.Selection().candidate([slot(date="2026-12-17"), slot(remaining=0), target], target.date), target)

    def test_no_nearest_fallback(self):
        self.assertIsNone(gui.Selection().candidate([slot("19:00-20:00"), slot("19:30-20:00")], "2026-12-18"))

    def test_empty_selection_stays_empty(self):
        self.assertIsNone(gui.Selection([]).candidate([slot()], "2026-12-18"))

    def test_latest_default_and_earliest_ignore_interface_order(self):
        early, middle, late = slot("10:30-12:00"), slot("16:30-18:00"), slot("19:30-21:00")
        times = {early.time, middle.time, late.time}
        for slots in ([middle, late, early], [late, early, middle], [early, middle, late]):
            self.assertIs(gui.Selection(times).candidate(slots, early.date), late)
            self.assertIs(gui.Selection(times, "earliest").candidate(slots, early.date), early)

    def test_priority_filters_unchecked_full_and_other_date(self):
        allowed = [slot("16:30-18:00"), slot("19:30-21:00")]
        unchecked = slot("22:00-23:00")
        full = slot("21:00-22:00", remaining=0)
        other_day = slot("23:00-23:30", date="2026-12-19")
        times = {s.time for s in allowed + [full, other_day]}
        values = [unchecked, full, other_day] + allowed
        self.assertIs(gui.Selection(times).candidate(values, allowed[0].date), allowed[1])
        self.assertIs(gui.Selection(times, "earliest").candidate(values, allowed[0].date), allowed[0])

    def test_same_start_compares_end_time_and_single_candidate_stays_same(self):
        shorter, longer = slot("19:30-20:00"), slot("19:30-21:00")
        times = {shorter.time, longer.time}
        self.assertIs(gui.Selection(times).candidate([shorter, longer], shorter.date), longer)
        self.assertIs(gui.Selection(times, "earliest").candidate([longer, shorter], shorter.date), shorter)
        for priority in ("latest", "earliest"):
            self.assertIs(gui.Selection(times, priority).candidate([shorter], shorter.date), shorter)


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.task_temp = tempfile.TemporaryDirectory()
        self.task_env = patch.dict(os.environ,{"LOCALAPPDATA":self.task_temp.name})
        self.task_env.start()
        self.task_auth=patch.object(auth,"ROOT",Path(self.task_temp.name)/"private")
        self.task_auth.start()
        self.loaded = patch.object(gui, "load", return_value={})
        self.saved = patch.object(gui, "save")
        self.loaded.start()
        self.saved.start()
        self.app = gui.App()
        self.app.withdraw()
        self.app.update_idletasks()
        # Keep non-opening tests deterministic before 07:00 Beijing time.
        self.default_clock = patch.object(
            self.app.features,
            "current_time",
            return_value=datetime.now(timezone(timedelta(hours=8))).replace(hour=8, minute=0, second=0, microsecond=0),
        )
        self.default_clock.start()
        self.app.both_days.set(False)
        self.app.client = Mock()
        self.app.solver = Mock()
        self.app.slots = [slot()]
        self.app.date.set("2026-12-18")
        self.app.target_date = "2026-12-18"
        self.app.hook.set("https://open.feishu.cn/open-apis/bot/v2/hook/test-placeholder")

    def tearDown(self):
        self.default_clock.stop()
        destroy_window(self.app)
        self.loaded.stop()
        self.saved.stop()
        self.task_auth.stop()
        self.task_env.stop()
        self.task_temp.cleanup()
        self.app=None
        gc.collect()

    def sync_worker(self):
        def work(fn, done):
            try:
                result, error = fn(), None
            except Exception as exc:
                result, error = None, exc
            done(result, error)
            return True
        self.app.work = work

    def test_priority_persists_and_run_uses_start_snapshot(self):
        self.sync_worker()
        self.app.priority_var.set("较早优先")
        early, late = slot("10:30-12:00"), slot("19:30-21:00")
        self.app.selection.times = {early.time, late.time}
        self.app.client.query.return_value = []
        with patch.object(gui, "save") as saved, patch.object(self.app, "after", return_value="test_timer"):
            self.app.start()
        self.assertEqual([c.args[1] for c in saved.call_args_list if c.args[0]=="settings"][-1]["priority"], "earliest")
        self.assertEqual(str(self.app.priority_box.cget("state")), "disabled")
        self.app.priority_var.set("较晚优先")
        self.app.client.query.return_value = [late, early]
        with patch.object(self.app, "automatic") as automatic:
            self.app.poll()
        self.assertIs(automatic.call_args.args[0], early)
        self.app.timer = None
        self.app.stop()
        self.assertEqual(str(self.app.priority_box.cget("state")), "readonly")

    def test_default_latest_selects_late_candidate_in_gui_and_logs_strategy(self):
        self.sync_worker()
        self.assertEqual(self.app.priority_var.get(), "较晚优先")
        early, late = slot("10:30-12:00"), slot("19:30-21:00")
        self.app.selection.times = {early.time, late.time}
        self.app.client.query.return_value = [late, early]
        with patch.object(gui, "notify"), patch.object(gui, "logger") as logger:
            self.app.start()
        self.assertIs(self.app.client.auto_book.call_args.args[0], late)
        strategies = [call for call in logger.info.call_args_list if "priority=%s" in call.args[0]]
        self.assertEqual(len(strategies), 2)
        self.assertTrue(all(call.args[-1] == "latest" for call in strategies))

    def test_default_interval_and_saved_configuration(self):
        self.assertEqual(self.app.poll_seconds_var.get(), "10")
        self.app.poll_seconds_var.set("17")
        with patch.object(gui, "save") as saved:
            self.app.persist()
        settings_calls=[c for c in saved.call_args_list if c.args[0]=="settings"]
        self.assertEqual(len(settings_calls),1)
        self.assertEqual(settings_calls[0].args[1]["poll_seconds"],17)

    def test_invalid_intervals_block_start_without_worker_or_saving(self):
        for value in ["", "0", "-1", "1.5", "ten", "1e2", "１２"]:
            with self.subTest(value=value), patch.object(self.app, "work") as work, patch.object(gui, "save") as saved:
                self.app.poll_seconds_var.set(value)
                self.app.start()
                self.assertFalse(self.app.monitoring)
                self.assertIn("大于 0 的整数秒", self.app.status.get())
                work.assert_not_called()
                saved.assert_not_called()

    def test_custom_interval_is_fixed_for_run_and_editable_after_stop(self):
        self.sync_worker()
        self.app.poll_seconds_var.set("17")
        self.app.client.query.return_value = [slot(remaining=0)]
        with patch.object(self.app, "after", return_value="test_timer") as timer:
            self.app.start()
        timer.assert_called_once_with(17000, self.app.poll)
        self.assertIn("17 秒", self.app.status.get())
        self.assertEqual(str(self.app.poll_seconds_entry.cget("state")), "disabled")
        self.app.poll_seconds_var.set("99")  # 即使程序改动输入值，本轮使用启动快照。
        with patch.object(self.app, "after", return_value="test_timer") as timer:
            self.app.later(gui.RetryLater("网络异常"))
        timer.assert_called_once_with(17000, self.app.poll)
        self.assertIn("17 秒", self.app.status.get())
        self.app.timer = None
        self.app.stop()
        self.assertEqual(str(self.app.poll_seconds_entry.cget("state")), "normal")

    def test_custom_interval_applies_to_ocr_failure_without_changing_notice_backoff(self):
        self.sync_worker()
        self.app.poll_seconds_var.set("23")
        self.app.client.query.return_value = [slot()]
        self.app.client.auto_book.side_effect = gui.RetryLater("验证码未成功")
        with patch.object(self.app, "after", return_value="test_timer") as timer:
            self.app.start()
        timer.assert_called_once_with(23000, self.app.poll)
        self.assertIn("23 秒", self.app.status.get())
        self.app.timer = None

    def test_hidden_real_window_sizes_and_keyboard_focus(self):
        self.app.render()
        self.assertEqual(self.app.minsize(), (660, 620))
        self.assertEqual(len(self.app.slot_frame.winfo_children()), 1)
        self.assertIn("剩余 3", self.app.slot_frame.winfo_children()[0].cget("text"))
        self.assertEqual(str(self.app.date_box.cget("state")), "readonly")
        self.assertTrue(self.app.start_button.cget("takefocus") in ("", "ttk::takefocus"))

    def test_missing_default_is_visible_and_kept(self):
        self.app.slots = [slot("18:00-19:30")]
        self.app.render()
        self.assertIn("未返回", self.app.hint.cget("text"))
        self.assertEqual(self.app.selection.times, {gui.DEFAULT_TIME})

    def test_minimum_and_default_sizes_keep_mapped_actions_accessible(self):
        self.app.attributes("-alpha", 0)
        self.app.deiconify()
        self.app.slots = [slot(f"{hour:02d}:00-{hour+1:02d}:00") for hour in range(10, 21)]
        for width, height in [(660, 620), (860, 760)]:
            with self.subTest(size=(width, height)):
                self.app.geometry(f"{width}x{height}")
                self.app.render()
                self.app.update()
                for widget in (self.app.start_button, self.app.stop_button, self.app.retry_button,
                               self.app.clear_notice_button, self.app.footer, self.app.poll_seconds_entry, self.app.priority_box):
                    self.assertTrue(widget.winfo_ismapped())
                    self.assertGreater(widget.winfo_width(), 1)
                    self.assertGreater(widget.winfo_height(), 1)
                    self.assertGreaterEqual(widget.winfo_rooty(), self.app.winfo_rooty())
                    self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(),
                                         self.app.winfo_rooty() + self.app.winfo_height())
                    self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(),
                                         self.app.winfo_rootx() + self.app.winfo_width())
                self.assertTrue(self.app.canvas.winfo_ismapped())
                self.assertGreater(self.app.canvas.winfo_height(), 1)

    def test_login_window_prevents_monitor_start(self):
        self.app.login_process = Mock()
        self.app.controls()
        self.app.start()
        self.assertFalse(self.app.monitoring)
        self.assertEqual(str(self.app.start_button.cget("state")), "disabled")

    def test_pending_notice_preserved_while_new_monitor_starts(self):
        self.sync_worker()
        previous=("hook", "", slot())
        self.app.pending=previous
        self.app.client.query.return_value=[]
        with patch.object(gui,"notify",side_effect=gui.SafeError("模拟通知故障")):
            self.app.start()
        self.assertTrue(self.app.monitoring)
        self.assertEqual(self.app.pending[2].key,previous[2].key)

    def test_busy_worker_does_not_stall_monitor_forever(self):
        self.app.monitoring = True
        self.app.busy = True
        with patch.object(self.app, "after", return_value="test_timer") as timer:
            self.app.poll()
        timer.assert_called_once_with(300, self.app.poll)
        self.app.timer = None

    def test_available_slot_automatically_books_without_dialog(self):
        self.sync_worker()
        self.app.monitoring = True
        target = slot()
        self.app.client.query.return_value = [target]
        with patch.object(gui, "notify") as notice, patch.object(gui.messagebox, "showinfo") as prompt:
            self.app.poll()
        self.app.client.auto_book.assert_called_once_with(target, self.app.solver, self.app.cancel_event)
        notice.assert_called_once()
        prompt.assert_not_called()
        self.assertFalse(self.app.monitoring)

    def test_monitor_no_capacity_schedules_default_10_seconds(self):
        self.sync_worker()
        self.app.monitoring = True
        self.app.client.query.return_value = [slot(remaining=0)]
        with patch.object(self.app, "after", return_value="test_timer") as timer:
            self.app.poll()
        timer.assert_called_once_with(10000, self.app.poll)
        self.app.client.prepare.assert_not_called()
        self.app.timer = None

    def test_poll_failure_stops_without_submit_or_notify(self):
        self.sync_worker()
        self.app.monitoring = True
        self.app.client.query.side_effect = gui.SafeError("登录已过期")
        with patch.object(gui, "notify") as notice:
            self.app.poll()
        self.assertFalse(self.app.monitoring)
        self.assertEqual(self.app.status.get(), "登录已过期")
        self.app.client.auto_book.assert_not_called()
        notice.assert_not_called()

    def test_stopped_automation_never_starts(self):
        self.app.monitoring = False
        self.app.automatic(slot(), self.app.generation - 1)
        self.app.client.auto_book.assert_not_called()

    def test_submit_failure_never_notifies(self):
        self.sync_worker()
        self.app.monitoring = True
        self.app.client.auto_book.side_effect = gui.SafeError("结果未知，请核对")
        with patch.object(gui, "notify") as notice:
            self.app.automatic(slot(), self.app.generation)
        notice.assert_not_called()
        self.assertFalse(self.app.monitoring)
        self.assertIsNone(self.app.pending)

    def test_first_success_stops_and_notifies_once(self):
        self.sync_worker()
        self.app.monitoring = True
        with patch.object(gui, "notify") as notice:
            self.app.automatic(slot(), self.app.generation)
        self.assertFalse(self.app.monitoring)
        self.app.client.auto_book.assert_called_once()
        notice.assert_called_once()
        self.assertIsNone(self.app.pending)

    def test_temporary_query_failure_keeps_monitoring(self):
        self.sync_worker()
        self.app.monitoring = True
        self.app.client.query.side_effect = gui.RetryLater("网络异常")
        with patch.object(self.app, "after", return_value="test_timer") as timer:
            self.app.poll()
        self.assertTrue(self.app.monitoring)
        timer.assert_called_once_with(10000, self.app.poll)
        self.app.timer = None

    def test_ocr_exhaustion_waits_next_poll_without_notify(self):
        self.sync_worker()
        self.app.monitoring = True
        self.app.client.auto_book.side_effect = gui.RetryLater("本轮验证码识别失败")
        with patch.object(gui, "notify") as notice, patch.object(self.app, "after", return_value="test_timer") as timer:
            self.app.automatic(slot(), self.app.generation)
        self.assertTrue(self.app.monitoring)
        self.assertFalse(self.app.submitting)
        timer.assert_called_once_with(10000, self.app.poll)
        notice.assert_not_called()
        self.app.timer = None

    def test_stop_during_async_worker_sets_cancel_and_ignores_late_error(self):
        self.app.monitoring = True
        target = slot()
        generation = self.app.generation
        callbacks = []
        def work(fn, done):
            callbacks.append(done)
            return True
        self.app.work = work
        self.app.automatic(target, generation)
        self.app.stop()
        self.assertTrue(self.app.cancel_event.is_set())
        self.assertFalse(self.app.monitoring)
        callbacks[0](None, gui.Cancelled("停止"))
        self.assertFalse(self.app.submitting)
        self.assertIsNone(self.app.pending)

    def test_late_success_after_stop_still_notifies(self):
        self.app.monitoring = True
        callbacks = []
        def work(fn, done):
            callbacks.append(done)
            return True
        self.app.work = work
        self.app.automatic(slot(), self.app.generation)
        self.app.stop()
        self.sync_worker()
        with patch.object(gui, "notify") as notice:
            callbacks[0](None, None)
        notice.assert_called_once()
        self.assertFalse(self.app.submitting)

    def test_failed_notice_retries_automatically_without_rebooking(self):
        self.sync_worker()
        self.app.monitoring = True
        with patch.object(gui, "notify", side_effect=gui.SafeError("失败")), patch.object(self.app, "after", return_value="test_notice") as timer:
            self.app.automatic(slot(), self.app.generation)
        self.assertEqual(timer.call_args.args[0], 30000)
        self.assertEqual(timer.call_args.args[1], self.app.send_notices)
        self.app.notice_timer = None
        with patch.object(gui, "notify") as notice:
            self.app.retry_notice()
        notice.assert_called_once()
        self.app.client.auto_book.assert_called_once()
        self.assertIsNone(self.app.pending)

    def test_notice_retry_busy_reschedules_instead_of_getting_lost(self):
        self.app.pending = ("hook", "", slot())
        self.app.busy = True
        with patch.object(self.app, "after", return_value="test_notice") as timer:
            self.app.retry_notice()
        timer.assert_called_once_with(1000, self.app.send_notices)
        self.app.notice_timer = None

    def test_retry_uses_corrected_configuration_and_saves_it(self):
        self.sync_worker()
        target = slot()
        self.app.pending = ("old-hook", "old-secret", target)
        corrected = "https://open.feishu.cn/open-apis/bot/v2/hook/corrected-placeholder"
        self.app.hook.set(corrected)
        self.app.secret.set("corrected-secret")
        with patch.object(gui, "notify") as notice, patch.object(gui, "save") as saved:
            self.app.retry_notice()
        notice.assert_called_once_with(corrected, "corrected-secret", target)
        self.assertTrue(any(call.args[0] == "notification" and call.args[1].get("hook") == corrected
                            and call.args[1].get("secret") == "corrected-secret" for call in saved.call_args_list))
        self.assertIsNone(self.app.pending)

    def test_invalid_corrected_hook_preserves_pending_without_send(self):
        self.sync_worker()
        self.app.pending = ("old-hook", "", slot())
        self.app.hook.set("invalid")
        with patch.object(gui, "notify") as notice:
            self.app.retry_notice()
        notice.assert_not_called()
        self.assertIsNotNone(self.app.pending)

    def test_clear_notice_requires_confirmation_and_retains_on_cancel(self):
        self.app.pending = ("hook", "", slot())
        with patch.object(gui.messagebox, "askyesno", return_value=False):
            self.app.clear_notice()
        self.assertIsNotNone(self.app.pending)
        with patch.object(gui.messagebox, "askyesno", return_value=True):
            self.app.clear_notice()
        self.assertIsNone(self.app.pending)
        self.assertEqual(str(self.app.retry_button.cget("state")), "disabled")

    def test_notification_failure_can_retry_without_rebooking(self):
        self.sync_worker()
        self.app.monitoring = True
        with patch.object(gui, "notify", side_effect=gui.SafeError("发送失败")):
            self.app.automatic(slot(), self.app.generation)
        self.assertIsNotNone(self.app.pending)
        self.assertEqual(str(self.app.retry_button.cget("state")), "normal")
        with patch.object(gui, "notify") as notice:
            self.app.retry_notice()
        notice.assert_called_once()
        self.app.client.auto_book.assert_called_once()


class TwoDayTests(unittest.TestCase):
    setUp = WindowTests.setUp
    tearDown = WindowTests.tearDown
    sync_worker = WindowTests.sync_worker
    # 复用真实 Tk 与同步后台工具，只定义双日验收场景。
    def two_days(self):
        self.sync_worker()
        self.today = gui.calendar_date.today().isoformat()
        self.tomorrow = (gui.calendar_date.today() + gui.timedelta(days=1)).isoformat()
        self.app.both_days.set(True)
        self.app.slots = [slot(date=self.today), slot(date=self.tomorrow)]
        self.app.date.set(self.tomorrow)  # 查看明天不改变今日优先。
        self.app.client.query.return_value = list(reversed(self.app.slots))

    def test_two_dates_book_today_first_and_notify_each(self):
        self.two_days()
        with patch.object(gui, "notify") as notify:
            self.app.start()
        self.assertEqual([c.args[0].date for c in self.app.client.auto_book.call_args_list],
                         [self.today, self.tomorrow])
        self.assertEqual([c.args[2].date for c in notify.call_args_list], [self.today, self.tomorrow])
        self.assertFalse(self.app.monitoring)
        self.assertIsNone(self.app.pending)

    def test_today_full_does_not_block_tomorrow_and_continues_today(self):
        self.two_days()
        self.app.client.query.return_value = [slot(date=self.today, remaining=0), slot(date=self.tomorrow)]
        with patch.object(gui, "notify"), patch.object(self.app, "after", return_value="test_timer"):
            self.app.start()
        self.assertEqual(self.app.client.auto_book.call_args.args[0].date, self.tomorrow)
        self.assertTrue(self.app.monitoring)
        self.assertEqual(self.app.completed_dates, {self.tomorrow})
        self.app.timer = None

    def test_today_temporary_failure_does_not_block_tomorrow(self):
        self.two_days()
        self.app.client.auto_book.side_effect = [gui.RetryLater("满员"), None]
        with patch.object(gui, "notify"), patch.object(self.app, "after", return_value="test_timer"):
            self.app.start()
        self.assertEqual([c.args[0].date for c in self.app.client.auto_book.call_args_list],
                         [self.today, self.tomorrow])
        self.assertTrue(self.app.monitoring)
        self.app.timer = None

    def test_both_notifications_survive_failure_and_reload(self):
        self.two_days()
        with patch.object(gui, "notify", side_effect=gui.SafeError("通知失败")), patch.object(gui, "save") as saved:
            self.app.start()
        payloads = [c.args[1] for c in saved.call_args_list if c.args[0] == "notification"]
        payload = payloads[-1]
        self.assertEqual([r["slot"]["date"] for r in payload["queue"]], [self.today, self.tomorrow])
        with patch.object(gui, "load", side_effect=lambda name: payload if name == "notification" else {}):
            reopened = gui.App()
        try:
            self.assertEqual(reopened.pending[2].date, self.today)
            self.assertEqual(reopened.notice_queue[0][2].date, self.tomorrow)
        finally:
            destroy_window(reopened)

    def test_no_duplicate_for_completed_day_on_later_query(self):
        self.two_days()
        self.app.client.query.return_value = [slot(date=self.today), slot(date=self.tomorrow, remaining=0)]
        with patch.object(gui, "notify"), patch.object(self.app, "after", return_value="test_timer"):
            self.app.start()
            self.app.client.query.return_value = self.app.slots = [slot(date=self.today), slot(date=self.tomorrow)]
            self.app.poll()
        self.assertEqual([c.args[0].date for c in self.app.client.auto_book.call_args_list],
                         [self.today, self.tomorrow])
        self.app.timer = None

    def test_existing_local_success_skips_today(self):
        self.two_days()
        self.app.client = Mock(spec=gui.Booking)
        self.app.client.day_state.side_effect = lambda day: "success" if day == self.today else None
        self.app.client.query.return_value = self.app.slots
        with patch.object(gui, "notify"):
            self.app.start()
        self.assertEqual(self.app.client.auto_book.call_args.args[0].date, self.tomorrow)
        self.app.client.auto_book.assert_called_once()

    def test_local_state_read_failure_stops_cleanly(self):
        self.two_days()
        self.app.client = Mock(spec=gui.Booking)
        self.app.client.day_state.side_effect = OSError("disk unavailable")
        self.app.client.query.return_value = self.app.slots
        self.app.start()
        self.assertFalse(self.app.monitoring)
        self.app.client.auto_book.assert_not_called()

    def test_tomorrow_fatal_error_still_notifies_today(self):
        self.two_days()
        self.app.client.auto_book.side_effect = [None, gui.SafeError("结果未知，请核对")]
        with patch.object(gui, "notify") as notify:
            self.app.start()
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[2].date, self.today)
        self.assertFalse(self.app.monitoring)

    def test_failed_first_notice_allows_second_notice(self):
        self.two_days()
        with patch.object(gui, "notify", side_effect=gui.SafeError("失败")), patch.object(self.app, "after", return_value="notice"):
            self.app.start()
        self.app.notice_timer = None
        with patch.object(gui, "notify") as notify:
            self.app.send_notices()
        notify.assert_not_called()  # Both independent first attempts already ran; respect each backoff.
        self.assertEqual(self.app.notice_states[self.today][0],1)
        self.assertEqual(self.app.notice_states[self.tomorrow][0],1)
        self.assertEqual(self.app.pending[2].date,self.today)


    def test_auto_retry_waits_for_other_due_date_and_never_exceeds_five(self):
        self.two_days()
        self.app.pending = (self.app.hook.get(), "", slot(date=self.today))
        self.app.notice_queue = [(self.app.hook.get(), "", slot(date=self.tomorrow))]
        self.app.notice_states = {self.today: (4, 100), self.tomorrow: (4, 300)}
        with patch.object(gui.time, "monotonic", return_value=100), \
                patch.object(gui, "notify", side_effect=gui.SafeError("失败")) as notify, \
                patch.object(self.app, "after", return_value="retry_timer") as timer:
            self.app.send_notices()
            notify.assert_called_once()
            self.assertEqual(self.app.notice_states[self.today][0], 5)
            self.assertEqual(timer.call_args.args, (200000, self.app.send_notices))
            self.app.send_notices()  # 即使意外提前触发，也只继续等候。
            notify.assert_called_once()
            self.assertEqual(self.app.notice_states[self.today][0], 5)
        with patch.object(gui.time, "monotonic", return_value=300), \
                patch.object(gui, "notify", side_effect=gui.SafeError("失败")) as notify, \
                patch.object(self.app, "after") as timer:
            self.app.send_notices()
            self.assertEqual(notify.call_args.args[2].date, self.tomorrow)
            self.assertEqual(self.app.notice_states[self.tomorrow][0], 5)
            timer.assert_not_called()
            self.app.send_notices()
            notify.assert_called_once()
            self.assertIsNone(self.app.notice_timer)
        # 手动重发可以在两项均耗尽后重新发送当前项。
        with patch.object(gui, "notify") as notify:
            self.app.retry_notice()
        notify.assert_called_once()

    def test_success_on_later_poll_sends_its_notice_before_existing_retry_due(self):
        self.two_days()
        self.app.client.query.return_value = [slot(date=self.today), slot(date=self.tomorrow, remaining=0)]
        with patch.object(gui.time, "monotonic", return_value=100), \
                patch.object(gui, "notify", side_effect=gui.SafeError("失败")), \
                patch.object(self.app, "after", return_value="retry_timer"):
            self.app.start()
        self.assertEqual(self.app.notice_states[self.today], (1, 130))
        self.app.client.query.return_value = [slot(date=self.today), slot(date=self.tomorrow)]
        with patch.object(gui.time, "monotonic", return_value=110), \
                patch.object(gui, "notify") as notify, \
                patch.object(self.app, "after", return_value="retry_timer"):
            self.app.poll()
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[2].date,self.tomorrow)
        self.assertEqual(self.app.pending[2].date,self.today)
        self.app.timer=None



class SavedIntervalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.environment=patch.dict(os.environ,{'LOCALAPPDATA':self.temp.name})
        self.private=patch.object(auth,'ROOT',Path(self.temp.name)/'private')
        self.environment.start();self.private.start()

    def tearDown(self):
        gc.collect()
        self.private.stop();self.environment.stop();self.temp.cleanup()

    def test_old_saved_and_damaged_settings(self):
        for settings, expected in [({}, 10), ({"poll_seconds": 37}, 37),
                                   ({"poll_seconds": "15"}, 15),
                                   ({"poll_seconds": 0}, 10), ({"poll_seconds": -3}, 10),
                                   ({"poll_seconds": 1.5}, 10), ({"poll_seconds": True}, 10),
                                   ({"poll_seconds": None}, 10), ({"poll_seconds": {}}, 10),
                                   ({"poll_seconds": "bad"}, 10), ("corrupt-root", 10)]:
            with self.subTest(settings=settings), patch.object(gui, "load", side_effect=lambda name: settings if name == "settings" else {}), patch.object(gui, "save"):
                app = gui.App()
                app.withdraw()
                try:
                    self.assertEqual(app.poll_seconds_var.get(), str(expected))
                    self.assertEqual(app.poll_seconds, expected)
                    self.assertIn(f"每 {expected} 秒", app.footer.cget("text"))
                finally:
                    destroy_window(app)
                    app=None
                    gc.collect()


class SavedPriorityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.environment=patch.dict(os.environ,{'LOCALAPPDATA':self.temp.name})
        self.private=patch.object(auth,'ROOT',Path(self.temp.name)/'private')
        self.environment.start();self.private.start()

    def tearDown(self):
        gc.collect()
        self.private.stop();self.environment.stop();self.temp.cleanup()

    def test_saved_priority_and_invalid_values(self):
        for saved, expected in [({}, "latest"), ({"priority": "latest"}, "latest"),
                                ({"priority": "earliest"}, "earliest"), ({"priority": "invalid"}, "latest"),
                                ({"priority": None}, "latest"), ({"priority": []}, "latest"),
                                ({"priority": True}, "latest")]:
            with self.subTest(settings=saved), patch.object(gui, "load", side_effect=lambda name: saved if name == "settings" else {}), patch.object(gui, "save"):
                app = gui.App()
                app.withdraw()
                try:
                    self.assertEqual(app.selection.priority, expected)
                    self.assertEqual(app.priority_var.get(), gui.PRIORITY_LABELS[expected])
                    self.assertEqual(app.selection.times, {"19:30-21:00"})
                finally:
                    destroy_window(app)
                    app=None
                    gc.collect()


if __name__ == "__main__":
    unittest.main()
