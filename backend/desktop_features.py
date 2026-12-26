"""Optional desktop controls. All widget access stays in Tk's thread."""
from datetime import timedelta
from pathlib import Path
import json
import os
import queue
import re
import time
import tkinter as tk
from tkinter import ttk, messagebox
from auth import load, save
from platform_support import data_root
from policies import SlotPolicy, now
from scheduling import Plan
from statistics_store import StatisticsStore
from booking import RetryLater

# Bound running jobs only; never use this duration to authorize a late start.
PLAN_RUN_LIMIT = timedelta(minutes=15)


class NetworkWait(RetryLater):
    network_failure=True


class ScrollPage(ttk.Frame):
    def __init__(self,parent):
        super().__init__(parent)
        self.canvas=tk.Canvas(self,highlightthickness=0,background="#f3f6fa")
        bar=ttk.Scrollbar(self,command=self.canvas.yview)
        bar.pack(side="right",fill="y")
        self.canvas.pack(side="left",fill="both",expand=True)
        self.canvas.configure(yscrollcommand=bar.set)
        self.content=ttk.Frame(self.canvas)
        item=self.canvas.create_window((0,0),window=self.content,anchor="nw")
        self.content.bind("<Configure>",lambda e:self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",lambda e:self.canvas.itemconfigure(item,width=e.width))
        self.content.bind("<FocusIn>",self.reveal,add="+")

    def reveal(self,event):
        widget=event.widget
        try:
            top=widget.winfo_rooty()-self.content.winfo_rooty()
            height=max(1,self.content.winfo_height())
            visible_top=self.canvas.canvasy(0)
            visible_bottom=visible_top+self.canvas.winfo_height()
            if top<visible_top:self.canvas.yview_moveto(top/height)
            elif top+widget.winfo_height()>visible_bottom:self.canvas.yview_moveto((top+widget.winfo_height()-self.canvas.winfo_height())/height)
        except tk.TclError:pass


class DesktopFeatures:
    def __init__(self, app, tabs, pages):
        self.app, self.tabs, self.pages = app, tabs, pages
        try:self.policy = SlotPolicy(**app.settings.get("slot_policy", {}))
        except (TypeError,ValueError):self.policy=SlotPolicy()
        self.stopped = set()
        self.day_versions = {}
        self.preflight_done = set()
        self.preflight_refresh_done = set()
        self.warm_done = set()
        self.keepalive_done = set()
        self._plan_warmed = None
        self.paused_run = None
        self.last_login_check = 0
        self.warming = False
        self.recovery_attempted=False
        self.event_times = {}
        self.reconciliations=queue.Queue()
        self._reminder_session=None
        self._renewed_reminder_sessions=queue.Queue()
        self._last_reminder_check = None
        self._reminder_check_key = None
        self._reminder_notice = None
        self.day_times = app.settings.get("day_times", {})
        if not isinstance(self.day_times,dict):self.day_times={}
        try:self.plan = Plan(app.settings.get("plan"))
        except (TypeError,ValueError):self.plan=Plan()
        self.completed_plans = set(app.storage_load("task_snapshot").get("completed_plans", []))
        self.recovery = app.storage_load("task_snapshot")
        self.timer = None
        self.store = None
        self._stats_snapshot=(False,None,'')
        self.preview = None
        self._build_plan(pages["预约计划"])
        self._build_stats(pages["数据统计"])
        self._build_settings(pages["系统设置"])
        from notification_channels import NotificationHub
        from notification_channels_view import NotificationChannelsView
        from types import SimpleNamespace
        self.windows_ready=False
        self.channel_hub=NotificationHub(data_root()/'notification-channels.sqlite3',storage=SimpleNamespace(load=app.storage_load,save=app.storage_save),windows_provider=self.windows_notice)
        NotificationChannelsView(pages['系统设置'],self.channel_hub,on_changed=self.prepare_channels).pack(fill='x',padx=12,pady=12)
        from event_notifications import EventNotifier
        from event_notifications_view import EventNotificationsView
        self.event_notifier=EventNotifier(data_root()/"event-notifications.sqlite3")
        self.feishu_master=self.notifications.get()
        self.event_notifier.set_enabled(self.feishu_master)
        EventNotificationsView(pages["系统设置"],self.event_notifier).pack(fill="x",padx=12,pady=12)
        from stats_view import StatsView
        for child in pages["数据统计"].winfo_children():child.destroy()
        self.stats_view=StatsView(pages["数据统计"],self.get_store,lambda:getattr(app.client,"account",""),
                                  app.background,venue_provider=self.statistics_venue)
        self.stats_view.pack(fill="both",expand=True)
        from reminders import ReminderService
        self.reminders=ReminderService(data_root()/"reminders.sqlite3")
        self.reminders.extra_sender=self.extra_reminder
        self.reminders.channel_enabled=self.reminder_channel_enabled
        self.reminders.booking_factory=self.new_reminder_booking
        self.reminders.account_provider=self.reminder_account
        self.channel_hub.set_reminder_guards(self.reminders.delivery_guard,self.reminders.local_delivery_guard)
        ttk.Button(pages["运行日志"], text="打开运行日志 / 成功记录 / 异常", command=app.show_logs).pack(anchor="w", padx=16, pady=16)
        try:
            from orders_view import OrdersView
            self.orders = OrdersView(pages["我的预约"], lambda: app.client, app.background, reader_factory=self.orders_reader, history_load=app.storage_load, query_allowed=self.orders_priority_reason)
            self.orders.on_reconciled=self.apply_reconciliation
            self.orders.pack(fill="both", expand=True)
        except ImportError:
            ttk.Label(pages["我的预约"], text="订单模块尚未安装").pack()
        try:
            from identity_view import IdentityPanel
            self.identity = IdentityPanel(pages["系统设置"], on_session_changed=self.session_changed, on_status=self.identity_status_changed)
            self.identity.pack(fill="x", padx=12, pady=12)
        except ImportError:
            self.identity = None
        self.timer = app.after(1000, self.tick)

    def orders_priority_reason(self):
        app = self.app
        if app.monitoring:
            return "自动预约监控中"
        if app.submitting:
            return "预约或取消操作处理中"
        tasks = getattr(app, "booking_queue", None)
        if tasks and tasks.occupied:
            return "多任务队列预约中"
        if self.plan.enabled:
            upcoming = self.pending_plan()
            if upcoming:
                when, _ = upcoming
                moment = self.current_time()
                if when - timedelta(minutes=self.plan.preflight_minutes) <= moment < self.plan.trigger_end(when):
                    return "预约计划预检或执行时段内"
        return ""

    def take_plan_preflight(self, client, deadline):
        verified = getattr(self, "_plan_validation", None)
        self._plan_validation = None
        if not verified or deadline is None:
            return False
        old_client, generation, scope, key, wall, monotonic = verified
        age = time.monotonic() - monotonic
        wall_age = (self.current_time() - wall).total_seconds()
        expected = deadline - PLAN_RUN_LIMIT
        return (old_client is client and generation == self.app.generation
                and scope == (getattr(client, 'STADIUM', None), getattr(client, 'VENUE', None))
                and key == expected.isoformat()
                and 0 <= age <= 90 and abs(age - wall_age) <= 5)

    def take_plan_warm(self, client, deadline):
        warmed = getattr(self, "_plan_warmed", None)
        self._plan_warmed = None
        if not warmed or deadline is None:
            return False
        old_client, generation, scope, key, wall, monotonic = warmed
        age = time.monotonic() - monotonic
        wall_age = (self.current_time() - wall).total_seconds()
        expected = deadline - PLAN_RUN_LIMIT
        return (old_client is client and generation == self.app.generation
                and scope == (getattr(client, 'STADIUM', None), getattr(client, 'VENUE', None))
                and key == expected.isoformat()
                and 0 <= age <= 45 and abs(age - wall_age) <= 5)

    def pause_order_display(self):
        reason = self.orders_priority_reason()
        if reason and hasattr(self, "orders"):
            self.orders.pause_for_booking(reason)

    def orders_reader(self, booking, *, active_only=False, cached=False):
        # Capture immutable credentials on the Tk thread. This private HTTP
        # session never changes the booking client's stadium context or lock.
        snapshot = self._reminder_session
        generation = self.app.generation
        cache_name = 'orders-history-' + booking.account
        recent_limit = self.app.recent_order_limit
        try:
            saved = self.app.storage_load(cache_name) or {}
        except (OSError, ValueError, TypeError):
            saved = {}
        details = dict(saved.get('details', {})) if isinstance(saved.get('details'), dict) else {}
        def read(progress, on_records):
            from orders import fetch_orders, OrdersError
            from xdty_booking.api import ApiClient, XdtyApi
            if not snapshot or snapshot.account != booking.account:
                raise OrdersError('expired','请先验证学校登录后刷新官方记录')
            client = ApiClient()
            try:
                client.set_session_token(snapshot.sid)
                if hasattr(self.app, 'test_cancellations'):
                    self.app.test_cancellations.restore_order_links(booking)
                result = fetch_orders(XdtyApi(client,snapshot.uid),progress=progress,on_records=on_records, include_qr=True,
                                    monitor_ids=set() if active_only else None,
                                    saved_history=None if active_only else details,
                                    reuse_saved=not active_only,
                                    recent_order_limit=None if active_only else recent_limit,
                                    unlock_ids=() if cached or active_only else booking.order_unlock_candidates())
                if result.complete and not active_only:
                    if progress: progress('正在保存已查询的历史记录…')
                    # Commit only on the Tk callback after generation/account checks.
                    read.save_history = lambda: self.app.storage_save(cache_name, {'details': details})
                return __import__("dataclasses").replace(result, history_omitted=True) if cached else result
            finally:
                client.session.close()
        read.safe_to_unlock = lambda: (self.app.generation == generation and
            self.app.client is booking and not self.app.monitoring and
            not self.app.submitting and not self.app.busy and not self.app._closing)
        return read

    def identity_status_changed(self, status):
        if self.app._closing:
            return
        pending = getattr(self, '_login_expiry_check', None)
        self._login_expiry_check = None
        if pending is not None and self._current_login_expiry(pending):
            if status.state == 'valid':
                self._login_expiry_verified = pending[0]
                self.app.run_error = ''
                self.app.status.set('登录有效，场次获取失败，请刷新场次后重试')
            else:
                labels = {'expired':'登录已失效，请重新登录后重试',
                          'network':'登录状态暂未确认，网络验证失败，请稍后验证或刷新',
                          'invalid':'登录状态暂未确认，验证响应异常，请稍后验证',
                          'missing':'尚未登录，请登录后刷新场次',
                          'changed':'账号已变化，请核对当前账号后刷新场次'}
                text = labels.get(status.state, '登录状态暂未确认，请稍后验证或刷新')
                self.app.run_error = text
                self.app.status.set(text)
                if status.state == 'expired':
                    self.event('login_expired', '登录失效，请重新扫码认证')
        if status.state == 'valid':
            self.app.account.configure(text='登录有效')
        elif status.state in ('expired', 'invalid', 'missing', 'changed', 'network'):
            self.app.account.configure(text=status.label)

    def _current_login_expiry(self, pending, *, check_deadline=True):
        owner, generation, panel, fingerprint, deadline, http, session_generation = pending
        app = self.app
        session = panel.manager.session
        return (not app._closing and app.client is owner and app.generation == generation
                and self.identity is panel and (not check_deadline or time.monotonic() < deadline)
                and getattr(owner, 'client', None) is http
                and getattr(http, 'session_generation', None) == session_generation
                and fingerprint == (session.get('sid'), session.get('uid')))

    def defer_login_expiry(self, owner):
        """Let an identity check and authorized renewal settle before claiming expiry."""
        panel = self.identity
        if panel is None or self.app._closing or self.app.client is not owner:
            return
        session = panel.manager.session
        from booking import Booking
        if type(owner) is Booking and (str(getattr(owner.api, '_uid', '')) != str(session.get('uid', ''))
                or getattr(owner.client, '_session_token', None) != session.get('sid')):
            return
        http = getattr(owner, 'client', None)
        pending = (owner, self.app.generation, panel,
                   (session.get('sid'), session.get('uid')), time.monotonic() + 30,
                   http, getattr(http, 'session_generation', None))
        self._login_expiry_check = pending

        def verify():
            if getattr(self, '_login_expiry_check', None) is not pending:
                return
            if not self._current_login_expiry(pending):
                self._login_expiry_check = None
                return
            if self.app.login_process:
                self.app.after(150, verify)
            elif not panel.busy:
                panel.validate()
            # The in-flight panel result reaches identity_status_changed on Tk.

        def expire():
            if getattr(self, '_login_expiry_check', None) is pending:
                self._login_expiry_check = None
                if self._current_login_expiry(pending, check_deadline=False):
                    text = '登录验证未完成，场馆请求已停止，请稍后验证或刷新'
                    self.app.run_error = text
                    self.app.status.set(text)

        self.app.after(500, verify)
        self.app.after(30000, expire)

    @staticmethod
    def _account(value):
        return value if isinstance(value, str) and value else None

    def plan_account_allowed(self):
        owner = self._account(getattr(self.plan, 'account', None))
        current = self._account(getattr(getattr(self.app, 'client', None), 'account', None))
        return not owner or owner == current

    def account_changed(self, previous, current):
        """Invalidate account-owned presentation and keep plan consent scoped."""
        previous, current = self._account(previous), self._account(current)
        owner = self._account(getattr(self.plan, 'account', None))
        changed = False
        if not owner:
            saved = self.app.storage_load('task_snapshot') or {}
            owner = (self._account(self.app.settings.get('selection_account'))
                     or self._account(saved.get('account')) or previous or current)
            if owner:
                self.plan.account = owner
                changed = True
        if self.plan.enabled and (not current or owner != current):
            self.plan.enabled = False
            self.plan.authorized_at = None
            self.plan_status.set('账号已变化，计划已暂停，请重新确认并启用')
            changed = True
        if previous != current:
            self.app.cancel_event.set()
            self.app.generation += 1
            self.paused_run = None
            self._plan_validation = None
            self._plan_warmed = None
            self.preflight_done.clear()
            self.preflight_refresh_done.clear()
            self.warm_done.clear()
            self.keepalive_done.clear()
            self.recovery_attempted = bool(previous)
            if previous or owner != current:
                self.completed_plans.clear()
            self.stopped.clear()
            self.app.completed_dates.clear()
            self.app.slot_locks.clear()
            self.app._tried_slots.clear()
            if previous or owner != current:
                self.app.target_dates = []
                self.app.slots = []
                self.app.date.set('')
            self.orders.clear_account()
            self.clear_reminder_notice()
            self.stats_view.generation += 1
            self.stats_view.show('')
            self._stats_snapshot = (self.stats_enabled.get(), self.store, current or '')
        if changed:
            try:
                self.app.persist()
            except (OSError, ValueError):
                self.plan_status.set('计划账号状态无法保存，请核对数据目录后重新启用')

    def session_changed(self):
        if self.app._closing:return
        session=self.app.storage_load('session')
        fingerprint=(session.get('sid'),session.get('uid'))
        if self.app.client and fingerprint==self.app.loaded_session:
            self.app.account.configure(text='登录有效')
            if getattr(self, '_login_expiry_verified', None) is self.app.client:
                self._login_expiry_verified = None
                if getattr(self, '_login_expiry_resumed', None) is self.app.client:
                    self.app.status.set('登录有效，场馆接口状态仍异常，请稍后刷新或重新开始')
                    return
                self._login_expiry_resumed = self.app.client
            self.resume_paused()
            return
        if self.app.monitoring and self.paused_run is None:
            self.paused_run=dict(account=getattr(self.app.client,'account',None),dates=list(self.app.target_dates),completed=set(self.app.completed_dates),stopped=set(self.stopped),deadline=self.app.run_deadline,mode=self.app.task_mode,test_run=self.app._run_test_minutes is not None,scheduled_rule=self.app.scheduled_rule)
        self._reminder_session=None
        self.app.stop(manual=False)
        if self.app.submitting:
            self.app.account.configure(text='登录已更新，等待原在途订单返回后切换')
            self.app.after(100,self.session_changed)
            return
        self.app._session()
        if not self.resume_paused():self.app.refresh()
        if hasattr(self, "orders"):
            self.orders.open_cached()

    def resume_paused(self):
        saved=self.paused_run;app=self.app
        if not saved:return False
        if saved.get("test_run") and not app.test_mode:return False
        self.paused_run=None
        if not self.plan.enabled and saved.get("mode") == "scheduled":return False
        if saved.get("mode") == "scheduled" and not self.plan_account_allowed():return False
        if self.plan.enabled and saved.get("mode") != "scheduled":return False
        if not app.client or saved['account']!=getattr(app.client,'account',None):return False
        if any(day<now().date().isoformat() for day in saved['dates']):return False
        if app.run_deadline and now()>app.run_deadline:return False
        self.start_saved(saved, saved["dates"], saved.get("deadline"))
        if app.monitoring:
            app.target_dates=saved['dates'];app.completed_dates.update(saved['completed']);self.stopped.update(saved['stopped'])
            return True
        return False

    def validate_client(self, client, progress=None, target_days=None, queue_courts=None, *, renew_expired=False):
        if progress:progress("正在验证学校登录…")
        from identity import IdentityManager
        from types import SimpleNamespace
        manager = IdentityManager(storage=SimpleNamespace(load=self.app.storage_load,save=self.app.storage_save))
        if renew_expired:
            from booking import SafeError
            if not manager.preferences.get('auto_login'):
                raise SafeError('登录已失效，请重新登录学校账号')
            renewed = manager.renew(client)
            if renewed.state != 'local':
                if renewed.state == 'network':raise NetworkWait(renewed.label)
                raise SafeError(renewed.label)
        status = manager.validate(client, force=True)
        if progress:progress("正在验证学校登录…")
        if not renew_expired and status.state == "expired" and manager.preferences.get("auto_login"):
            manager.renew(client)
            if progress:progress("正在验证学校登录…")
            status = manager.validate(client, force=True)
        if status.state != "valid":
            from booking import SafeError, RetryLater, AuthenticationExpired
            if status.state=='network':raise NetworkWait(status.label)
            if status.state=='expired':raise AuthenticationExpired(status.label)
            raise SafeError(status.label)
        if progress:progress("正在核对官方预约…")
        snapshot=self._reminder_session
        if snapshot and snapshot.account==client.account:
            from reminder_context import ReminderSession
            self._renewed_reminder_sessions.put((snapshot,ReminderSession(manager.session['sid'],str(manager.session['uid']),client.account)))
        try:
            if hasattr(self.app, 'test_cancellations'):
                self.app.test_cancellations.restore_order_links(client)
            if target_days is None and getattr(self.app, 'monitoring', False):
                active_days = getattr(self.app, '_active_target_days', None)
                if active_days is not None:
                    target_days = tuple(active_days)
                elif getattr(self.app, 'target_dates', None):
                    target_days = tuple(self.app.target_dates)
            recent_limit = getattr(self.app, 'recent_order_limit', 5)
            if type(recent_limit) is not int or recent_limit < 1:
                recent_limit = None
            extra = {}
            if queue_courts is not None:extra['queue_courts'] = queue_courts
            first_page = manager.take_first_page(client)
            if first_page is not None:extra['first_page'] = first_page
            reconciliation = client.reconcile_monitor(
                progress,
                target_days=target_days,
                scope_current_sport=True,
                recent_order_limit=recent_limit,
                **extra,
            )
            if not reconciliation.snapshot.complete:
                from booking import RetryLater
                raise RetryLater("官方记录分页不完整，等待核对后继续")
            owner = getattr(self.app, 'client', None)
            if (owner is not client and getattr(owner, 'account', None) == client.account
                    and getattr(owner, 'api', None) is client.api):
                owner._monitor_order_states = dict(client._monitor_order_states)
        except Exception as error:
            if getattr(error,'kind',None)=='offline':
                from booking import RetryLater
                raise NetworkWait("官方记录暂不可读，已保留任务") from None
            raise
        self.reconciliations.put((client.account,reconciliation))
        return status

    def apply_reconciliation(self,result):
        from booking import Slot
        app=self.app
        account=getattr(app.client,'account','')
        queue = getattr(app, "booking_queue", None)
        snapshot = result.snapshot
        if queue is not None and snapshot.complete and not snapshot.history_omitted:
            from diagnostics import logger
            conflicted = {row.order_id for row in snapshot.records if row.state != "cancelled"}
            for row in snapshot.records:
                if row.state == "cancelled" and row.order_id and row.order_id not in conflicted:
                    try:
                        queue.engine.cancel_receipt(account, row)
                    except Exception:
                        logger.exception("取消后的队列执行记录更新失败")
        for order in result.confirmed:
            if getattr(app.client,"multi",False) is not True:app.completed_dates.add(order.date)
            self.record_task(order.date,'success', slot=order)
            self.notify_success(order,account)
            if not self.notifications.get():continue
            value=Slot(order.date,order.time,0,'',order.area_id,order.venue,'',order.week,0,_confirmed=True,notice_owner=account,venue=order.venue)
            existing=([app.pending] if app.pending else [])+app.notice_queue
            if any(app.notice_key(item[2])==app.notice_key(value) for item in existing):continue
            item=(app.hook.get().strip(),app.secret.get().strip(),value)
            if app.pending:app.notice_queue.append(item)
            else:app.pending=item
        if result.confirmed:
            try:app.save_notices()
            except Exception:app.status.set('官方已确认成功，但通知记录未保存，请人工核对')
            app.send_notices()
        app.render()

    def _default_once_time(self):
        moment = now()
        try:
            hour, minute = map(int, str(self.plan.open_time or "07:00").split(":"))
        except (ValueError, TypeError):
            hour, minute = 7, 0
        candidate = moment.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= moment:
            candidate += timedelta(days=1)
        return candidate.strftime("%Y-%m-%dT%H:%M")

    def _build_plan(self, page):
        box = ttk.Frame(page, padding=16)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="预约计划（北京时间）", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(box, text="每天 07:00 开放预约，可自定义开始时间。计划按所设时间执行，电脑和程序需要保持运行。", wraplength=560).pack(anchor="w", pady=8)
        self.mode = tk.StringVar(value=self.plan.mode)
        self.once = tk.StringVar(value=self.plan.once or self._default_once_time())
        self.open_time = tk.StringVar(value=self.plan.open_time)
        self.weekdays = tk.StringVar(value=",".join(str(x+1) for x in self.plan.weekdays))
        self.offset = tk.StringVar(value=str(self.plan.entry_offset))
        self.preflight = tk.StringVar(value=str(self.plan.preflight_minutes))
        self.exceptions = tk.StringVar(value=",".join(k+"="+("1" if v else "0") for k,v in self.plan.exceptions.items() if isinstance(v,bool)))
        for label, var, choices in [("类型",self.mode,["once","weekly"]),("一次时间 YYYY-MM-DDTHH:MM",self.once,None),("每周操作时刻 HH:MM",self.open_time,None),("入场星期 1–7（逗号分隔）",self.weekdays,None),("入场日期相对操作日天数",self.offset,None),("提前检查登录（分钟）",self.preflight,None),("日期例外 YYYY-MM-DD=1或0",self.exceptions,None)]:
            row = ttk.Frame(box); row.pack(fill="x", pady=3)
            ttk.Label(row,text=label,width=36).pack(side="left")
            widget = ttk.Combobox(row,textvariable=var,values=choices,state="readonly",width=24) if choices else ttk.Entry(row,textvariable=var,width=28)
            widget.pack(side="left",fill="x",expand=True)
        actions=ttk.Frame(box); actions.pack(fill="x",pady=8)
        ttk.Button(actions,text="保存并启用计划",command=self.enable_plan).pack(side="left")
        ttk.Button(actions,text="关闭计划",command=self.disable_plan).pack(side="left",padx=8)
        ttk.Button(actions,text="预览未来七天",command=self.preview_plan).pack(side="left")
        ttk.Button(box,text="核对并恢复上次中断任务",command=self.restore).pack(anchor="w",pady=4)
        rule=ttk.LabelFrame(box,text="按入场星期 / 日期设置独立时段",padding=8);rule.pack(fill="x",pady=4)
        self.rule_day=tk.StringVar(value="1")
        self.rule_times=tk.StringVar(value=",".join(sorted(self.app.selection.times)))
        self.rule_priority=tk.StringVar(value="latest")
        self.rule_rest=tk.BooleanVar(value=False)
        for label,var in [("星期1–7或日期YYYY-MM-DD",self.rule_day),("明确允许的时段（逗号分隔）",self.rule_times)]:
            ttk.Label(rule,text=label).pack(anchor="w");ttk.Entry(rule,textvariable=var).pack(fill="x")
        ttk.Combobox(rule,textvariable=self.rule_priority,values=("latest","earliest"),state="readonly").pack(anchor="w",pady=3)
        ttk.Checkbutton(rule,text="该日休息",variable=self.rule_rest).pack(anchor="w")
        ttk.Button(rule,text="保存该日规则（日期高于星期）",command=self.save_day_rule).pack(anchor="w")
        self.plan_status=tk.StringVar(value="计划已启用" if self.plan.enabled else "计划关闭")
        ttk.Label(box,textvariable=self.plan_status,wraplength=560).pack(anchor="w")
        self.preview=tk.Text(box,height=7,wrap="word",state="disabled")
        self.preview.pack(fill="both",expand=True,pady=8)

    def read_plan(self):
        from datetime import datetime
        weekdays=[int(x.strip())-1 for x in self.weekdays.get().split(",") if x.strip()]
        if any(x not in range(7) for x in weekdays): raise ValueError()
        datetime.strptime(self.open_time.get(),"%H:%M")
        datetime.fromisoformat(self.once.get())
        offset=int(self.offset.get()); preflight=int(self.preflight.get())
        if offset not in (0,1) or not 0<=preflight<=120: raise ValueError()
        exceptions={}
        for text in self.exceptions.get().split(","):
            if text.strip():
                day,value=text.strip().split("="); datetime.strptime(day,"%Y-%m-%d")
                if value not in ("0","1"): raise ValueError()
                exceptions[day]=value=="1"
        exceptions={**{key:value for key,value in self.plan.exceptions.items() if isinstance(value,dict)},**exceptions}
        return Plan(dict(enabled=True,mode=self.mode.get(),once=self.once.get(),weekdays=weekdays,open_time=self.open_time.get(),entry_offset=offset,preflight_minutes=preflight,exceptions=exceptions,weekly_rules=self.plan.weekly_rules,
                         weekly_priority=self.plan.weekly_priority,court=self.plan.court,
                         once_lobby=self.mode.get() == "once", account=getattr(self.plan, "account", "")))

    def save_day_rule(self):
        from datetime import datetime
        try:
            day=self.rule_day.get().strip()
            times=[x.strip() for x in self.rule_times.get().split(",") if x.strip()]
            for value in times:
                start,end=value.split("-");datetime.strptime(start,"%H:%M");datetime.strptime(end,"%H:%M")
            rule=dict(times=times,priority=self.rule_priority.get(),rest=self.rule_rest.get())
            if day in [str(x) for x in range(1,8)]:self.plan.weekly_rules[str(int(day)-1)]=rule
            else:
                datetime.strptime(day,"%Y-%m-%d");self.plan.exceptions[day]=rule
            self.app.persist();self.plan_status.set("该入场日规则已保存")
        except ValueError:self.plan_status.set("日期或时段格式错误")

    def start_saved(self, saved, dates, deadline):
        context = dict(deadline=deadline, mode=saved.get("mode", "monitor"))
        if context["mode"] == "scheduled":
            entry = dates[0]
            rule = saved.get("scheduled_rule") or self.execution_rule(self.plan, entry)
            context.update(entry=entry, rules=rule)
        else:
            self.day_times.update(saved.get("day_times", {}))
            self.app.date.set(dates[0])
            self.app.both_days.set(len(dates) > 1)
        self.app.start(context=context)

    def restore(self, *, automatic=False):
        saved=self.app.storage_load("task_snapshot");app=self.app
        if saved.get("mode") == "scheduled" and not self.plan_account_allowed():
            self.plan_status.set('账号已变化，请重新确认并启用预约计划');return
        if automatic and not self.plan.enabled and saved.get("mode") == "scheduled":
            return
        if automatic and self.plan.enabled and saved.get("mode") != "scheduled":
            return
        if saved.get('test_run') or saved.get('mode') == 'test':
            self.plan_status.set('上次为测试预约，请手动开始新任务');return
        if saved.get("stopped") or not saved.get("dates"):
            self.plan_status.set("没有可恢复任务，手动停止的任务不会恢复");return
        if not app.client or saved.get("account")!=getattr(app.client,"account",None):
            self.plan_status.set("账号不一致，请重新建立任务");return
        dates=[day for day in saved["dates"] if day>=now().date().isoformat()]
        if not dates:self.plan_status.set("原任务日期已过期");return
        from datetime import datetime
        deadline=datetime.fromisoformat(saved['deadline']) if saved.get('deadline') else None
        if deadline and now()>deadline:self.plan_status.set("原计划允许窗口已过期");return
        self.start_saved(saved, dates, deadline)
        if app.monitoring:
            app.target_dates=dates
            self.stopped.update(saved.get("stopped_dates",[]))
            app.completed_dates.update(saved.get("completed_dates",[]))
            self.snapshot()

    def save_disabled_plan(self, candidate):
        candidate.enabled = False
        candidate.authorized_at = None
        self.plan = candidate
        self.app.persist()
        self.preview_plan(candidate)
        self.plan_status.set("计划已保存，当前关闭")
        self.sync_runtime()

    def enable_plan(self, candidate=None):
        try:
            self.plan = candidate if candidate is not None else self.read_plan()
            current = self._account(getattr(getattr(self.app, 'client', None), 'account', None))
            if current:
                self.plan.account = current
            self.plan.enabled = True
            self.plan.authorized_at = now().isoformat()
            self.plan_status.set("计划已开启")
            self.app.persist()
            self.preview_plan(self.plan)
            self.sync_runtime()
        except (ValueError, TypeError): self.plan_status.set("请检查时间、星期、例外与预检时间格式")

    def disable_plan(self):
        self.plan.enabled = False
        self.plan.authorized_at = None
        self.app.persist()
        self.plan_status.set("计划已关闭")
        self.sync_runtime()

    def execution_rule(self, plan, entry):
        # Legacy plans without independent slots inherit the lobby for that date.
        rule = {} if plan.mode == "once" and plan.once_lobby else plan.rules_for(entry)
        if "times" in rule and "priority" in rule:
            return dict(rule, times=sorted(rule["times"]), explicit_priority=True)
        lobby = {} if self.shared_times.get() else self.day_times.get(entry, {})
        times = rule.get("times", lobby.get("times", self.app.selection.times))
        priority = rule.get("priority", lobby.get("priority", self.app.selected_priority()))
        return dict(rule, times=sorted(times), priority=priority, explicit_priority="priority" in rule)

    def clean_plan_slots(self, slots):
        """Drop times the current venue no longer offers, without asking or reporting.

        Called after every live slot refresh. Only free slots of the current query
        count, matching what the plan page treats as valid for the current venue.
        """
        if self.app.badminton_mode() == "court":
            return False
        from scheduling import court_key
        current = getattr(getattr(self.app, "client", None), "court", None)
        if self.plan.court and court_key(self.plan.court) != court_key(current):
            return False
        available = {getattr(slot, "time", "") for slot in slots
                     if getattr(slot, "price", 0) == 0 and getattr(slot, "time", "")}
        if not available:
            return False
        changed = False
        for rule in self.plan.weekly_rules.values():
            if isinstance(rule, dict) and isinstance(rule.get("times"), list):
                kept = [time for time in rule["times"] if time in available]
                if kept != rule["times"]:
                    rule["times"] = kept
                    changed = True
        for rule in self.plan.exceptions.values():
            if (isinstance(rule, dict) and not rule.get("rest")
                    and isinstance(rule.get("times"), list)):
                kept = [time for time in rule["times"] if time in available]
                if kept != rule["times"]:
                    rule["times"] = kept
                    changed = True
        if changed:
            try:
                self.app.persist()
            except Exception:
                pass
        return changed

    def preview_plan(self, candidate=None):
        try:
            plan = candidate if candidate is not None else self.read_plan()
            lines = []
            for when, entry in plan.occurrences():
                rule = self.execution_rule(plan, entry)
                times = ", ".join(rule["times"]) or ("按场地预约" if self.app.badminton_mode() == "court" else "未选择时段")
                lines.append(f"{when:%Y-%m-%d %H:%M} 开始 → 入场 {entry} · {times} · {rule['priority']}")
            self.preview.configure(state="normal"); self.preview.delete("1.0","end"); self.preview.insert("1.0","\n".join(lines) or "未来七天无计划"); self.preview.configure(state="disabled")
        except (ValueError,TypeError): self.plan_status.set("计划格式错误")

    def _build_settings(self,page):
        box=ttk.LabelFrame(page,text="时段策略与通知",padding=12); box.pack(fill="x",padx=12,pady=12)
        self.notifications=tk.BooleanVar(value=self.app.settings.get("notifications_enabled",True))
        ttk.Checkbutton(box,text="启用飞书渠道（成功与所选异常）",variable=self.notifications,command=self.notification_master_changed).pack(anchor="w")
        ttk.Button(box,text="发送飞书测试消息",command=self.test_notice).pack(anchor="w",pady=4)
        self.prewarm=tk.BooleanVar(value=self.app.settings.get("prewarm",True))
        ttk.Checkbutton(box,text="提前加载本地验证码模型（可关闭）",variable=self.prewarm,command=self.app.persist).pack(anchor="w")
        self.stats_enabled=tk.BooleanVar(value=self.app.settings.get("statistics_enabled",False))
        self.stats_enabled.trace_add('write',self.statistics_changed)
        self.statistics_changed()
        ttk.Checkbutton(box,text="记录正常查询的余量变化（独立于运行日志）",variable=self.stats_enabled,command=self.app.persist).pack(anchor="w")
        self.continuous=tk.BooleanVar(value=self.app.settings.get("continuous",False))
        ttk.Checkbutton(box,text="持续模式：跨午夜滚动今明两日（默认固定两日）",variable=self.continuous,command=self.app.persist).pack(anchor="w")
        self.tomorrow_first=tk.BooleanVar(value=self.app.settings.get("tomorrow_first",False))
        ttk.Checkbutton(box,text="明日优先（默认今日优先）",variable=self.tomorrow_first,command=self.app.persist).pack(anchor="w")
        self.shared_times=tk.BooleanVar(value=self.app.settings.get("shared_times",False))
        ttk.Checkbutton(box,text="两日共用时段与早晚排序（关闭后各日独立）",variable=self.shared_times,command=self.share_days).pack(anchor="w")
        self.auto_resume=tk.BooleanVar(value=self.app.settings.get("auto_resume",False))
        ttk.Checkbutton(box,text="重启后复核并恢复未手动停止的任务",variable=self.auto_resume,command=self.app.persist).pack(anchor="w")
        self.ordered=tk.StringVar(value=",".join(self.policy.ordered))
        self.cutoff=tk.StringVar(value=str(self.policy.cutoff_minutes))
        self.activated=tk.StringVar(value=",".join(k+"="+v for k,v in self.policy.activated.items()))
        for label,var in [("顺序（逗号分隔，留空沿用早晚优先）",self.ordered),("开场前截止（分钟，0仍排除已开场）",self.cutoff),("备选启用 时段=操作日YYYY-MM-DDTHH:MM",self.activated)]:
            ttk.Label(box,text=label).pack(anchor="w",pady=(8,0)); ttk.Entry(box,textvariable=var).pack(fill="x")
        ttk.Button(box,text="保存时段策略",command=self.save_policy).pack(anchor="w",pady=8)
        self.order_list=tk.Listbox(box,height=4,exportselection=False)
        self.order_list.pack(fill="x")
        for value in self.policy.ordered or sorted(self.app.selection.times):self.order_list.insert("end",value)
        order_actions=ttk.Frame(box);order_actions.pack(fill="x")
        ttk.Button(order_actions,text="上移（Alt+↑）",command=lambda:self.move_order(-1)).pack(side="left")
        ttk.Button(order_actions,text="下移（Alt+↓）",command=lambda:self.move_order(1)).pack(side="left",padx=4)
        self.order_list.bind("<Alt-Up>",lambda e:self.move_order(-1))
        self.order_list.bind("<Alt-Down>",lambda e:self.move_order(1))
        self.rule_status=ttk.Label(box,text="备选启用时间是北京时间的预约操作日；所有日期独立计算开场截止。",wraplength=560); self.rule_status.pack(anchor="w")

    def save_policy(self):
        try:
            from datetime import datetime
            ordered=[x.strip() for x in self.ordered.get().split(",") if x.strip()]
            activated={}
            for text in self.activated.get().split(","):
                if text.strip():
                    key,value=text.strip().split("=",1); datetime.fromisoformat(value); activated[key]=value
            for key in ordered+list(activated):
                left,right=key.split("-"); datetime.strptime(left,"%H:%M"); datetime.strptime(right,"%H:%M")
            cutoff=int(self.cutoff.get())
            if cutoff<0: raise ValueError()
            self.policy=SlotPolicy(ordered,activated,cutoff); self.app.persist(); self.rule_status.configure(text="时段策略已保存；不在已勾选集合内的时段不会参与预约。")
            self.order_list.delete(0,"end")
            for value in ordered:self.order_list.insert("end",value)
        except (ValueError,TypeError): self.rule_status.configure(text="策略格式错误，未保存")

    def move_order(self,direction):
        selected=self.order_list.curselection()
        if not selected:return "break"
        index=selected[0];target=index+direction
        if not 0<=target<self.order_list.size():return "break"
        value=self.order_list.get(index);self.order_list.delete(index);self.order_list.insert(target,value);self.order_list.selection_set(target)
        self.ordered.set(",".join(self.order_list.get(0,"end")))
        self.save_policy();self.order_list.selection_set(target)
        return "break"

    def _build_stats(self,page):
        box=ttk.Frame(page,padding=16); box.pack(fill="both",expand=True)
        ttk.Label(box,text="记录仅来自用户启用统计后的正常查询。未采样不能解读为无空位。",wraplength=560).pack(anchor="w")
        row=ttk.Frame(box); row.pack(fill="x",pady=8)
        ttk.Button(row,text="近7天",command=lambda:self.refresh_stats(7)).pack(side="left")
        ttk.Button(row,text="近30天",command=lambda:self.refresh_stats(30)).pack(side="left",padx=8)
        ttk.Button(row,text="清空统计",command=self.clear_stats).pack(side="left")
        self.stats_text=tk.Text(box,wrap="word",state="disabled"); self.stats_text.pack(fill="both",expand=True)

    def get_store(self):
        if self.store is None:
            self.store=StatisticsStore(data_root()/"availability.sqlite3")
        return self.store

    def statistics_venue(self):
        from scheduling import court_key, format_court
        court = getattr(self.app.client, 'court', None)
        key = court_key(court)
        # Old samples used "16" for every venue. Never assign them to a specific court.
        return ('court:' + '|'.join(key), format_court(court)) if key else ('unassigned', '')

    def record(self,slots):
        if self.stats_enabled.get():
            self.get_store().record(slots, account=getattr(self.app.client,"account",""),
                                    venue=self.statistics_venue()[0])

    def refresh_stats(self,days):
        try:
            rows=self.get_store().summary(days)
            text="\n".join(f"{day} {slot} · {count}次变化采样 · 观察到最多余量 {remaining}" for day,slot,count,remaining,at in rows) or "无样本"
            text+="\n\n变化次数包含首次采样，不能直接作为退票次数。真实预约成功率暂无足够带分母的样本。"
        except Exception: text="统计暂不可读；预约继续独立运行。"
        self.stats_text.configure(state="normal"); self.stats_text.delete("1.0","end"); self.stats_text.insert("1.0",text); self.stats_text.configure(state="disabled")

    def clear_stats(self):
        if messagebox.askyesno("清空统计","删除全部余量统计？预约和防重记录保持不变。",parent=self.app):
            try: self.get_store().clear(); self.refresh_stats(7)
            except Exception: self.app.status.set("统计清空失败")

    def settings(self):
        return dict(slot_policy=dict(ordered=self.policy.ordered,activated=self.policy.activated,cutoff_minutes=self.policy.cutoff_minutes),plan=self.plan.serialize(),notifications_enabled=self.notifications.get(),statistics_enabled=self.stats_enabled.get(),day_times=self.day_times,continuous=self.continuous.get(),tomorrow_first=self.tomorrow_first.get(),prewarm=self.prewarm.get(),shared_times=self.shared_times.get(),auto_resume=self.auto_resume.get())

    def share_days(self):
        if self.app.monitoring:
            self.shared_times.set(not self.shared_times.get());self.app.status.set("请先停止任务再切换共用设置");return
        if self.shared_times.get():
            selected=self.day_times.get(self.app.date.get())
            if selected:
                self.app.selection.times=set(selected['times'])
                self.app.selection.priority=selected.get('priority','latest')
        self.app.persist();self.app.render()

    def test_notice(self):
        if not self.feishu_master:
            self.app.status.set('请先启用飞书渠道再测试')
            return
        from reminders import send_feishu
        hook=self.app.hook.get().strip();secret=self.app.secret.get().strip()
        self.app.background(lambda:send_feishu(hook,secret,"厦大体育预约助手：测试消息（不代表预约成功）"),lambda result,error:self.app.status.set("测试接口已确认接收，请核对飞书" if not error else "测试消息未确认接收，请检查配置"))

    def event(self,kind,text,day=None):
        if kind=="error":
            kind="result_unknown" if any(word in text for word in ("未知","核对")) else "booking_failed"
        account=getattr(self.app.client,'account','')
        day=day or self.app.date.get() or now().date().isoformat()
        if self.feishu_master:self.event_notifier.emit(kind,account,day=day,hook=self.app.hook.get().strip(),secret=self.app.secret.get().strip())
        self.channel_hub.emit(kind,account,day,title='厦大体育预约助手',text=text)

    def preflight_failed(self,owner,day,start,error,stage='login',*,moment=None):
        """Tk callback stages a bounded notice for the still-authorized opening."""
        from datetime import datetime
        from policies import BEIJING
        from booking import Cancelled, AuthenticationExpired, QualificationError
        app=self.app
        if (error is None or isinstance(error,Cancelled) or app._closing
                or app.client is not owner or not isinstance(getattr(owner,'account',None),str)):
            return False
        try:
            start=datetime.fromisoformat(start) if isinstance(start,str) else start
            start=start.replace(tzinfo=BEIJING) if start.tzinfo is None else start.astimezone(BEIJING)
            if moment is None:
                moment=self.current_time()
                clock=getattr(getattr(owner,'client',None),'booking_offset',None)
                offset=clock() if callable(clock) else 0
                if type(offset) in (int,float):moment+=timedelta(seconds=offset)
            moment=moment.replace(tzinfo=BEIJING) if moment.tzinfo is None else moment.astimezone(BEIJING)
            if moment>=start:return False
            datetime.fromisoformat(day)
        except (TypeError,ValueError,AttributeError):return False
        if isinstance(error,NetworkWait) or getattr(error,'network_failure',False):
            detail='学校服务暂不可连接，请检查网络并查看程序状态。'
        elif isinstance(error,AuthenticationExpired) or any(w in str(error) for w in ('登录','认证','会话')):
            detail='学校登录未通过，请打开程序重新登录并核对任务。'
        elif isinstance(error,QualificationError):
            detail='场馆预约资格需要处理，请在官方小程序核对资格和必填资料。'
        elif stage=='orders':
            detail='官方预约记录暂不可完整核对，请检查网络并在我的预约中刷新。'
        else:
            detail='开抢准备暂未完成，请检查网络与程序状态。'
        text=f'厦大体育开抢前提醒\n入场日期 {day}\n计划开抢 {start:%Y-%m-%d %H:%M}\n{detail}\n请打开程序核对任务状态并及时处理。'
        event_id='preflight-'+start.isoformat()
        # Local expiry accounts for an already measured clock correction.
        expires_at=time.time()+max(0,(start-moment).total_seconds())
        try:
            self.channel_hub.emit('preflight_failed',owner.account,day,title='厦大体育开抢前检查失败',text=text,event_id=event_id,expires_at=expires_at)
        except Exception:pass
        if self.feishu_master and self.event_notifier.settings.get('preflight_failed',False):
            hook,secret=app.hook.get().strip(),app.secret.get().strip()
            def send():
                if not app._closing and app.client is owner:
                    self.event_notifier.emit('preflight_failed',owner.account,day=day,hook=hook,secret=secret,event_id=event_id,text=text,expires_at=expires_at)
            try:app.background(send,lambda result,error:None)
            except Exception:pass
        return True

    def notify_success(self,slot,account=None):
        owner=account if account is not None else getattr(self.app.client,'account','')
        if not isinstance(owner,str):return
        place=getattr(slot,"venue","") or "翔安校区健身房"
        self.channel_hub.emit('booking_success',owner,slot.date,event_id=slot.time+"|"+place,title='厦大体育预约成功',text=f'{slot.date} {slot.time}\n{place}\n学校接口已确认预约，请以官方记录为准。')

    def windows_notice(self,title,text,sound):
        runtime=self.app.runtime
        if runtime is None or not self.windows_ready:return 'retry'
        if not getattr(getattr(runtime,'tray',None),'available',False):
            self.windows_ready=False
            return 'retry'
        return 'accepted' if runtime.notify(title,text,sound) else 'retry'

    def prepare_channels(self):
        if self.channel_hub.settings['windows'] and self.app.runtime:
            self.windows_ready=bool(self.app.runtime.enable_tray())

    def notification_master_changed(self):
        self.feishu_master=self.notifications.get()
        self.event_notifier.set_enabled(self.feishu_master)
        self.app.persist()
        if self.feishu_master:self.app.send_notices()
        elif self.app.notice_timer:
            self.app.after_cancel(self.app.notice_timer);self.app.notice_timer=None

    def reminder_channel_enabled(self,channel):
        if channel=='feishu':return self.feishu_master
        mapping={'wechat':'pushplus','system':'windows','email':'email','serverchan':'serverchan'}
        if channel not in mapping:return True
        hub=self.channel_hub;name=mapping[channel]
        return hub.settings[name] and hub.categories['fitness_reminder'][name]

    def extra_reminder(self,channel,text,event_id,account,metadata=None):
        if not isinstance(metadata,dict) or metadata.get('account')!=account:return False
        return self.channel_hub.emit('fitness_reminder',account,metadata.get('date'),title='厦大体育健身提醒',text=text,channels=(channel,),event_id=event_id,reminder_metadata=metadata)>0

    def capture_reminder_session(self,session):
        from reminder_context import ReminderSession
        account=getattr(self.app.client,'account','')
        self._reminder_session=ReminderSession(str(session['sid']),str(session['uid']),account) if session.get('sid') and session.get('uid') and isinstance(account,str) and account else None

    def new_reminder_booking(self):
        from reminder_context import ReadonlyOrders
        snapshot=self._reminder_session
        return ReadonlyOrders(snapshot) if snapshot else None

    def reminder_account(self):
        snapshot=self._reminder_session
        return snapshot.account if snapshot else ''

    def reminder_notice_for_view(self):
        notices = [notice for notice in (getattr(self, '_reminder_notice', None) or ())
                   if self.reminders.desktop_notice_allowed(notice['metadata'])]
        if not notices:
            return None
        import hashlib
        identity = hashlib.sha256('|'.join(notice['id'] for notice in notices).encode()).hexdigest()
        return {'id': identity, 'text': '\n\n'.join(notice['text'] for notice in notices)}

    def clear_reminder_notice(self):
        """Drop account-bound presentation without HTTP or booking-state changes."""
        self._reminder_notice = None
        prior = getattr(self, '_reminder_status_text', None)
        if prior and self.app.status.get() == prior:
            self.app.status.set('入场提醒已结束或状态已更新')
        self._reminder_status_text = None

    def dismiss_reminder_notice(self, identity):
        current = self.reminder_notice_for_view()
        if current and current['id'] == identity:
            self.clear_reminder_notice()

    def tick_reminders(self):
        """Start one independent live read per minute and consume desktop messages on Tk."""
        app, service = self.app, self.reminders
        if app._closing:return
        account = self.reminder_account()
        config = (account, service.enabled, service.minutes, service.desktop, service.feishu,
                  service.wechat, service.system, service.email, service.serverchan)
        moment = time.monotonic()
        if config != getattr(self, '_reminder_check_key', None):
            self._reminder_check_key = config
            self._last_reminder_check = None
            self.clear_reminder_notice()
        previous = getattr(self, '_last_reminder_check', None)
        if (account and service.enabled and app.client and
                (previous is None or moment < previous or moment - previous >= 60)):
            self._last_reminder_check = moment
            # This factory only copies immutable credentials. All HTTP runs inside
            # ReminderService's dedicated worker, with no booking Session or ledger.
            booking = self.new_reminder_booking()
            if booking is not None:
                service.check_async(booking, hook=app.hook.get().strip(), secret=app.secret.get().strip())
        for notice in service.desktop_events(account, structured=True):
            notices = self._reminder_notice or []
            if not any(item['id'] == notice['id'] for item in notices):
                self._reminder_notice = [*notices, notice]
        current = self.reminder_notice_for_view()
        if current:
            if not app.busy and not app.monitoring and not app.submitting:
                app.status.set(current['text'])
                self._reminder_status_text = current['text']
        else:
            self.clear_reminder_notice()

    def observe(self,event):
        enabled,store,account=self._stats_snapshot
        if enabled and store is not None:
            store.telemetry(event['event_id'],event.get('account',account),captcha_ok=event.get('captcha_ok'),response_ms=event.get('elapsed_ms'))

    def observer_for(self,client):
        account=client.account
        return lambda event:self.observe(dict(event,account=account))

    def statistics_changed(self,*_):
        enabled=self.stats_enabled.get()
        store=self.get_store() if enabled else self.store
        self._stats_snapshot=(enabled,store,getattr(self.app.client,'account',''))

    def pending_plan(self):
        if not self.plan.enabled:return None
        if not self.plan_account_allowed():return None
        skipped=set(self.completed_plans)
        for _ in range(16):
            candidate=self.plan.next(completed=skipped)
            if not candidate:return None
            when,entry=candidate
            rules = {} if self.plan.mode == "once" and self.plan.once_lobby else self.plan.rules_for(entry)
            if rules.get('rest') or ('times' in rules and not rules['times'] and self.app.badminton_mode() != 'court'):skipped.add(when.isoformat());continue
            return candidate
        return None

    def sync_runtime(self):
        if not self.app.runtime:return
        tasks = getattr(self.app, "booking_queue", None)
        if tasks and tasks.occupied:
            paused = tasks.engine.paused and not tasks.runner.busy
            self.app.runtime.set_active(not paused, "多任务预约已暂停" if paused else "多任务预约运行中")
            return
        pending=self.pending_plan()
        active=self.app.monitoring or self.app.submitting
        summary='；'.join(f"{day} {'已完成' if day in self.app.completed_dates else '已停止' if day in self.stopped else '监控中'}" for day in self.app.target_dates) if active else ''
        if self.app.monitoring and self.app.monitor_wait_seconds() > 0:
            summary=f'等待北京时间 {self.app.monitor_start_var.get()} 开始预约'
        if not active and pending:summary=f'等待计划 {pending[0]:%m-%d %H:%M} → {pending[1]}'
        self.app.runtime.set_active(bool(active or pending),summary or '暂无授权任务')

    def expire_plans(self):
        if not self.plan.enabled:return
        expired=self.plan.expired(completed=self.completed_plans)
        for when,entry in expired:
            self.completed_plans.add(when.isoformat())
            self.persist_plan_completion()
            self.event('missed_plan',f'错过 {when:%m-%d %H:%M} 的预约计划，已跳过',day=entry)

    def persist_plan_completion(self):
        saved=dict(self.app.storage_load('task_snapshot') or {})
        saved['completed_plans']=sorted(self.completed_plans)
        try:self.app.storage_save('task_snapshot',saved)
        except Exception:self.plan_status.set('计划跳过状态无法保存，请检查本地数据目录')

    @staticmethod
    def current_time():
        return now()

    def record_task(self, day, state, *, owner=None, mode=None, slot=None):
        if not self.stats_enabled.get():
            return
        try:
            account = getattr(self.app.client if owner is None else owner, "account", "")
            wait = (time.monotonic() - self.app.task_started
                    if state == "success" and mode is None else None)
            submission = ''
            if slot is not None:
                fields = (getattr(slot, 'stadium_id', ''), getattr(slot, 'venue_id', ''),
                          getattr(slot, 'area_id', '') or getattr(slot, 'column_id', ''), getattr(slot, 'time', ''))
                if not all(isinstance(value, (str, int)) and str(value) for value in fields):
                    return
                submission = json.dumps([str(value) for value in fields], separators=(',', ':'))
            self.get_store().task(account, day, state, mode=mode or self.app.task_mode, wait_seconds=wait,
                                  submission=submission)
        except Exception:
            # Optional reporting cannot interrupt booking completion or its notices.
            import logging
            logging.getLogger('fitness').debug('未能记录预约任务统计')

    def record_uncertain_submission(self, client, slot):
        self.record_pending_submissions(client, slot.date)

    def record_pending_submissions(self, client, day, *, mode=None):
        if not self.stats_enabled.get():return
        try:
            path = getattr(client, 'state_path', None)
            account = getattr(client, 'account', None)
            if isinstance(path, (str, os.PathLike)) and isinstance(account, str) and account:
                self.get_store().pending(account, day, path, mode or self.app.task_mode)
        except Exception:
            import logging
            logging.getLogger('fitness').debug('未能排队读取待核对订单的统计状态')

    def roll_dates(self):
        if self.app.task_mode == "scheduled":return
        if not self.continuous.get() or not self.app.both_days.get():return
        today=now().date()
        new=[today.isoformat(),(today+timedelta(days=1)).isoformat()]
        if self.tomorrow_first.get():
            new.reverse()
        if list(self.app.target_dates) == new:
            return
        for day in new:
            if day not in self.app.target_dates:self.record_task(day,"waiting")
        self.app.target_dates=new
        self.snapshot()

    def snapshot(self,stopped=False):
        self.app.storage_save("task_snapshot",dict(stopped=stopped,account=getattr(self.app.client,"account",""),dates=self.app.target_dates,day_times=self.day_times,stopped_dates=sorted(self.stopped),completed_dates=sorted(self.app.completed_dates),completed_plans=sorted(self.completed_plans),deadline=self.app.run_deadline.isoformat() if self.app.run_deadline else None,mode=self.app.task_mode,test_run=self.app._run_test_minutes is not None,scheduled_rule=self.app.scheduled_rule))

    def tick(self):
        app=self.app
        import time
        while not self._renewed_reminder_sessions.empty():
            previous,renewed=self._renewed_reminder_sessions.get_nowait()
            if not app._closing and self._reminder_session is previous:self._reminder_session=renewed
        try:
            self.tick_reminders()
        except Exception:
            self.reminders.status='入场提醒暂不可用；预约任务继续运行'
        self.expire_plans()
        self.pause_order_display()
        self.sync_runtime()
        self.channel_hub.tick()
        if self.channel_hub.settings['windows'] and app.runtime and not self.windows_ready:
            self.prepare_channels()
        if not app.test_mode and self.auto_resume.get() and not self.recovery_attempted and app.client and not app.busy and not app.monitoring:
            self.recovery_attempted=True;self.restore(automatic=True)
        while not self.reconciliations.empty():
            account,result=self.reconciliations.get_nowait()
            if account==getattr(app.client,'account',None):self.apply_reconciliation(result)
        if app.client and self.prewarm.get() and app.solver is None and not self.warming:
            self.warming=True
            def warmed(solver,error):
                self.warming=False
                if not error:app.solver=solver
                else:app.status.set("提前加载模型失败，开始任务时将重新检查")
            app.background(app.prepare_solver,warmed)
        from booking import Booking
        if type(app.client) is Booking and app.monitoring and not app.initializing and not app.busy and app.monitor_wait_seconds() == 0 and time.monotonic()-self.last_login_check>=300:
            self.last_login_check=time.monotonic()
            generation=app.generation
            def validated(status,error):
                if generation!=app.generation or not app.monitoring:return
                from booking import RetryLater
                if isinstance(error,RetryLater):app.later(error)
                elif error:app.failed(error)
                else:
                    if app.client is not client:return
                    self.last_login_check=time.monotonic()
                    app.last_validation_clock=(time.time(),time.monotonic())
                    app.account.configure(text="登录有效 · 最近验证 "+now().strftime("%H:%M:%S"))
            client=app.client
            if hasattr(app, '_refresh_active_target_days'):
                app._refresh_active_target_days()
            progress=app.monitor_progress(generation,client,app.cancel_event)
            app.work(lambda:self.validate_client(client,progress=progress),validated)
        tasks = getattr(app, "booking_queue", None)
        if self.plan.enabled and not self.plan_account_allowed():
            self.plan.enabled = False
            self.plan.authorized_at = None
            self.plan_status.set('账号已变化，计划已暂停，请重新确认并启用')
            try:self.app.persist()
            except (OSError, ValueError):pass
        if (self.plan.enabled and not (tasks and tasks.occupied) and not app.monitoring
                and not app.busy and not app.submitting and not getattr(app, 'login_process', None) and app.client):
            from scheduling import court_key, format_court
            current_court = getattr(app.client, "court", None)
            court_mismatch = bool(self.plan.court and current_court and court_key(self.plan.court) != court_key(current_court))
            if court_mismatch:
                mismatch_text = f"目标场馆不一致：计划为「{format_court(self.plan.court)}」，当前为「{format_court(current_court)}」"
                due = self.plan.due(completed=self.completed_plans)
                if due:
                    key, entry = due
                    self.completed_plans.add(key)
                    self.persist_plan_completion()
                    self.plan_status.set(f"{mismatch_text}，已跳过本轮计划")
                    self.event('missed_plan', f"{mismatch_text}，已跳过本轮计划", day=entry)
                else:
                    self.plan_status.set(f"{mismatch_text}，请切回对应场馆或重新保存计划")
                self.sync_runtime()
                self.timer=app.after(1000,self.tick)
                return
            upcoming=self.plan.next(completed=self.completed_plans)
            if upcoming:
                key = upcoming[0].isoformat()
                lead = (upcoming[0] - now()).total_seconds()
                client, generation = app.client, app.generation
                scope = (getattr(client, 'STADIUM', None), getattr(client, 'VENUE', None))
                session_generation = getattr(getattr(client, 'client', None), 'session_generation', None)
                from copy import copy, deepcopy
                if key not in self.preflight_done and lead <= self.plan.preflight_minutes * 60:
                    self.preflight_done.add(key)
                    if lead <= 65:
                        self.preflight_refresh_done.add(key)
                    preflight_plan = deepcopy(self.plan.serialize())
                    def checked(result, error):
                        if app.client is not client or app.generation != generation:
                            return
                        if (error and self.plan.enabled and self.plan.serialize() == preflight_plan
                                and session_generation == getattr(getattr(client, 'client', None), 'session_generation', None)
                                and scope == (getattr(client, 'STADIUM', None), getattr(client, 'VENUE', None))):
                            current = self.plan.next(completed=self.completed_plans)
                            if current and current[0].isoformat() == key:
                                self.preflight_failed(client, upcoming[1], upcoming[0], error, 'orders')
                        self.plan_status.set("登录预检通过" if not error else "登录预检未通过，请及时重新认证")
                        self._plan_validation = ((client, generation, scope, key, self.current_time(), time.monotonic())
                                                 if not error else None)
                    if not app.work(lambda: self.validate_client(client, target_days=(upcoming[1],)), checked):
                        self.preflight_done.discard(key)
                        if lead <= 65:
                            self.preflight_refresh_done.discard(key)
                    self.timer = app.after(1000, self.tick)
                    return
                if (type(client) is Booking and key not in self.preflight_refresh_done
                        and 15 < lead <= 65):
                    self.preflight_refresh_done.add(key)
                    preflight_plan = deepcopy(self.plan.serialize())
                    def refreshed(result, error):
                        if app.client is not client or app.generation != generation:
                            return
                        if (error and self.plan.enabled and self.plan.serialize() == preflight_plan
                                and session_generation == getattr(getattr(client, 'client', None), 'session_generation', None)
                                and scope == (getattr(client, 'STADIUM', None), getattr(client, 'VENUE', None))):
                            current = self.plan.next(completed=self.completed_plans)
                            if current and current[0].isoformat() == key:
                                self.preflight_failed(client, upcoming[1], upcoming[0], error, 'orders')
                        if not error:
                            self.plan_status.set("开抢前复核通过，等待准点发起")
                            self._plan_validation = (client, generation, scope, key, self.current_time(), time.monotonic())
                    if not app.work(lambda: self.validate_client(client, target_days=(upcoming[1],)), refreshed):
                        self.preflight_refresh_done.discard(key)
                    self.timer = app.after(1000, self.tick)
                    return
                if (type(client) is Booking and key not in self.warm_done
                        and 10 < lead <= 30):
                    self.warm_done.add(key)
                    def warm():
                        warm_client = copy(client)
                        warm_client._court_rotation = {}
                        warm_client.warm_hot_path(qualification=True, deadline=time.monotonic() + lead - 5)
                    def warmed(_result, error):
                        if app.client is not client or app.generation != generation:
                            return
                        if error:
                            from booking import QualificationError
                            if isinstance(error, QualificationError):
                                self.preflight_failed(client, upcoming[1], upcoming[0], error, 'qualification')
                        else:
                            self._plan_warmed = (client, generation, scope, key, self.current_time(), time.monotonic())
                    if not app.work(warm, warmed):
                        self.warm_done.discard(key)
                    self.timer = app.after(1000, self.tick)
                    return
                if (type(client) is Booking and key not in self.keepalive_done
                        and 2 < lead <= 6):
                    self.keepalive_done.add(key)
                    budget = round(max(0.5, min(2.0, (lead - 2.0) / 2)), 2)
                    timeout = (min(1.5, budget), budget)
                    court = getattr(client, 'court', None) or {}
                    def ping():
                        if court.get('stadium_id') and court.get('venue_id') and court.get('category_id'):
                            config = client.api.get_venue_config(int(court['stadium_id']), int(court['venue_id']), int(court['category_id']), timeout=timeout)
                            info = config.get('data', {}).get('info', {}) if isinstance(config, dict) else {}
                            if isinstance(config, dict) and config.get('status') == 1 and isinstance(info, dict):
                                client._remember_behavior(info)
                    def pinged(_result, error):
                        if error:
                            import logging
                            logging.getLogger('fitness').debug('计划开抢前保活跳过（非致命）', exc_info=False)
                    if not app.work(ping, pinged):
                        self.keepalive_done.discard(key)
                    self.timer = app.after(500, self.tick)
                    return
            due=self.plan.due(completed=self.completed_plans)
            if due:
                key,entry=due
                # The public start path performs local checks; real Booking start also reconciles official orders.
                rules = self.execution_rule(self.plan, entry)
                if rules.get("rest") or ("times" in rules and not rules["times"] and app.badminton_mode() != "court"):
                    self.completed_plans.add(key)
                    self.persist_plan_completion()
                    self.plan_status.set('该入场日休息，已跳过本轮计划' if rules.get('rest') else '该入场日无允许时段，已跳过本轮计划')
                    if not rules.get('rest'):self.event('missed_plan','计划无允许时段')
                    self.timer=app.after(1000,self.tick)
                    self.sync_runtime()
                    return
                app.start(context={"deadline": __import__("datetime").datetime.fromisoformat(key) + PLAN_RUN_LIMIT,
                                   "mode": "scheduled", "entry": entry, "rules": rules})
                if app.monitoring:
                    self.completed_plans.add(key); self.persist_plan_completion()
            upcoming=self.plan.next(completed=self.completed_plans)
            self.plan_status.set(f"下一次 {upcoming[0]:%m-%d %H:%M} → {upcoming[1]}" if upcoming else "本轮计划已结束或错过执行时间")
            if upcoming:
                lead = (upcoming[0] - now()).total_seconds()
                if 0 < lead <= 2.0:
                    self.sync_runtime()
                    self.timer=app.after(max(10, min(100, int(lead * 1000))), self.tick)
                    return
        self.sync_runtime()
        self.timer=app.after(1000,self.tick)

    def close(self):
        if hasattr(self,"orders"):self.orders.close()
        self._reminder_session=None
        self._stats_snapshot=(False,None,'')
        if self.timer:
            self.app.after_cancel(self.timer); self.timer=None
        if self.store: self.store.close()
        self.reminders.close()
        self.event_notifier.close()
        self.channel_hub.close()
