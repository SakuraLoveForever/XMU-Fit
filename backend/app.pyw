"""厦大翔安健身房桌面控制台。所有预约操作由 booking 的 HTTP 接口完成。"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import asdict, replace
from datetime import date as calendar_date, timedelta
import queue
import time
import re
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from auth import load, save
from platform_support import worker_command
from booking import Booking, SafeError, RetryLater, AuthenticationExpired, PreSubmitAuthenticationExpired, Cancelled, Slot, notify, validate_hook
from ocr_process import IsolatedSolver as CaptchaSolver
from diagnostics import logger, register_secrets, configure_logging, poll_interval_ms
from log_window import LogWindow

DEFAULT_TIME = "19:30-21:00"
DEFAULT_POLL_SECONDS = 10
DEFAULT_RECENT_ORDER_LIMIT = 5
DEFAULT_MONITOR_START = "07:00"
PRIORITY_LABELS = {"latest": "较晚优先", "earliest": "较早优先"}


def parse_recent_order_limit(value):
    if not isinstance(value, (int, str)) or not re.fullmatch(r"[1-9][0-9]{0,3}", str(value)) or int(value) > 1000:
        raise SafeError("最近核对订单数请输入 1 至 1000 的整数")
    return int(value)


def parse_monitor_start(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise SafeError("每天开始预约时间请输入 HH:MM，范围为 00:00 至 23:59")
    return value


def monitor_wait_seconds(start, moment):
    from policies import BEIJING
    moment = moment.replace(tzinfo=BEIJING) if moment.tzinfo is None else moment.astimezone(BEIJING)
    hour, minute = map(int, parse_monitor_start(start).split(":"))
    opening = moment.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return max(0, (opening - moment).total_seconds())


class MonitorStartGuard:
    """Check the daily opening again at booking's cancellation boundaries."""
    def __init__(self, event, start, clock):
        self.event, self.start, self.clock = event, start, clock

    def is_set(self):
        return self.event.is_set() or monitor_wait_seconds(self.start, self.clock()) > 0

    def set(self):
        self.event.set()

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + max(0, timeout)
        while not self.is_set():
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return self.is_set()
            self.event.wait(.02 if remaining is None else min(.02, remaining))
        return True


def parse_poll_seconds(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise SafeError("查询间隔请输入大于 0 的整数秒")
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]+", text):
        raise SafeError("查询间隔请输入大于 0 的整数秒")
    try:
        seconds = int(text)
    except ValueError:
        raise SafeError("查询间隔请输入大于 0 的整数秒") from None
    if seconds <= 0:
        raise SafeError("查询间隔请输入大于 0 的整数秒")
    return seconds


class Selection:
    def __init__(self, times=None, priority="latest"):
        self.times = set([DEFAULT_TIME] if times is None else times)
        self.priority = priority if isinstance(priority, str) and priority in PRIORITY_LABELS else "latest"

    def candidate(self, slots, date):
        candidates = [s for s in slots if s.date == date and s.time in self.times and s.remaining > 0]
        choose = min if self.priority == "earliest" else max
        return choose(candidates, key=lambda s: tuple(int(part) for boundary in s.time.split("-")
                                                     for part in boundary.split(":")), default=None)


def parse_test_minutes(value):
    if type(value) is not int or not 0 <= value <= 1440:
        raise SafeError("测试取消时间请输入 0 至 1440 的整数分钟")
    return value


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("厦大体育 · 翔安健身房")
        self.geometry("860x760")
        self.minsize(660, 620)
        self.configure(bg="#f3f6fa")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.events = queue.Queue()
        self.busy = False
        self.draining = False
        self.queued_action = ""
        self._queued_request = None
        self.monitoring = False
        self.initializing = False
        self.submitting = False
        self._submission_token=None
        self.generation = 0
        self.timer = None
        self.cancel_event = threading.Event()
        self.solver = None
        self._solver_lock = threading.Lock()
        self._model_cache = None
        self.notice_timer = None
        self.notice_attempts = 0
        self.notice_states = {}
        self.log_window = None
        self.client = None
        self.slots = []
        self.pending = None
        self.notice_queue = []
        self.completed_dates = set()
        self.slot_locks = {}
        self._tried_slots = set()
        self.run_error = ""
        self.target_dates = []
        self.attempted_dates = set()
        self._round_outcomes = {}
        self.login_process = None
        self.login_timer = None
        self._closing=False
        self.runtime = None
        self.network_failures = 0
        self.run_deadline = None
        self.task_started = time.monotonic()
        self.task_mode = "monitor"
        self.scheduled_rule = None
        self.last_poll_clock = None
        self._last_poll_start = None
        self.last_validation_clock = None
        self.storage_load = lambda name: load(name)
        self.storage_save = lambda name,data: save(name,data)
        settings = load("settings")
        self.settings = settings if isinstance(settings, dict) else {}
        try:
            self.recent_order_limit = parse_recent_order_limit(self.settings.get("recent_order_limit", DEFAULT_RECENT_ORDER_LIMIT))
        except SafeError:
            self.recent_order_limit = DEFAULT_RECENT_ORDER_LIMIT
        try:
            start_time = parse_monitor_start(self.settings.get("monitor_start", DEFAULT_MONITOR_START))
        except SafeError:
            start_time = DEFAULT_MONITOR_START
        self.monitor_start_var = tk.StringVar(self, value=start_time)
        try:
            self.poll_seconds = parse_poll_seconds(self.settings.get("poll_seconds", DEFAULT_POLL_SECONDS))
        except SafeError:
            self.poll_seconds = DEFAULT_POLL_SECONDS
        self.test_mode = False
        try:
            # The old lobby always wrote 3, even if the user never opened testing.
            minutes = self.settings.get("test_minutes", 1)
            if minutes == 3 and not self.settings.get("test_delay_configured"):
                minutes = 1
            self.test_minutes = parse_test_minutes(minutes)
        except SafeError:
            self.test_minutes = 1
        self._test_successes = set()
        self._run_test_minutes = None
        self._test_processing = False
        self._test_error = ""
        self._test_timer = None
        from booking_test_mode import BookingTestMode
        self.test_cancellations = BookingTestMode(self.storage_load, self.storage_save)
        self.selection = Selection(self.settings.get("times"), self.settings.get("priority", "latest"))
        self._build()
        self.notice_busy = False
        self.notice_active = set()
        self.drain_timer=self.after(80, self._drain)
        self._session()
        self._test_timer = self.after(1000, self.test_mode_tick)
        saved_notice = load("notification")
        try:
            records = saved_notice.get("queue", [saved_notice] if saved_notice.get("slot") else [])
            for record in records:
                item = (record["hook"], record.get("secret", ""), Slot(**record["slot"]))
                register_secrets(item[0], item[1])
                self.notice_queue.append(item)
                self.notice_states[self.notice_key(item[2])] = (min(5, max(0, int(record.get("attempts", 0)))), time.monotonic()+max(0, float(record.get("next_wall",0))-time.time()))
            if self.notice_queue:
                self.pending = self.notice_queue.pop(0)
                self.retry_button.configure(state="normal")
                self.clear_notice_button.configure(state="normal")
                self.status.set("有上次未确认送达的成功通知，将自动重发。" if self.features.notifications.get() else "飞书通知已关闭，待发记录保留，启用后可重发")
                self.notice_timer = self.after(1000, self.send_notices)
        except (TypeError, KeyError, AttributeError, ValueError, OverflowError):
            self.status.set("保存的成功通知无法读取，请在官方预约记录中核对。")
        if self.client:
            self.after(150, self._initial_refresh, self.client, self.generation)

    def _build(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=("Microsoft YaHei UI", 10))
        style.configure("TFrame", background="#f3f6fa")
        style.configure("TLabel", background="#f3f6fa", foreground="#24344b")
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 23, "bold"))
        style.configure("Heading.TLabel", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("TButton", padding=(12, 8))
        style.configure("TCheckbutton", background="#f3f6fa", padding=5)
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True)
        pages = {}
        self.scroll_pages = {}
        for title in ("预约大厅", "预约计划", "我的预约", "数据统计", "运行日志", "系统设置"):
            if title in ("预约计划", "系统设置") or (title=="预约大厅" and float(self.tk.call("tk","scaling"))>=1.7):
                from desktop_features import ScrollPage
                outer=ScrollPage(self.tabs)
                pages[title]=outer.content
                self.scroll_pages[title]=outer
            else:
                outer=ttk.Frame(self.tabs)
                pages[title]=outer
            self.tabs.add(outer, text=title)
        def scroll_active(event):
            title=self.tabs.tab(self.tabs.select(),"text")
            page=self.scroll_pages.get(title)
            if page:
                page.canvas.yview_scroll(-1 if event.keysym=="Prior" else 1 if event.keysym=="Next" else -int(event.delta/120),"pages" if event.keysym in ("Prior","Next") else "units")
                return "break"
        self.bind("<MouseWheel>",scroll_active,add="+")
        self.bind("<Next>",scroll_active,add="+")
        self.bind("<Prior>",scroll_active,add="+")
        def reveal_focus(event):
            for page in self.scroll_pages.values():
                if str(event.widget).startswith(str(page.content)+"."):
                    page.reveal(event)
        self.bind("<FocusIn>",reveal_focus,add="+")
        body = ttk.Frame(pages["预约大厅"], padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="翔安校区健身房", style="Title.TLabel").pack(anchor="w")
        ttk.Label(body, text="读取实时场次 · 勾选目标时段 · 成功后飞书提醒").pack(anchor="w", pady=(5, 18))
        top = ttk.Frame(body)
        top.pack(fill="x")
        self.account = ttk.Label(top, text="未登录")
        self.account.pack(side="left")
        self.login_button = ttk.Button(top, text="扫码登录 / 更新登录", command=self.login)
        self.login_button.pack(side="right")
        self.log_button = ttk.Button(top, text="查看日志", command=self.show_logs)
        self.log_button.pack(side="right", padx=8)
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(18, 8))
        ttk.Label(row, text="预约日期").pack(side="left")
        self.date = tk.StringVar(value=self.settings.get("single_date", "") if not self.settings.get("both_days", True) else "")
        self.date_box = ttk.Combobox(row, textvariable=self.date, state="readonly", width=20)
        self.date_box.pack(side="left", padx=12)
        self.date_box.bind("<<ComboboxSelected>>", lambda _e: self.render())
        self.both_days = tk.BooleanVar(value=self.settings.get("both_days", True))
        self.both_days_check = ttk.Checkbutton(row, text="同时抢今天和明天", variable=self.both_days, command=self.render)
        self.both_days_check.pack(side="left")
        self.refresh_button = ttk.Button(row, text="刷新场次", command=self.refresh)
        self.refresh_button.pack(side="right")
        interval_row = ttk.Frame(body)
        interval_row.pack(fill="x", pady=(0, 4))
        ttk.Label(interval_row, text="查询间隔（秒）").pack(side="left")
        self.poll_seconds_var = tk.StringVar(value=str(self.poll_seconds))
        self.poll_seconds_entry = ttk.Entry(interval_row, textvariable=self.poll_seconds_var, width=10)
        self.poll_seconds_entry.pack(side="left", padx=12)
        ttk.Label(interval_row, text="时段优先级").pack(side="left", padx=(8, 0))
        self.priority_var = tk.StringVar(value=PRIORITY_LABELS[self.selection.priority])
        self.priority_box = ttk.Combobox(interval_row, textvariable=self.priority_var,
                                        values=list(PRIORITY_LABELS.values()), state="readonly", width=11)
        self.priority_box.pack(side="left", padx=12)
        start_row = ttk.Frame(body)
        start_row.pack(fill="x", pady=(0, 4))
        ttk.Label(start_row, text="每天开始预约（北京时间）").pack(side="left")
        self.monitor_start_entry = ttk.Entry(start_row, textvariable=self.monitor_start_var, width=10)
        self.monitor_start_entry.pack(side="left", padx=12)
        ttk.Label(start_row, text="默认 07:00，开始后自动等待开放").pack(side="left")
        self.hint = ttk.Label(body, text="请先登录，再读取场馆时段", wraplength=740)
        self.hint.pack(anchor="w", pady=6)
        container = ttk.Frame(body)
        container.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(container, bg="#f3f6fa", highlightthickness=0, height=40)
        scrollbar = ttk.Scrollbar(container, command=self.canvas.yview)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.slot_frame = ttk.Frame(self.canvas)
        self.window_item = self.canvas.create_window((0, 0), window=self.slot_frame, anchor="nw")
        self.slot_frame.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.window_item, width=e.width))
        self.canvas.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-int(e.delta / 120), "units"))
        ttk.Separator(body).pack(fill="x", pady=12)
        ttk.Label(body, text="飞书成功通知", style="Heading.TLabel").pack(anchor="w")
        fields = ttk.Frame(body)
        fields.pack(fill="x", pady=8)
        fields.columnconfigure(1, weight=1)
        self.hook = tk.StringVar(value=self.settings.get("hook", ""))
        self.secret = tk.StringVar(value=self.settings.get("secret", ""))
        register_secrets(self.hook.get(), self.secret.get())
        ttk.Label(fields, text="机器人 Webhook").grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.hook_entry = ttk.Entry(fields, textvariable=self.hook, show="●")
        self.hook_entry.grid(row=0, column=1, sticky="ew", pady=3)
        ttk.Label(fields, text="签名密钥（可选）").grid(row=1, column=0, sticky="w", padx=(0, 10))
        self.secret_entry = ttk.Entry(fields, textvariable=self.secret, show="●")
        self.secret_entry.grid(row=1, column=1, sticky="ew", pady=3)
        self.status = tk.StringVar(value="就绪")
        self.status_label = ttk.Label(body, textvariable=self.status, wraplength=740)
        self.status_label.pack(anchor="w", pady=10)
        bottom = ttk.Frame(body)
        bottom.pack(fill="x")
        self.start_button = ttk.Button(bottom, text="开始自动预约", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(bottom, text="停止", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        self.retry_button = ttk.Button(bottom, text="重发成功通知", command=self.retry_notice, state="disabled")
        self.retry_button.pack(side="right")
        self.clear_notice_button = ttk.Button(bottom, text="已核对，清除待发", command=self.clear_notice, state="disabled")
        self.clear_notice_button.pack(side="right", padx=8)
        self.footer = ttk.Label(body, text=f"每 {self.poll_seconds} 秒查询一次。有名额时自动识别验证码并提交，成功后自动飞书通知。",
                                wraplength=740)
        self.footer.pack(anchor="w", pady=(12, 0))
        self.poll_seconds_var.trace_add("write", self.update_interval_text)
        from desktop_features import DesktopFeatures
        self.features = DesktopFeatures(self, self.tabs, pages)
        body.bind("<Configure>", lambda e: [widget.configure(wraplength=max(200, e.width - 48))
                                            for widget in (self.hint, self.status_label, self.footer)])

    def report_callback_exception(self, error_type, value, traceback):
        logger.error("界面回调异常 type=%s", error_type.__name__, exc_info=(error_type, value, traceback))
        if hasattr(self, "status"):
            self.status.set("界面操作异常，可点击查看日志")

    def show_logs(self):
        if self.log_window is not None and self.log_window.winfo_exists():
            self.log_window.deiconify()
            self.log_window.lift()
            return
        self.log_window = LogWindow(self)

    def _session(self):
        previous = getattr(getattr(self, 'client', None), 'account', None)
        self.features._reminder_session=None
        session = load("session")
        self.loaded_session=(session.get("sid"),session.get("uid"))
        register_secrets(session.get("sid"), session.get("uid"))
        if session.get("sid"):
            try:
                self.client = Booking(session["sid"], session.get("uid", ""), multi=True)
                if self.settings.get("court"):
                    self.client.use_court(self.settings["court"])
                self.slot_locks = {}
                self.client.observer=self.features.observer_for(self.client)
                self.features.capture_reminder_session(session)
                self.account.configure(text="本地有登录凭据，等待验证")
                logger.info("学校账号会话已加载")
            except SafeError as exc:
                self.client = None
                self.account.configure(text="请更新学校账号授权")
                self.status.set(str(exc))
        else:
            self.client = None
            self.account.configure(text="尚未授权学校账号")
        self.features.account_changed(previous, getattr(self.client, 'account', None))

    def work(self, fn, done):
        notice_lane = getattr(self, "_notice_lane", False)
        if (notice_lane in self.notice_active if notice_lane else self.busy):
            return False
        if notice_lane:
            self.notice_active.add(notice_lane)
            self.notice_busy = True
        else:
            self.busy = True

        def run():
            try:
                result = fn()
                self.events.put((done, result, None, notice_lane))
            except Exception as exc:
                from orders import OrdersError
                if isinstance(exc, Cancelled) or isinstance(exc, OrdersError) and exc.kind == 'cancelled':
                    logger.info("后台操作已取消 type=%s", type(exc).__name__)
                elif isinstance(exc, RetryLater):
                    logger.info("后台操作等待重试 type=%s", type(exc).__name__)
                else:
                    logger.exception("后台操作失败 type=%s", type(exc).__name__)
                self.events.put((done, None, exc, notice_lane))
        threading.Thread(target=run, daemon=True).start()
        return True

    def background(self, fn, done):
        self._notice_lane = "aux-" + str(time.monotonic_ns())
        try:
            return self.work(fn, done)
        finally:
            self._notice_lane = False

    def _drain(self):
        self.drain_timer=None
        if self._closing:return
        try:
            while True:
                event = self.events.get_nowait()
                # Progress is not worker completion and must never release busy.
                if event[0] is None:
                    _, generation, text = event
                    if self.initializing and self.monitoring and self.generation == generation:
                        self.status.set(text)
                    continue
                callback, result, error = event[:3]
                if len(event) > 3 and event[3]:
                    self.notice_active.discard(event[3])
                    self.notice_busy = bool(self.notice_active)
                else:
                    self.busy = False
                callback(result, error)
                if not self.busy:
                    self._finish_draining()
        except queue.Empty:
            pass
        self.drain_timer=self.after(80, self._drain)

    def update_interval_text(self, *_):
        seconds = self.poll_seconds
        if not self.monitoring and not self.submitting:
            try:
                seconds = parse_poll_seconds(self.poll_seconds_var.get())
            except SafeError:
                pass
        self.footer.configure(text=f"每 {seconds} 秒查询一次。有名额时自动识别验证码并提交，成功后自动飞书通知。")

    def badminton_mode(self):
        from booking import badminton_mode
        court = getattr(self.client, "court", None)
        return badminton_mode(court) if isinstance(court, dict) else ""

    def task_rule(self, day):
        if self.task_mode == "scheduled" and self.scheduled_rule is not None:
            return self.scheduled_rule
        return {} if self.features.shared_times.get() else self.features.day_times.get(day, {})

    def task_times(self, day):
        if self.badminton_mode() == "court":
            return {slot.time for slot in self.slots if slot.date == day}
        return self.task_rule(day).get("times", self.selection.times)

    def daily_limit(self, client=None):
        client = self.client if client is None else client
        court = getattr(client, "court", None)
        if not isinstance(court, dict):
            return False
        category = str(court.get("category_id", ""))
        if category not in ("2", "3", "8", "9"):
            return False
        limits = self.settings.get("daily_limits", {})
        return not isinstance(limits, dict) or limits.get(category, True) is not False

    def selected_priority(self):
        return next((key for key, label in PRIORITY_LABELS.items() if label == self.priority_var.get()), "latest")

    def persist(self):
        try:
            seconds = parse_poll_seconds(self.poll_seconds_var.get())
        except SafeError:
            seconds = self.poll_seconds
        settings = dict(self.settings)
        settings["test_minutes"] = self.test_minutes
        settings["recent_order_limit"] = self.recent_order_limit
        settings["monitor_start"] = parse_monitor_start(self.monitor_start_var.get())
        if hasattr(self, "features"):
            settings.update(self.features.settings())
        settings.update({"hook": self.hook.get().strip(), "secret": self.secret.get().strip(),
                          "times": sorted(self.selection.times), "poll_seconds": seconds,
                          "priority": self.selected_priority(), "both_days": self.both_days.get()})
        save("settings", settings)

    def login(self, official=False):
        import os
        identity = self.features.identity
        if self.busy or self.monitoring or self.submitting or self.login_process or (identity and identity.busy):
            return
        try:
            if official:
                exe = os.environ.get("FITNESS_DESKTOP_EXE")
                if not exe:
                    identity.open_official()
                    return
                self.login_process = subprocess.Popen([exe, "--official-login"], stdout=subprocess.PIPE,
                                                      stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                self.login_process = subprocess.Popen(worker_command('login'), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError:
            self.status.set("无法打开登录窗口，请检查安装环境。")
            return
        self.controls()
        prompt = "请在学校认证窗口完成登录" if official else "请在登录窗口使用企业微信扫码授权"
        self.status.set(prompt)
        if identity:identity.status.set(prompt)
        if official:
            process = self.login_process
            self.background(lambda: self._official_session(process), self._finish_login)
        else:
            self.login_timer = self.after(500, self.check_login)

    @staticmethod
    def _official_session(process):
        from urllib.parse import urlsplit
        from cas_client import CasQrLoginClient
        raw, _ = process.communicate()
        if not raw and not process.returncode:return None
        try:
            url = raw.decode("ascii").strip()
            target = urlsplit(url)
            if (process.returncode or len(url) > 16384 or target.scheme != "https"
                    or target.netloc != "xdty.xmu.edu.cn"
                    or target.path != "/bdlp_h5_fitness_test/view/main/login/xdLogin.html"):
                raise ValueError()
            result = CasQrLoginClient()._finish_login(url)
            params = result["auth_params"]
            return dict(uid=params["uid"], sid=result["phpsessid"], auth_params=params)
        except Exception:
            # Never forward the callback URL or a request exception to logs.
            raise SafeError("官方认证未完成，请重新登录。") from None

    def check_login(self):
        self.login_timer=None
        if self._closing or self.login_process is None:return
        code = self.login_process.poll()
        if code is None:
            self.login_timer=self.after(500, self.check_login)
            return
        self._finish_login(load("session") if code == 0 else None, None)

    def _finish_login(self, session, error):
        self.login_process = None
        identity = self.features.identity
        self.controls()
        if not session or error:
            self.status.set("认证未完成，请重试" if error else "登录窗口已关闭，未更新登录")
            if identity:identity.status.set(identity.manager.snapshot().label)
            return
        try:
            if identity:identity.manager.accept_session(session)
            else:save("session", session)
        except (ValueError, OSError):
            self.status.set("无法保存登录结果，请重新认证")
            if identity:identity.status.set(self.status.get())
            return
        if self.__dict__.get('submitting', False):
            # Preserve the owner of an in-flight receipt until its result is known.
            self.features.session_changed()
            return
        self._session()
        self.controls()
        if self.client:
            if identity:identity.validate()
            if not self.features.resume_paused():self.refresh()

    def remember_selection(self):
        account = getattr(self.client, "account", None)
        if isinstance(account, str) and account:
            self.settings["selection_account"] = account
        if not self.both_days.get():
            self.settings["single_date"] = self.date.get()

    def _initial_refresh(self, client, generation):
        # Only the initial query may launch a new task. Login and manual refresh never arm it.
        def eligible():
            return (self.runtime and self.runtime.settings.get("auto_book_on_launch", True)
                    and not self._closing and self.client is client and self.generation == generation
                    and not self.features.plan.enabled and not self.test_mode and not self.login_process
                    and not self.monitoring and not self.submitting and not self.busy)

        def loaded(slots, error):
            self.refreshed(slots, error)
            if error or not eligible():
                return
            before_open = self.monitor_wait_seconds() > 0
            if not slots and self.badminton_mode() != "court" and not before_open:
                return
            saved = self.storage_load("task_snapshot") or {}
            if saved.get('test_run') or saved.get('mode') == 'test':
                self.status.set("上次为测试预约，请确认模式后手动开始")
                return
            if self.features.auto_resume.get() and saved.get("dates") and not saved.get("stopped"):
                return  # Existing recovery tick owns this task, including deadline checks.
            owner = (self.settings.get("selection_account") or saved.get("account")
                     or self.features._account(getattr(self.features.plan, 'account', None)))
            if owner and owner != client.account:
                self.status.set("账号已变更，请确认时段后手动开始预约")
                return
            today = calendar_date.today()
            days = [today.isoformat(), (today + timedelta(days=1)).isoformat()]
            if not self.both_days.get():
                previous = saved.get("dates") or []
                day = self.settings.get("single_date") or (previous[0] if len(previous) == 1 else "")
                if day not in days or (not before_open and self.badminton_mode() != "court" and not any(slot.date == day for slot in slots)):
                    self.status.set("请重新选择单日预约日期后开始预约")
                    return
                days = [day]
                self.date.set(day)
                self.render()
            elif before_open and not self.date.get():
                self.date.set(days[0])
            if self.badminton_mode() != "court" and not any(self.task_times(day) for day in days):
                self.status.set("未选择时段，未自动开始预约")
                return
            self.start(context={"mode": "launch"})

        if self.client is client and self.generation == generation:
            self.refresh(loaded if eligible() else None)

    def _queue_after_stop(self, action):
        if not (self.draining and self.busy and not self.submitting and not self._closing):
            return False
        self.queued_action = action
        self._queued_request = (action, self.client, self.generation)
        label = "刷新场次" if action == "refresh" else "重新开始预约"
        self.status.set("等待当前请求结束后" + label + "，可点停止取消")
        return True

    def _finish_draining(self):
        if not self.draining:
            return
        self.draining = False
        pending, self._queued_request = self._queued_request, None
        self.queued_action = ""
        if not pending:
            self.status.set("已停止蹲守")
            return
        action, client, generation = pending
        if (self._closing or self.client is not client or self.generation != generation
                or self.submitting or self.monitoring or self.login_process):
            self.status.set("待执行操作已取消，请重新选择")
            return
        if action == "refresh":
            self.refresh()
        elif action == "start":
            self.start()

    def monitor_progress(self, generation, client, cancelled):
        def check(text):
            if (cancelled.is_set() or self._closing or generation != self.generation
                    or self.client is not client or not self.monitoring):
                raise Cancelled("已停止当前检查")
        return check

    def refresh(self, done=None):
        if done is None and self._queue_after_stop("refresh"):
            return
        if not self.client or self.busy or self.monitoring or self.login_process:
            return
        self.status.set("正在读取场馆接口…")
        owner, generation = self.client, self.generation
        def completed(slots, error):
            if self._closing or self.client is not owner or self.generation != generation:
                return
            (done or self.refreshed)(slots, error)
        self.work(owner.query, completed)

    def refreshed(self, slots, error):
        if error:
            self.failed(error)
            return
        self.slots = slots
        self.features._login_expiry_resumed = None
        self.features.record(slots)
        try:
            self.features.clean_plan_slots(slots)
        except Exception:
            pass
        dates = sorted({s.date for s in slots})
        if self.badminton_mode() == "court":
            today = calendar_date.today()
            dates = sorted(set(dates) | {today.isoformat(), (today+timedelta(days=1)).isoformat()})
        self.date_box.configure(values=dates)
        if self.date.get() not in dates:
            self.date.set(dates[0] if dates else "")
        if type(self.client) is Booking and not self.monitoring:
            self._sync_slot_locks(dates)
        self.render()
        self.status.set("场次已更新" if slots else "接口未返回可展示场次")

    def _sync_slot_locks(self, dates=None):
        if type(self.client) is not Booking:
            return
        days = set(dates or ()) | {s.date for s in self.slots} | set(self.slot_locks)
        self.slot_locks = {day: locks for day in days if (locks := self.client.locked_times(day))}

    def render(self):
        for widget in self.slot_frame.winfo_children():
            widget.destroy()
        if self.both_days.get() and hasattr(self, "features"):
            self.render_two_days()
            return
        visible = [s for s in self.slots if s.date == self.date.get()]
        times = sorted({s.time for s in visible})
        self.hint.configure(text=(("两天共用勾选时段，今天优先，依次尝试所选时段；日期下拉可切换查看" if self.both_days.get() else "勾选需要预约的时段，按优先级依次尝试") if DEFAULT_TIME in times else
                                 "当前日期未返回 19:30–21:00。默认目标保持不变，请按需勾选实际时段。"))
        for time in times:
            var = tk.BooleanVar(value=time in self.selection.times)
            remaining = sum(s.remaining for s in visible if s.time == time)

            def changed(t=time, v=var):
                if v.get():
                    self.selection.times.add(t)
                else:
                    self.selection.times.discard(t)
                self.persist()
            ttk.Checkbutton(self.slot_frame, text=f"{time}    剩余 {remaining} 个名额", variable=var,
                            command=changed, state="disabled" if self.monitoring else "normal").pack(anchor="w", fill="x")

    def render_two_days(self):
        today = calendar_date.today()
        dates = self.target_dates if self.monitoring and self.target_dates else [today.isoformat(), (today+timedelta(days=1)).isoformat()]
        dates = dates[:2]
        times = sorted({s.time for s in self.slots if s.date in dates} | self.selection.times)
        self.hint.configure(text="两日独立勾选；按日期列选择早晚优先。停止某日不影响另一日。在途订单仍需核对结果。")
        for column,day in enumerate(dates):
            area = ttk.Frame(self.slot_frame, padding=4)
            area.grid(row=0,column=column,sticky="nsew")
            self.slot_frame.columnconfigure(column,weight=1)
            weekday="一二三四五六日"[calendar_date.fromisoformat(day).weekday()]
            state = "已停止" if day in self.features.stopped else "成功/需核对" if day in self.completed_dates else "监控中" if self.monitoring else "等待"
            ttk.Label(area,text=f"{day} 周{weekday} · {state}").pack(anchor="w")
            selected=({"times":list(self.selection.times),"priority":self.selection.priority} if self.features.shared_times.get() else self.features.day_times.get(day,{"times":list(self.selection.times),"priority":self.selection.priority}))
            priority=tk.StringVar(value=PRIORITY_LABELS.get(selected.get("priority"),"较晚优先"))
            combo=ttk.Combobox(area,textvariable=priority,values=list(PRIORITY_LABELS.values()),state="disabled" if self.monitoring else "readonly",width=12)
            combo.pack(anchor="w",pady=4)
            def sort_changed(_e,d=day,v=priority):
                entry=self.features.day_times.setdefault(d,{"times":list(self.selection.times)})
                entry["priority"]=next(k for k,value in PRIORITY_LABELS.items() if value==v.get())
                if self.features.shared_times.get():self.selection.priority=entry['priority']
                self.persist()
            combo.bind("<<ComboboxSelected>>",sort_changed)
            for time_value in times:
                var=tk.BooleanVar(value=time_value in selected.get("times",self.selection.times))
                slots=[s for s in self.slots if s.date==day and s.time==time_value]
                remaining=sum(s.remaining for s in slots)
                info=f"剩余 {remaining}" if slots else "未返回"
                if slots and slots[0].max_count is not None:
                    info=f"{slots[0].selected}/{slots[0].max_count} {slots[0].availability_label}"
                def changed(d=day,t=time_value,v=var):
                    entry=self.features.day_times.setdefault(d,{"times":list(self.selection.times),"priority":self.selection.priority})
                    values=set(entry["times"])
                    values.add(t) if v.get() else values.discard(t)
                    entry["times"]=sorted(values); self.persist()
                    if self.features.shared_times.get():self.selection.times=values;self.persist();self.render()
                row=ttk.Frame(area);row.pack(fill="x")
                ttk.Checkbutton(row,text=f"{time_value} · {info}",variable=var,command=changed,state="disabled" if self.monitoring else "normal").pack(side="left")
                if slots:
                    ttk.Button(row,text="约",width=2,command=lambda s=slots[0]:self.book_now(s),state="disabled" if self.monitoring or self.submitting else "normal").pack(side="right")
            ttk.Button(area,text="恢复此日" if day in self.features.stopped else "停止此日",command=lambda d=day:self.resume_day(d) if d in self.features.stopped else self.stop_day(d),state="normal" if self.monitoring else "disabled").pack(anchor="w",pady=4)
            other=next((d for d in dates if d!=day),None)
            ttk.Button(area,text="复制勾选到另一天",command=lambda d=day,o=other:self.copy_day(d,o),state="disabled" if self.monitoring else "normal").pack(anchor="w")

    def stop_day(self, day):
        if day in self.features.stopped:return
        self.features.stopped.add(day)
        self.features.day_versions[day]=self.features.day_versions.get(day,0)+1
        self.features.snapshot()
        self.render()
        if not self.initializing and not self.submitting and not self.busy:
            self.advance(self.generation)

    def resume_day(self,day):
        if day not in self.features.stopped:return
        self.features.day_versions[day]=self.features.day_versions.get(day,0)+1
        self.features.stopped.discard(day)
        self.attempted_dates.discard(day)
        self._tried_slots = {key for key in self._tried_slots if key[0]!=day}
        self.render()
        if not self.initializing and not self.submitting and not self.busy:self.defer_poll(self.generation)

    def defer_poll(self,generation):
        if generation!=self.generation or not self.monitoring:return
        if self.timer:return
        self.timer=self.after(self.poll_seconds*1000,self.poll)

    def copy_day(self,source,target):
        if not target:return
        item=self.features.day_times.get(source,{"times":list(self.selection.times),"priority":self.selection.priority})
        self.features.day_times[target]={"times":list(item["times"]),"priority":item.get("priority","latest")}
        self.persist();self.render()

    def book_now(self,slot):
        if self.busy or self.monitoring or self.submitting:return
        if not messagebox.askyesno("立即预约",f"确认预约{slot.venue} · {slot.area_name} {slot.date} {slot.time}？",parent=self):return
        self.date.set(slot.date);self.both_days.set(False)
        self.selection.times={slot.time}
        self.features.day_times[slot.date]={"times":[slot.time],"priority":self.selection.priority}
        self.start()
        # Keep the explicit one-slot selection throughout the task.

    def controls(self, render_slots=True):
        active = self.monitoring or self.submitting or bool(self.login_process)
        for widget in (self.start_button, self.refresh_button, self.login_button, self.hook_entry, self.secret_entry, self.poll_seconds_entry, self.monitor_start_entry):
            widget.configure(state="disabled" if active else "normal")
        self.both_days_check.configure(state="disabled" if active else "normal")
        self.date_box.configure(state="disabled" if active else "readonly")
        self.priority_box.configure(state="disabled" if active else "readonly")
        self.stop_button.configure(state="normal" if self.monitoring else "disabled")
        self.update_interval_text()
        if render_slots:self.render()
        self.features.sync_runtime()

    def prepare_solver(self):
        with self._solver_lock:
            if self.solver:return self.solver
            if self._model_cache is None:self._model_cache=CaptchaSolver()
            if self._closing:
                raise Cancelled("程序正在退出")
            warmup = getattr(self._model_cache, "warmup", None)
            if warmup:
                warmup()
            return self._model_cache

    def start(self, context=None):
        if getattr(self, "booking_queue", None) and self.booking_queue.occupied:
            self.status.set("请先停止多任务预约")
            return
        if context is None and self._queue_after_stop("start"):
            return
        if self.busy or self.monitoring or self.submitting or self.login_process:
            return
        context=context or {}
        if context.get('mode') == 'scheduled' and not self.features.plan_account_allowed():
            self.status.set('账号已变化，请重新确认并启用预约计划')
            return
        if not self.test_mode and self.test_cancellations.has_pending(self.test_account()):
            test_status = self.test_cancellations.snapshot(self.test_account()).get('status')
            self.status.set(test_status if isinstance(test_status,str) and test_status else "测试订单正在等待取消或核对，请稍后开始")
            return
        self._run_test_minutes = self.test_minutes if self.test_mode else None
        self._test_successes.clear()
        self.run_deadline=context.get("deadline")
        self.task_mode = context.get("mode", "monitor")
        if self.test_mode and self.task_mode != "scheduled":
            self.task_mode = "test"
        self.last_poll_clock=None
        self.last_validation_clock=None
        self._monitor_wake_clock = None
        self._monitor_session_generation = None
        self._preflight_armed_day=None
        self._preflight_done_day=None
        self._keepalive_done_day=None
        scheduled = self.task_mode == "scheduled"
        entry = context.get("entry") or self.date.get()
        self.scheduled_rule = context.get("rules") if scheduled else None
        today = calendar_date.today()
        dates = ([today.isoformat(), (today + timedelta(days=1)).isoformat()]
                 if not scheduled and self.both_days.get() else [entry])
        has_times = self.badminton_mode() == "court" or any(self.task_times(day) for day in dates)
        if not self.client or not entry or not has_times:
            if scheduled:
                self.status.set("计划未就绪，请检查登录、入场日期和预约时段")
                return
            messagebox.showinfo("尚未就绪", "请登录、刷新场次并选择日期和时段。", parent=self)
            return
        try:
            seconds = parse_poll_seconds(self.poll_seconds_var.get())
            if self.features.notifications.get():
                validate_hook(self.hook.get().strip())
            if not scheduled:
                self.remember_selection()
                self.persist()
        except Exception as exc:
            self.failed(exc)
            return
        self.poll_seconds = seconds
        register_secrets(self.hook.get().strip(), self.secret.get().strip())
        if not scheduled:
            self.selection.priority = self.selected_priority()
        logger.info("开始自动预约 date=%s times=%s interval_seconds=%s priority=%s", entry,
                    sorted(self.task_times(entry)), seconds, self.task_rule(entry).get("priority", self.selection.priority))
        reuse_plan_preflight = (self.task_mode == "scheduled"
                                and self.features.take_plan_preflight(self.client, self.run_deadline))
        reuse_plan_warm = (self.task_mode == "scheduled"
                           and self.features.take_plan_warm(self.client, self.run_deadline))
        self.monitoring = True
        self.features.pause_order_display()
        self.generation += 1
        self.target_date = entry
        self.target_dates = dates
        self.completed_dates = set()
        self.slot_locks = {}
        self._tried_slots = set()
        self.features.stopped.clear()
        if self.features.tomorrow_first.get():self.target_dates.reverse()
        self._refresh_active_target_days()
        self.run_error = ""
        self.attempted_dates = set()
        self._round_outcomes = {}
        logger.info("监控日期 dates=%s", self.target_dates)
        self.cancel_event = threading.Event()
        self.task_started = time.monotonic()
        for day in self.target_dates:self.features.record_task(day,"waiting")
        self.features.snapshot()
        self.controls()
        self.initializing = True
        generation = self.generation
        client = self.client
        cancelled = self.cancel_event

        def progress(text):
            self.monitor_progress(generation, client, cancelled)(text)
            self.events.put((None, generation, text))

        def loaded(solver, error):
            if generation != self.generation or not self.monitoring:
                return
            if error:
                if not cancelled.is_set() and self.monitor_wait_seconds()>0:
                    start=self._booking_clock()
                    hour,minute=map(int,self.monitor_start_var.get().split(':'))
                    start=start.replace(hour=hour,minute=minute,second=0,microsecond=0)
                    for day in tuple(self.target_dates):
                        self.features.preflight_failed(client,day,start,error,'orders')
                if isinstance(error,RetryLater):
                    self.status.set(f"{error}，{self.poll_seconds} 秒后重新检查")
                    self.timer=self.after(self.poll_seconds*1000,begin_check)
                else:self.failed(error)
                return
            self.initializing = False
            self.features.last_login_check=time.monotonic()
            self.last_validation_clock=(time.time(),time.monotonic())
            self._monitor_session_generation = getattr(client.client, 'session_generation', None) if type(client) is Booking else None
            if self.monitor_wait_seconds() > 0:
                self._preflight_done_day=self.features.current_time().date().isoformat()
            self.solver = solver
            self.poll()

        def initialize():
            if type(client) is Booking:
                client.observer=self.features.observer_for(client)
                if not reuse_plan_preflight:
                    self.features.validate_client(client, progress=progress)
                if not reuse_plan_warm:
                    client.warm_hot_path()
            if cancelled.is_set():
                raise Cancelled("已停止启动检查")
            if self.solver is None and self._model_cache is None:
                progress("正在加载本地验证码模型…")
            return self.prepare_solver()

        def begin_check():
            if generation != self.generation or not self.monitoring or not self.initializing:
                return
            self.timer = None
            if self.wait_for_monitor_start(begin_check, preparing=True):
                return
            self.status.set("正在验证学校登录…" if type(client) is Booking else "正在准备自动预约…")
            if self.work(initialize, loaded) is False:
                self.timer=self.after(300,begin_check)
        self._begin_monitor_check = begin_check
        begin_check()

    def _booking_clock(self):
        moment = self.features.current_time()
        offset = getattr(getattr(self.client, "client", None), "server_offset_seconds", None)
        if isinstance(offset, (int, float)):
            return moment + timedelta(seconds=offset)
        return moment

    def monitor_wait_seconds(self, moment=None):
        if self.task_mode == "scheduled":
            return 0
        return monitor_wait_seconds(self.monitor_start_var.get(), moment or self._booking_clock())

    def wait_for_monitor_start(self, callback, preparing=False):
        seconds = self.monitor_wait_seconds()
        if seconds <= 0:
            return False
        day = self.features.current_time().date().isoformat()
        if seconds > 10:
            self._preflight_armed_day = day
        ready = (getattr(self, "_preflight_armed_day", None) == day
                 and getattr(self, "_preflight_done_day", None) != day)
        if ready and seconds <= 60 and not self.busy:
            if preparing:
                return False
            initialize = getattr(self, "_begin_monitor_check", None)
            if initialize:
                self.initializing = True
                initialize()
                return True
        keepalive_ready = (
            not preparing
            and type(self.client) is Booking
            and getattr(self, "_preflight_done_day", None) == day
            and getattr(self, "_keepalive_done_day", None) != day
        )
        if keepalive_ready and 2 < seconds <= 6 and not self.busy:
            self._keepalive_done_day = day
            client, generation = self.client, self.generation
            court = dict(getattr(client, "court", None) or {})
            budget = round(max(0.5, min(2.0, (seconds - 2.0) / 2)), 2)
            timeout = (min(1.5, budget), budget)
            def ping():
                if court.get("stadium_id") and court.get("venue_id") and court.get("category_id"):
                    config = client.api.get_venue_config(
                        int(court["stadium_id"]), int(court["venue_id"]), int(court["category_id"]), timeout=timeout
                    )
                    info = config.get("data", {}).get("info", {}) if isinstance(config, dict) else {}
                    if isinstance(config, dict) and config.get("status") == 1 and isinstance(info, dict):
                        client._remember_behavior(info)
            def pinged(_result, error):
                if error:
                    logger.debug("开抢前保活跳过（非致命）", exc_info=False)
                if generation == self.generation and self.monitoring:
                    if not self.wait_for_monitor_start(callback):
                        callback()
            if self.timer:
                self.after_cancel(self.timer)
                self.timer = None
            self.status.set(f"等待北京时间 {self.monitor_start_var.get()} 开始预约，可随时停止")
            if self.work(ping, pinged) is not False:
                return True
            self._keepalive_done_day = None
        self.status.set(f"等待北京时间 {self.monitor_start_var.get()} 开始预约，可随时停止")
        if self.timer:
            self.after_cancel(self.timer)
        if ready and seconds > 60:
            delay = seconds - 60
        elif keepalive_ready and seconds > 6:
            delay = seconds - 6
        else:
            delay = seconds
        self.timer = self.after(max(1, min(30000, int(delay * 1000))), callback)
        return True

    def stop(self, manual=True, pause_plan=True):
        self._queued_request = None
        self.queued_action = ""
        was_monitoring = self.monitoring
        self.cancel_event.set()
        self.draining = bool(self.busy and not self.submitting and
                             (self.draining or self.monitoring or self.initializing))
        self.initializing = False
        self.monitoring = False
        self.generation += 1
        self._sync_slot_locks()
        if hasattr(self,"features") and manual:
            self.features.paused_run=None
            if was_monitoring:self.features.event("task_stopped","任务手动停止")
            if pause_plan and self.features.plan.enabled:
                self.features.plan.enabled=False
                self.features.plan_status.set('计划已手动暂停，请重新启用后继续')
                try:self.persist()
                except Exception:self.status.set('计划暂停状态无法保存，请检查本地数据目录')
        logger.info("停止自动预约 in_flight=%s", self.submitting)
        if hasattr(self,"features") and self.target_dates:
            try:self.features.snapshot(stopped=manual)
            except Exception:self.status.set("任务停止状态无法保存，请检查数据目录")
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        self.status.set("正在停止，等待提交结果…" if self.submitting else
                        "已停止，等待当前请求结束；可刷新或重新开始" if self.draining else "已停止蹲守")
        self.controls()

    def later(self, error):
        network_failure=getattr(error,"network_failure",False) or str(error) in ("场次查询网络异常","预约预校验或验证码请求网络异常")
        if network_failure:self.network_failures += 1
        if self.network_failures>=3:self.features.event("network_down","连续网络异常")
        delay = min(300, self.poll_seconds * 2 ** min(5, max(0,self.network_failures-1))) if network_failure else self.poll_seconds
        logger.warning("暂时失败 type=%s next_query_seconds=%s", type(error).__name__, delay)
        reason = "场次查询网络异常" if network_failure else "场次查询暂时失败"
        if not network_failure:
            for keyword, label in (("未开放", "场馆尚未开放"), ("受限", "学校服务暂时受限"),
                                   ("验证码", "验证码校验暂未通过"), ("名额", "目标场次暂无名额"),
                                   ("已满", "目标场次已满")):
                if keyword in str(error):
                    reason = label
                    break
        self.status.set(f"{reason}，{delay} 秒后再次查询")
        if self.monitoring:
            if self.timer:self.after_cancel(self.timer)
            self.timer = self.after(delay * 1000, self.poll)

    def _refresh_active_target_days(self):
        """Snapshot non-empty, active target dates on the Tk thread for worker validation."""
        any_time = self.badminton_mode() == "court"
        self._active_target_days = tuple(
            day for day in self.target_dates
            if day not in self.completed_dates and day not in self.features.stopped
            and (any_time or bool(self.task_times(day)))
        )

    def poll(self):
        self.timer=None
        if self.monitoring and self._test_processing:
            self.timer = self.after(300, self.poll)
            return
        if not self.monitoring:
            return
        self.features.roll_dates()
        self._refresh_active_target_days()
        if self.run_deadline and self.features.current_time() > self.run_deadline:
            self.features.event("missed_plan","计划允许的等待窗口已结束")
            self.stop(manual=False); self.status.set("计划允许的等待窗口已结束")
            return
        if type(self.client) is Booking:
            retry_at = getattr(self.client.client, 'retry_not_before', 0)
            remaining = retry_at - time.monotonic() if isinstance(retry_at, (int,float)) else 0
            if remaining > 0:
                self.status.set('学校服务要求稍后重试，正在等待…')
                self.timer = self.after(max(1, min(1000, int(remaining * 1000) + 1)), self.poll)
                return
        if self.wait_for_monitor_start(self.poll):
            return
        if self.task_mode != "scheduled" and self.features.continuous.get() and self.target_dates and all(day in self.completed_dates or day in self.features.stopped for day in self.target_dates):
            self.timer = self.after(60000,self.poll)
            return
        generation = self.generation
        moment=(time.time(),time.monotonic())
        previous=getattr(self,'_monitor_wake_clock',None) or self.last_poll_clock
        self._monitor_wake_clock = moment
        validated=getattr(self,"last_validation_clock",None)
        validation_is_newer=bool(validated and (not previous or validated[1] > previous[1]))
        if validation_is_newer:
            previous=validated
        # A completed order check provides a newer resume baseline than the
        # preceding poll. Its duration must not itself trigger another check.
        grace=90 if validation_is_newer else 60
        resume_check=bool(previous and (moment[1]-previous[1]>max(grace,self.poll_seconds*3) or abs((moment[0]-previous[0])-(moment[1]-previous[1]))>5))
        client=self.client
        if type(client) is Booking:
            current_session = getattr(client.client, 'session_generation', None)
            resume_check = resume_check or (getattr(self, '_monitor_session_generation', current_session) != current_session)
            resume_check = resume_check or bool(validated and moment[1]-validated[1] >= 300)
            resume_check = resume_check or bool(self.network_failures and not validated)
        self.status.set("正在查询所选场次…")

        def done(slots, error):
            if generation != self.generation or not self.monitoring:
                return
            if error:
                if isinstance(error, RetryLater):
                    self.later(error)
                else:
                    self.failed(error)
                return
            if self.network_failures>=3:self.features.event("network_recovered","网络已恢复")
            self.features._login_expiry_resumed = None
            self.network_failures = 0
            self.last_poll_clock=(time.time(),time.monotonic())
            if resume_check and type(client) is Booking:
                self.features.last_login_check=time.monotonic()
                self.last_validation_clock=self.last_poll_clock
                self._monitor_session_generation = getattr(client.client, 'session_generation', None)
            self.slots = slots
            self.features.record(slots)
            self.attempted_dates = set()
            self._tried_slots.clear()
            self._round_outcomes = {}
            self.advance(generation)
            self.render()
        cancelled = self.cancel_event
        progress = self.monitor_progress(generation, client, cancelled)
        def query():
            progress("")
            if resume_check and type(client) is Booking:
                self.features.validate_client(client, progress=progress)
                self.last_validation_clock=(time.time(),time.monotonic())
                self._monitor_session_generation = getattr(client.client, 'session_generation', None)
            progress("")
            started = time.monotonic()
            scope = (generation, getattr(client, "STADIUM", None), getattr(client, "VENUE", None))
            prior = self._last_poll_start
            self._last_poll_start = (scope, started)
            interval = (started - prior[1]) * 1000 if prior and prior[0] == scope else None
            token = poll_interval_ms.set(interval)
            try:
                try:
                    return client.query()
                except AuthenticationExpired:
                    if type(client) is not Booking:raise
                    progress('正在恢复学校登录…')
                    self.features.validate_client(client, progress=progress, renew_expired=True)
                    progress('')
                    self.last_validation_clock=(time.time(),time.monotonic())
                    self._monitor_session_generation = getattr(client.client, 'session_generation', None)
                    return client.query()
            finally:
                poll_interval_ms.reset(token)
        if not self.work(query, done):
            self.timer=self.after(300,self.poll)

    def waiting_reasons(self, dates):
        """Describe the current successful query without treating missing data as capacity."""
        from policies import now, slot_start
        moment = now()
        reasons = set()
        for day in dates:
            if day in self.completed_dates or day in self.features.stopped:
                continue
            outcome = self._round_outcomes.get(day)
            if outcome:
                reasons.add(outcome)
                continue
            if day in self.attempted_dates:
                reasons.add("等待下一轮核对")
                continue
            times = self.task_times(day)
            if getattr(self.client, "multi", False) is True:
                times = set(times) - self.slot_locks.get(day,{}).keys()
            relevant = [slot for slot in self.slots if slot.date == day and slot.time in times]
            if not times:
                reasons.add("接口未返回匹配场次" if self.badminton_mode() == "court" else "未选择时段")
                continue
            if not relevant:
                reasons.add("接口未返回匹配场次")
                continue
            if type(self.client) is Booking:
                before_cutoff = [slot for slot in relevant if moment < slot_start(slot)-timedelta(minutes=self.features.policy.cutoff_minutes)]
                if not before_cutoff:
                    reasons.add("已到开场前截止时间")
                    continue
                eligible = [slot for slot in before_cutoff if self.features.policy.allows(slot, moment)]
                if not eligible:
                    reasons.add("备选时段尚未启用")
                    continue
            else:
                eligible = relevant
            for slot in eligible:
                if slot.occupation == "course":reasons.add("教学占用")
                elif slot.occupation == "closed":reasons.add("场次未开放")
                elif slot.occupation == "unknown":reasons.add("场次状态未知")
                elif slot.remaining <= 0:reasons.add("暂无名额")
                else:reasons.add("等待下一轮核对")
        order = ("预约尝试暂时失败", "本轮尝试已取消", "场次状态未知", "接口未返回匹配场次",
                 "暂无名额", "教学占用", "场次未开放", "备选时段尚未启用",
                 "已有订单未核销或状态待核对", "已到开场前截止时间", "未选择时段", "等待下一轮核对")
        labels = [reason for reason in order if reason in reasons]
        if len(labels) > 1:
            return "、".join("部分"+label for label in labels)
        return labels[0] if labels else "等待下一轮核对"

    def advance(self, generation):
        if generation != self.generation or not self.monitoring or self.busy or self.submitting:
            return
        if self.wait_for_monitor_start(self.poll):
            return
        dates = self.target_dates or [self.target_date]
        # 本地防重记录先过滤，每轮暂时失败的日期留到下一轮再试。
        for day in dates:
            if day in self.completed_dates or day in self.attempted_dates or day in self.features.stopped:
                continue
            try:
                sport_states = {}
                state = self.client.day_state(day) if isinstance(self.client, Booking) else None
                if not state and self.daily_limit():
                    sport_states = self.client.sport_locks(day)
                    state = bool(sport_states)
            except Exception as exc:
                self.failed(exc)
                if self.pending:
                    self.send_notices()
                return
            if state:
                uncertain = state == 'unknown' or 'unknown' in sport_states.values()
                if uncertain:
                    self._round_outcomes[day] = "已有订单未核销或状态待核对"
                    self.features.stopped.add(day)
                    self.features.record_pending_submissions(self.client, day)
                else:
                    self.completed_dates.add(day)
                reason = ('、'.join(f"{tm}（{'结果待核对' if value == 'unknown' else '有效预约'}）" for tm,value in sport_states.items()) if sport_states else '本地提交结果待核对' if state == 'unknown' else '本地已有成功预约')
                court = getattr(self.client, 'court', None)
                sport = court.get('project_name', '当前运动') if isinstance(court, dict) else '当前运动'
                logger.info("保留预约防重 date=%s sport=%s reason=%s", day, sport, reason)
                continue
            selected = self.task_rule(day)
            times = self.task_times(day)
            priority = selected.get("priority", self.selection.priority)
            multi = getattr(self.client,"multi",False) is True
            if self.badminton_mode() == "court" and not times:
                continue
            if multi:
                try:
                    self.slot_locks[day] = self.client.locked_times(day)
                except Exception as exc:
                    self.failed(exc)
                    return
                if any(self.slot_locks[day].get(tm) == 'unknown' for tm in times):
                    self.features.record_pending_submissions(self.client, day)
                times = set(times) - self.slot_locks[day].keys()
                times = {tm for tm in times if (day, tm) not in self._test_successes}
                if not times:
                    self.completed_dates.add(day)
                    continue
                times = {tm for tm in times if (day, tm) not in self._tried_slots}
                if not times:
                    continue
            if type(self.client) is Booking:
                from policies import slot_start, now
                relevant=[value for value in self.slots if value.date==day and value.time in times]
                if relevant and all(now()>=slot_start(value)-timedelta(minutes=self.features.policy.cutoff_minutes) for value in relevant):
                    self._round_outcomes[day] = "已到开场前截止时间"
                    self.features.stopped.add(day)
                    self.features.record_task(day,"stopped")
                    continue
            if type(self.client) is Booking:
                use_order = not (self.scheduled_rule and self.scheduled_rule.get("explicit_priority"))
                target = self.features.policy.choose(self.slots, day, times, priority, use_order=use_order)
                if self.badminton_mode() == "time" and target is not None and len(times) > 1 and not (use_order and target.time in self.features.policy.ordered):
                    from policies import prefer_roomier
                    pool = getattr(self.client, '_candidate_slots', ()) or self.slots
                    better = prefer_roomier(self.features.policy, self.slots, pool, day, times, priority, target)
                    if better is not None and better.time != target.time:
                        logger.info("时段余量择优 date=%s preferred=%s selected=%s", day, target.time, better.time)
                        target = better
            else:
                target = Selection(times, priority).candidate(self.slots, day)
            if target:
                if (type(self.client) is Booking and hasattr(self.client, "_query_at")
                        and time.monotonic() - self.client._query_at > 5):
                    logger.info("场次快照已过期，立即重新查询后预约 date=%s age_s=%.1f",
                                day, time.monotonic() - self.client._query_at)
                    if self.pending:
                        self.send_notices()
                    self.poll()
                    return
                if multi:
                    self._tried_slots.add((day,target.time))
                else:
                    self.attempted_dates.add(day)
                self.automatic(target, generation)
                return
        if all(day in self.completed_dates or day in self.features.stopped for day in dates):
            if self.task_mode != "scheduled" and self.features.continuous.get():
                self.status.set("当前目标日已完成或停止，请核对官方预约记录，等待跨日或下一计划")
                self.timer = self.after(60000,self.poll)
                if self.pending:self.send_notices()
                return
            self.stop(manual=False)
            self.features.snapshot(stopped=True)
            if all(day in self.completed_dates for day in dates):
                self.status.set("所选日期均已完成或已有防重记录，请核对官方预约记录")
            elif any(self._round_outcomes.get(day) == "已有订单未核销或状态待核对" for day in dates):
                self.status.set("存在未核销或状态待核对订单，已保留防重并停止对应日期")
            elif any(self._round_outcomes.get(day) == "已到开场前截止时间" for day in dates):
                remaining = [day for day in dates if day not in self.completed_dates]
                if all(self._round_outcomes.get(day) == "已到开场前截止时间" for day in remaining):
                    self.status.set("其余所选场次已到开场前截止时间，已停止尝试")
                else:
                    self.status.set("所选日期已完成或停止，部分场次已到截止时间")
            else:
                self.status.set("所选日期已完成或已停止，请核对官方预约记录")
        else:
            fast = (self.task_mode in ("scheduled", "monitor") and self.badminton_mode() == "time"
                    and getattr(self, "_scheduled_fast_retry", False))
            self._scheduled_fast_retry = False
            delay_ms = 250 if fast else self.poll_seconds * 1000
            self.status.set(f"{self.waiting_reasons(dates)}，{delay_ms / 1000 if fast else self.poll_seconds} 秒后再次查询")
            self.timer = self.after(delay_ms, self.poll)
        if self.pending:
            self.send_notices()

    @staticmethod
    def notice_key(slot):
        owner=getattr(slot,"notice_owner","")
        return "|".join((owner,slot.date,slot.time,slot.column_id)) if owner else slot.date

    @staticmethod
    def notice_identity(slot):
        return (getattr(slot,"notice_owner",""),slot.key)

    def save_notices(self, pending=None, queue=None):
        head = self.pending if pending is None else pending
        tail = self.notice_queue if queue is None else queue
        records = [{"hook": item[0], "secret": item[1], "slot": asdict(item[2]), "attempts":self.notice_states.get(self.notice_key(item[2]),(0,0))[0], "next_wall":time.time()+max(0,self.notice_states.get(self.notice_key(item[2]),(0,0))[1]-time.monotonic()) if self.notice_states.get(self.notice_key(item[2]),(0,0))[0]<5 else 0}
                   for item in ([head] if head else []) + tail]
        payload = dict(records[0]) if records else {}
        if records:
            payload["queue"] = records
        save("notification", payload)

    def enqueue_feishu_notice(self, slot, owner="", *, send=True):
        if not self.features.notifications.get():
            return False
        notice_slot = replace(slot, notice_owner=owner, confirmed_id="") if owner and hasattr(slot, "notice_owner") else slot
        existing = ([self.pending] if self.pending else []) + self.notice_queue
        if any(self.notice_key(item[2]) == self.notice_key(notice_slot) for item in existing):
            return False
        item = (self.hook.get().strip(), self.secret.get().strip(), notice_slot)
        if self.pending:
            self.notice_queue.append(item)
        else:
            self.pending = item
            self.notice_attempts = 0
        try:
            self.save_notices()
        except Exception:
            self.status.set("预约成功，待发通知暂未保存，请保持窗口开启。")
        self.status.set(f"预约成功 · {slot.date} {slot.time}，正在发送飞书通知")
        if send:
            self.send_notices()
        return True

    def automatic(self, slot, generation):
        if generation != self.generation or not self.monitoring:
            return
        if self.submitting:return
        if self.wait_for_monitor_start(self.poll):
            return
        if self.busy:
            self.defer_poll(generation)
            return
        self.features.pause_order_display()
        logger.info("发现目标名额 date=%s time=%s priority=%s", slot.date, slot.time, self.task_rule(slot.date).get("priority", self.selection.priority))
        self.submitting = True
        token=object()
        self._submission_token=token
        self.controls(render_slots=False)
        self.status.set(f"发现名额 · {slot.date} {slot.time}，正在自动识别验证码并预约")
        booking_client=self.client
        recovery_daily_limit = self.daily_limit(booking_client)
        test_minutes=self._run_test_minutes
        test_token=None
        from policies import SubmissionGuard
        cancel = SubmissionGuard(self.cancel_event, slot, self.features.stopped, self.features.policy, day_versions=self.features.day_versions) if type(self.client) is Booking else self.cancel_event
        if type(self.client) is Booking and self.task_mode != "scheduled":
            cancel = MonitorStartGuard(cancel, self.monitor_start_var.get(), self._booking_clock)

        def done(_result, error):
            if self._submission_token is not token:return
            self._submission_token=None
            self.submitting = False
            self.controls(render_slots=False)
            if error:
                unknown = False
                if self.daily_limit(booking_client):
                    try:
                        unknown = booking_client.slot_state(slot) == "unknown"
                    except Exception as state_error:
                        self.failed(state_error)
                        return
                    if unknown:
                        self.features.record_task(slot.date, 'unknown', owner=booking_client, slot=slot)
                elif type(booking_client) is Booking and not isinstance(error, (Cancelled, RetryLater)):
                    # With the daily limit off, statistics must not change which days stop.
                    self.features.record_uncertain_submission(booking_client, slot)
                if isinstance(error,Cancelled) and generation==self.generation and self.monitoring:
                    self._round_outcomes[slot.date] = "本轮尝试已取消"
                    if getattr(booking_client,"multi",False) is not True:self.attempted_dates.add(slot.date)
                    self.advance(generation)
                elif generation != self.generation or not self.monitoring:
                    self.status.set("已停止自动预约")
                elif unknown:
                    self.completed_dates.add(slot.date)
                    self.features.snapshot()
                    self.status.set(f"{slot.date} 提交结果待核对，该日停止尝试，继续其他日期")
                    self.advance(generation)
                elif isinstance(error, RetryLater):
                    from booking import CapacityFull
                    self._round_outcomes[slot.date] = "预约尝试暂时失败"
                    if self.task_mode in ("scheduled", "monitor") and self.badminton_mode() == "time" and isinstance(error, CapacityFull):
                        self._scheduled_fast_retry = True
                    if getattr(booking_client,"multi",False) is not True:self.attempted_dates.add(slot.date)
                    self.advance(generation)
                else:
                    self.failed(error)
                if self.pending:
                    self.send_notices()
                return
            # The run's explicit consent survives a stop while submission is in flight.
            if test_minutes is not None and type(booking_client) is Booking:
                self._test_successes.add((slot.date, slot.time))
                if not self.register_test_success(booking_client, slot, test_minutes, test_token):
                    self.stop(manual=False, pause_plan=False)
            # 即使停止期间已发送的订单成功返回，仍必须记录并发送成功通知。
            if getattr(booking_client,"multi",False) is True:
                self.slot_locks.setdefault(slot.date,{})[slot.time]="success"
                if self.client is booking_client:
                    self.features.orders.add_receipt(slot,booking_client.account)
                    self.features.orders.refresh(active_only=True)
            else:
                self.completed_dates.add(slot.date)
            if self.daily_limit(booking_client):
                self.completed_dates.add(slot.date)
                self.features.snapshot(stopped=not self.monitoring)
            self.features.record_task(slot.date,"success", owner=booking_client, slot=slot)
            owner=booking_client.account if type(booking_client) is Booking else getattr(booking_client,'account','')
            self.features.notify_success(slot,owner)
            if not self.features.notifications.get():
                self.status.set(f"预约成功 · {slot.date} {slot.time}（飞书通知关闭）")
                self.advance(generation)
                return
            notice_owner = booking_client.account if type(booking_client) is Booking else ""
            should_advance = generation == self.generation and self.monitoring
            self.enqueue_feishu_notice(slot, notice_owner, send=not should_advance)
            if should_advance:
                self.advance(generation)
        def perform():
            nonlocal test_token, slot
            # A worker may spend the rest of the allowed window checking a
            # captcha. Recheck at every prepare/submit boundary, including retry.
            def submit_allowed():
                self.monitor_progress(generation, booking_client, cancel)('')
                if self.run_deadline and self.features.current_time() >= self.run_deadline:
                    raise Cancelled('预约等待窗口已结束')
                return True
            if test_minutes is not None and type(booking_client) is Booking:
                test_token=self.test_cancellations.prepare(booking_client, slot, test_minutes, cancel_event=cancel)
                self._cancelled_test_submission(cancel)
            with (booking_client.fast_path() if type(booking_client) is Booking else nullcontext()):
                try:
                    if type(booking_client) is Booking and self.run_deadline is not None:
                        return booking_client.auto_book(slot, self.solver, cancel, submit_gate=submit_allowed)
                    return booking_client.auto_book(slot, self.solver, cancel)
                except PreSubmitAuthenticationExpired:
                    # Only a proven pre-submit authentication failure permits recovery.
                    if type(booking_client) is not Booking or booking_client.slot_state(slot) == 'unknown':raise
                    check = self.monitor_progress(generation, booking_client, cancel)
                    def progress(text):
                        check(text)
                        if self.run_deadline and self.features.current_time() >= self.run_deadline:
                            raise Cancelled('预约等待窗口已结束')
                    progress('正在恢复学校登录…')
                    self.features.validate_client(booking_client, progress=progress, renew_expired=True)
                    progress('')
                    day_state = booking_client.day_state(slot.date)
                    sport_states = booking_client.sport_locks(slot.date)
                    locked_times = booking_client.locked_times(slot.date)
                    if (day_state or 'unknown' in sport_states.values() or 'unknown' in locked_times.values()
                            or (recovery_daily_limit and sport_states) or slot.time in locked_times):
                        raise SafeError('登录恢复后发现已有预约或待核对订单，请核对官方记录')
                    fresh = next((item for item in booking_client.query() if item.key == slot.key), None)
                    progress('')
                    if fresh is None or fresh.remaining <= 0:
                        raise RetryLater('登录恢复后场次已变化，等待重新查询')
                    slot = fresh
                    def recovery_gate():
                        progress('')
                        return True
                    return booking_client.auto_book(slot, self.solver, cancel, submit_gate=recovery_gate)
        accepted=self.work(perform, done)
        if not accepted and self._submission_token is token:
            self._submission_token=None
            self.submitting=False
            self.attempted_dates.discard(slot.date)
            self._tried_slots.discard((slot.date,slot.time))
            self.controls(render_slots=False)
            self.defer_poll(generation)

    def register_test_success(self, client, slot, minutes, token):
        try:
            self.test_cancellations.register(client, slot, minutes, token=token)
            self.status.set("测试预约成功，将立即自动取消，请保持程序运行" if minutes == 0 else f"测试预约成功，将在 {minutes} 分钟后取消，请保持程序运行")
            return True
        except Exception:
            logger.exception("测试订单取消计划保存失败")
            self._test_error = "测试预约成功，但取消计划保存失败，请立即在官方记录核对并取消"
            self.status.set(self._test_error)
            return False

    def test_account(self):
        account = getattr(self.client, "account", "")
        return account if isinstance(account, str) else ""

    @staticmethod
    def _cancelled_test_submission(cancel):
        if cancel.is_set():
            raise Cancelled("测试预约已停止，未提交")

    def set_test_mode(self, enabled, minutes):
        if type(enabled) is not bool:
            raise SafeError("测试模式开关格式错误")
        minutes = parse_test_minutes(minutes)
        if self.busy or self.monitoring or self.submitting or self.login_process or self._test_processing or self.draining:
            raise SafeError("请先停止任务并等待当前操作结束后修改测试模式")
        self.test_mode, self.test_minutes = enabled, minutes
        self.settings["test_delay_configured"] = True
        self.persist()

    def test_mode_tick(self):
        self._test_timer = None
        if self._closing:
            return
        client = self.client
        if (type(client) is Booking and not self.busy and not self.submitting
                and not self.login_process and not self._test_processing
                and self.test_cancellations.next_action(client.account)):
            self._test_processing = True
            self.submitting = True
            self.controls(render_slots=False)
            self.status.set("正在核对测试预约，确认到期后自动取消…")
            def checked(result, error):
                self._test_processing = False
                self.submitting = False
                if self.client is client:
                    state = self.test_cancellations.snapshot(client.account)
                    message = "测试预约处理失败，请查看日志并刷新官方记录核对" if error else result.get('status','') if isinstance(result,dict) else ''
                    self._test_error = message if error or isinstance(result,dict) and result.get('cleanup_error') else ''
                    self.status.set(message or state['status'] or "测试预约处理完成，可以重新开始")
                    if isinstance(result,dict):
                        from dataclasses import replace
                        for entry in result.get('confirmed_cancellations',[]):
                            if entry.get('local_released') and not self.monitoring:
                                self.completed_dates.discard(entry['date'])
                                if (str(client.STADIUM),str(client.VENUE)) == (entry['stadium_id'],entry['venue_id']):
                                    self.slot_locks.get(entry['date'],{}).pop(entry['time'],None)
                            orders = self.features.orders
                            def cancelled(row):
                                return replace(row,state='cancelled',status_text='已取消') if row.order_id == entry['order_id'] and (not row.date or row.date==entry['date']) and (not row.time or row.time==entry['time']) else row
                            orders._official = tuple(cancelled(r) for r in orders._official)
                            orders._receipts = tuple(r for r in orders._receipts if not (r.date==entry['date'] and r.time==entry['time'] and r.stadium_id==entry['stadium_id'] and r.venue_id==entry['venue_id'] and r.area_id==entry['area_id']))
                            orders.records = orders._receipts + orders._official
                            orders.render()
                self.controls(render_slots=False)
            def process():
                result=self.test_cancellations.process_due(client)
                if isinstance(result,dict):
                    for entry in result.get('confirmed_cancellations',[]):
                        message = "学校已确认取消，正在核对当前订单与本地防重…"
                        self.test_cancellations.phase(client.account,message)
                        try:
                            client.release_test_order(entry,recent_order_limit=getattr(self, 'recent_order_limit', 5))
                            entry['local_released'] = True
                            result['status'] = "测试预约已取消，防重已清理，可以重新开始"
                        except Exception:
                            logger.exception("测试订单已取消，本地防重待核对")
                            result.update(cleanup_error=True,status="学校已确认取消，本地防重待核对，请刷新官方记录后再开始")
                        finally:
                            self.test_cancellations.phase(client.account,'')
                return result
            try:
                queued = self.work(process, checked)
            except Exception as error:
                checked(None,error)
            else:
                if queued is False:
                    checked(dict(status="当前任务繁忙，本次测试核对尚未开始"),None)
        elif self._test_processing and client:
            state = self.test_cancellations.snapshot(client.account)
            if state.get('status'):
                self.status.set(state['status'])
        self._test_timer = self.after(1000, self.test_mode_tick)

    def retry_notice(self):
        """用户主动重发当前待发项，重新开始其有限重试。"""
        if self.pending:
            self.notice_states.pop(self.notice_key(self.pending[2]), None)
        self.send_notices()

    def schedule_notices(self):
        if self.notice_timer:
            self.after_cancel(self.notice_timer)
            self.notice_timer = None
        if not self.features.notifications.get():return
        items = ([self.pending] if self.pending else []) + self.notice_queue
        due = [self.notice_states.get(self.notice_key(item[2]), (0, 0))[1] for item in items
               if self.notice_states.get(self.notice_key(item[2]), (0, 0))[0] < 5 and self.notice_key(item[2]) not in self.notice_active and self.notice_states.get(self.notice_key(item[2]), (0, 0))[1] != float("inf")]
        if due:
            delay = max(1, int((min(due) - time.monotonic()) * 1000 + .999))
            self.notice_timer = self.after(delay, self.send_notices)
        elif self.pending:
            self.retry_button.configure(state="normal")
            self.clear_notice_button.configure(state="normal")

    def send_notices(self):
        if self.notice_timer:
            self.after_cancel(self.notice_timer)
            self.notice_timer = None
        if not self.features.notifications.get():return
        if not self.pending:
            return
        if self.busy:
            self.notice_timer = self.after(1000, self.send_notices)
            return
        now = time.monotonic()
        ready = [item for item in [self.pending]+self.notice_queue
                 if self.notice_states.get(self.notice_key(item[2]),(0,0))[0] < 5
                 and self.notice_states.get(self.notice_key(item[2]),(0,0))[1] <= now
                 and self.notice_key(item[2]) not in self.notice_active]
        for original in ready:
            pending = (self.hook.get().strip(),self.secret.get().strip(),original[2])
            if self.pending is original:
                self.pending=pending
            else:
                self.notice_queue=[pending if item is original else item for item in self.notice_queue]
            day = self.notice_key(pending[2])
            attempts = self.notice_states.get(day,(0,0))[0]+1
            try:
                validate_hook(pending[0]); self.persist()
                self.notice_states[day]=(attempts,now+30)
                self.save_notices()
            except Exception:
                self.notice_states[day]=(attempts-1,now+30)
                self.status.set("通知配置或保存失败；预约继续独立运行。")
                continue
            register_secrets(pending[0],pending[1])
            def done(_result,error,item=pending,attempt=attempts):
                day=self.notice_key(item[2])
                if error:
                    delay=min(30*2**(attempt-1),240)
                    self.notice_states[day]=(attempt,time.monotonic()+delay if attempt<5 else float("inf"))
                    self.notice_attempts=attempt
                    self.status.set(f"预约已成功，飞书未确认接收（第 {attempt}/5 次）；可手动重发。")
                else:
                    remaining=[value for value in ([self.pending] if self.pending else [])+self.notice_queue if self.notice_identity(value[2]) != self.notice_identity(item[2])]
                    self.pending=remaining[0] if remaining else None
                    self.notice_queue=remaining[1:]
                    self.status.set((self.run_error+"；" if self.run_error else "")+"预约成功，飞书接口已确认接收通知")
                try:self.save_notices()
                except Exception:self.status.set("通知状态未保存，请核对官方记录和飞书。")
                self.retry_button.configure(state="normal" if self.pending else "disabled")
                self.clear_notice_button.configure(state="normal" if self.pending else "disabled")
                self.schedule_notices()
            self._notice_lane=day
            try:self.work(lambda item=pending:notify(*item),done)
            finally:self._notice_lane=False
        self.schedule_notices()

    def clear_notice(self):
        if not self.pending or self.busy:
            return
        if not messagebox.askyesno("清除待发通知", "请先核对飞书是否收到通知，以及官方预约记录。确定清除本条待发通知？此操作不会取消预约。", parent=self):
            return
        try:
            remaining = self.notice_queue[0] if self.notice_queue else None
            if remaining:
                self.save_notices(pending=remaining, queue=self.notice_queue[1:])
            else:
                save("notification", {})
        except Exception:
            self.status.set("未能清除待发记录，请检查本地数据目录权限。")
            return
        if self.notice_timer:
            self.after_cancel(self.notice_timer)
            self.notice_timer = None
        self.pending = self.notice_queue.pop(0) if self.notice_queue else None
        self.retry_button.configure(state="normal" if self.pending else "disabled")
        self.clear_notice_button.configure(state="normal" if self.pending else "disabled")
        self.status.set("待发通知已清除，预约记录保持不变。")

    def failed(self, error):
        logger.error("操作停止 type=%s reason=%s", type(error).__name__, error if isinstance(error, SafeError) else "未知异常")
        text = str(error) if isinstance(error,SafeError) else "操作失败"
        if self.monitoring and any(word in text for word in ("登录","认证","会话")):
            self.features.paused_run=dict(account=getattr(self.client,"account",None),dates=list(self.target_dates),completed=set(self.completed_dates),stopped=set(self.features.stopped),deadline=self.run_deadline,mode=self.task_mode,test_run=self._run_test_minutes is not None,scheduled_rule=self.scheduled_rule)
        self.stop(manual=False)
        if isinstance(error, AuthenticationExpired):
            self.features.defer_login_expiry(self.client)
        else:
            self.features.event("error",text)
        text = ('场馆请求未完成，登录状态待确认' if isinstance(error, AuthenticationExpired)
                else str(error) if isinstance(error, SafeError) else "操作失败，请检查网络或重新登录后重试。")
        self.run_error = text
        self.status.set(text)

    def exit_app(self):
        if self.runtime:self.runtime.settings["close_to_tray"]=False
        self.close()

    def close(self):
        if self.submitting:
            messagebox.showinfo("预约提交中", "请等待预约接口返回结果后再关闭。", parent=self)
            return
        pending_test = self.test_cancellations.has_pending(self.test_account())
        if pending_test and not (self.runtime and self.runtime.settings.get("close_to_tray")):
            if not messagebox.askyesno("测试订单尚待取消", "退出后自动取消将暂停。重新打开本软件并登录原账号后继续核对。确定退出？", parent=self, default="no"):
                return
        if self.runtime and not self.runtime.request_close():
            return
        self._closing=True
        if self._test_timer:
            self.after_cancel(self._test_timer)
            self._test_timer=None
        if self.drain_timer:
            self.after_cancel(self.drain_timer);self.drain_timer=None
        reminder_session=self.features._reminder_session
        self.features._reminder_session=None
        if self.login_timer:
            self.after_cancel(self.login_timer);self.login_timer=None
        from process_lifecycle import stop_owned_process
        if not stop_owned_process(self.login_process):
            self._closing=False
            self.drain_timer=self.after(80,self._drain)
            self.features._reminder_session=reminder_session
            self.login_timer=self.after(500,self.check_login)
            self.status.set('登录子进程尚未结束，请稍后重试退出')
            return
        self.login_process=None
        self.stop(pause_plan=False)
        close_model = getattr(self._model_cache, "close", None)
        if close_model:
            close_model()
        if self.notice_timer:
            self.after_cancel(self.notice_timer)
            self.notice_timer = None
        try:
            self.persist()
        except Exception:
            pass
        if self.log_window is not None and self.log_window.winfo_exists():
            self.log_window.close()
        self.features.close()
        if self.runtime:
            self.runtime.close()
        logger.info("软件窗口关闭")
        self.destroy()


if __name__ == "__main__":
    configure_logging()
    from runtime_platform import SingleInstance, WindowsRuntime
    from runtime_view import RuntimePanel
    instance = SingleInstance()
    if instance.acquire():
        app = App()
        runtime = WindowsRuntime(app, actions={"orders":lambda:app.tabs.select(2), "logs":app.show_logs, "pause":app.stop, "resume":app.start, "exit":app.exit_app}, instance=instance)
        app.runtime = runtime
        app.features.sync_runtime()
        RuntimePanel(app.features.pages["系统设置"],runtime).pack(fill="x",padx=12,pady=12)
        app.features.prepare_channels()
        runtime.on_launch()
        app.mainloop()
