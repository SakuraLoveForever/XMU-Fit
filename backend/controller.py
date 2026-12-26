"""Local JSONL adapter. Existing App owns all scheduling and submission state."""
from __future__ import annotations
import argparse
from datetime import date, datetime, timedelta
import json
import logging
import os
from pathlib import Path
import queue
import runpy
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent
PLAN_FIELDS = ('mode','once','open_time','weekdays','offset','preflight','exceptions')
SETTING_FIELDS = ('notifications','prewarm','stats_enabled','continuous','tomorrow_first','shared_times','auto_resume','ordered','cutoff','activated')


def apply_weekly_rules(plan, raw, *, court):
    """The new form submits a complete zero-based map, unlike legacy day_rule."""
    if plan.weekly_priority is not None and plan.weekly_priority not in ("latest", "earliest"):
        raise ValueError("请选择全周抢场优先级")
    if not isinstance(raw, dict):
        raise ValueError("每周时段规则格式错误")
    rules = {}
    for key, rule in raw.items():
        if key not in ("0", "1", "2", "3", "4", "5", "6") or not isinstance(rule, dict):
            raise ValueError("入场星期或时段规则格式错误")
        times = rule.get("times")
        priority = plan.weekly_priority or rule.get("priority")
        if not isinstance(times, list) or priority not in ("latest", "earliest"):
            raise ValueError("请检查每周时段与优先级")
        for slot in times:
            try:
                if not isinstance(slot, str) or len(slot) != 11:
                    raise ValueError()
                start, end = slot.split("-")
                if datetime.strptime(start, "%H:%M") >= datetime.strptime(end, "%H:%M"):
                    raise ValueError()
            except ValueError:
                raise ValueError("时段应为 HH:MM-HH:MM，且结束时间晚于开始时间") from None
        rules[key] = dict(times=list(dict.fromkeys(times)), priority=priority)
    if not plan.weekdays:
        raise ValueError("请至少选择一个入场星期")
    for day in plan.weekdays:
        if str(day) not in rules or (not court and not rules[str(day)]["times"]):
            raise ValueError(f"请为星期{'一二三四五六日'[day]}选择至少一个入场时段")
    plan.weekly_rules = {str(day): rules[str(day)] for day in plan.weekdays}
    if not court:
        for entry in plan.exceptions:
            resolved = plan.rules_for(entry)
            inactive = date.fromisoformat(entry).weekday() not in plan.weekdays
            if not resolved.get("rest", inactive) and not resolved.get("times"):
                raise ValueError(f"日期例外 {entry} 已开启，请为该入场日设置时段")


def _available_free_slots(app):
    slots = getattr(app, "slots", None) or ()
    return {s.time for s in slots if getattr(s, "price", 0) == 0 and getattr(s, "time", "")}


def _validate_times_for_current_venue(times, app, *, court_mode=False):
    if court_mode:
        return
    available = _available_free_slots(app)
    if not available:
        return
    invalid = list(dict.fromkeys(t for t in times if t not in available))
    if invalid:
        from scheduling import format_court
        court = getattr(getattr(app, "client", None), "court", None)
        label = format_court(court) or "当前场馆"
        raise ValueError(f"时段 {'、'.join(invalid)} 不属于「{label}」，请移除失效时段或切回对应场馆后重选")


def _validate_plan_slots(candidate, app):
    if app.badminton_mode() == "court" or candidate.mode != "weekly":
        return
    chosen = []
    for day in candidate.weekdays:
        rule = candidate.weekly_rules.get(str(day))
        if isinstance(rule, dict):
            chosen.extend(rule.get("times", ()))
    for rule in candidate.exceptions.values():
        if isinstance(rule, dict) and not rule.get("rest"):
            chosen.extend(rule.get("times", ()))
    _validate_times_for_current_venue(chosen, app, court_mode=False)


class Bridge:
    tasks = None

    def __init__(self, offline=False):
        self.offline = offline
        from software_update import UpdateCheck
        self.update = UpdateCheck(os.environ.get("FITNESS_VERSION", ""))
        self.visible = True
        self.page = '预约大厅'
        self.revision = 0
        self.closed = False
        self._diag = None
        self.temp = tempfile.TemporaryDirectory(prefix='fitness-desktop-') if offline else None
        if self.temp:
            os.environ['FITNESS_OFFLINE_STORAGE'] = '1'
            os.environ['LOCALAPPDATA'] = self.temp.name
            import auth
            auth.ROOT = Path(self.temp.name)/'Fitness'/'private'
            import requests
            def forbidden(*args, **kwargs):
                raise RuntimeError('offline HTTP forbidden')
            requests.sessions.Session.request = forbidden
        import diagnostics
        diagnostics.configure_logging()
        from runtime_platform import SingleInstance
        instance = SingleInstance()
        self.instance_name = instance.name
        if not instance.acquire():
            instance.close()
            self.closed = True
            return
        module = runpy.run_path(str(ROOT/'app.pyw'), run_name='fitness_desktop_controller')
        self.module = module
        self.app = module['App']()
        self.app.withdraw()
        self.install_dialogs()
        self.f = self.app.features
        from sports_desk import SportsDesk
        self.sports = SportsDesk(self.app)
        from queue_runtime import QueueRuntime
        self.tasks = self.app.booking_queue = QueueRuntime(self.app, self.sports, offline)
        self.requests = queue.Queue(maxsize=128)
        from runtime_platform import WindowsRuntime, WindowsNative, SingleInstance
        owner = self
        class DesktopNative(WindowsNative):
            def startup(self, enabled, command):
                if owner.offline:
                    raise ValueError('隔离验收禁止修改开机项')
                executable = os.environ.get('FITNESS_DESKTOP_EXE', '')
                if enabled:
                    if not executable or not Path(executable).is_absolute() or not Path(executable).is_file():
                        raise ValueError('桌面程序路径不可用，未修改开机项')
                    command = subprocess.list2cmdline([executable])
                super().startup(enabled, command)
            def power(self, enabled):
                if owner.offline:
                    if enabled: raise ValueError('隔离验收禁止电源变更')
                    return
                super().power(enabled)
        self.runtime = WindowsRuntime(self.app, native=DesktopNative(), instance=instance,
            actions={'orders':lambda:self.show('我的预约'), 'logs':lambda:self.show('运行日志'),
                     'pause':lambda:self.tray_task(True), 'resume':lambda:self.tray_task(False), 'exit':self.exit})
        self.runtime.show = self.show
        if sys.platform == 'darwin':
            self.runtime.enable_tray()
        self.app.runtime = self.runtime
        self.f.sync_runtime()
        self.f.prepare_channels()
        if not offline and self.runtime.settings['startup'] and os.environ.get('FITNESS_DESKTOP_EXE'):
            try:
                self.runtime.native.startup(True, '')
            except Exception:
                pass
        if self.runtime.settings['minimized'] and self.runtime.enable_tray():
            self.visible = False
        if not offline and self.app.client and self.f.identity:
            self.app.after(500, self._auto_validate_login)
        from software_update import NoticeCenter
        self.notice = NoticeCenter(self.update.version)
        if not offline:
            self.app.after(8000, self._check_notice)
        if offline:
            self.seed_slots()

    def _check_notice(self):
        if self.offline or self.closed or getattr(self.app, '_closing', False):
            return
        self.notice.check()
        self.app.after(2000, lambda: self._flush_notice_tray(8))
        self.app.after(6 * 3600 * 1000, self._check_notice)

    def _flush_notice_tray(self, remaining=0):
        if self.offline or self.closed or getattr(self.app, '_closing', False):
            return
        alert = self.notice.take_tray_alert()
        if alert:
            title, text = alert
            try:
                self.runtime.notify(title, text, sound=False)
            except Exception:
                pass
            return
        if remaining > 0 and self.notice._checking:
            self.app.after(1500, lambda: self._flush_notice_tray(remaining - 1))

    def _auto_validate_login(self):
        if (not self.offline and not self.app._closing and self.app.client
                and self.f.identity and not self.f.identity.busy
                and not self.app.monitoring and not (self.tasks and self.tasks.occupied)):
            self.f.identity.validate()

    def install_dialogs(self):
        """Give native confirmations a foreground owner while controller stays hidden."""
        import tkinter as tk
        from tkinter import messagebox
        original=messagebox._show
        def show(*args,**options):
            host=tk.Toplevel(self.app)
            host.title('翔安健身房 · 确认操作')
            host.geometry('1x1+200+200')
            host.attributes('-alpha',0)
            host.attributes('-topmost',True)
            host.update_idletasks()
            options['parent']=host
            try:return original(*args,**options)
            finally:host.destroy()
        messagebox._show=show

    def seed_slots(self):
        Slot=self.module['Slot']
        self.app.slots=[]
        times=['08:30-10:00','10:00-11:30','12:00-13:30','14:00-15:30','16:00-17:30','18:00-19:30','19:30-21:00']
        for offset in range(2):
            day=(date.today()+timedelta(days=offset)).isoformat()
            for i,t in enumerate(times):
                occupation=['available','course','closed','unknown','available','available','available'][i]
                remaining=[12,0,0,0,0,2,8][i]
                self.app.slots.append(Slot(day,t,remaining,str(i),str(offset),'翔安健身房','1','周一',0,selected=30-remaining,max_count=30,occupation=occupation))
        self.app.date.set(date.today().isoformat());self.app.render()
        self.app.status.set('隔离验收 · 合成场次，未连接学校服务')

    def show(self, page=None):
        self.visible=True
        if page:self.page=page
        self.revision+=1

    def tray_task(self, pause):
        if not self.tasks.occupied:
            return self.app.stop() if pause else self.app.start()
        try:
            self.tasks.command("queue_pause" if pause else "queue_resume", {})
        except ValueError as error:
            self.app.status.set(str(error))
            self.show("多任务预约")

    def exit(self):
        if self.tasks and self.tasks.runner.busy:
            self.app.status.set("多任务正在核对或提交订单，请等待本轮结束")
            self.show("多任务预约")
            return False
        if self.app.submitting:
            self.app.status.set('预约提交中，请等待接口返回结果后再退出')
            self.show()
            return False
        if self._diag:
            self._diag.stop()
        self.app.exit_app()
        try:self.closed=not bool(self.app.winfo_exists())
        except Exception:self.closed=True
        return self.closed

    def snapshot(self, *, include_logs=True):
        if self.closed:return {'closed':True}
        a,f=self.app,self.f
        logs_failed = False
        log_texts = dict(all='', success='', error='')
        log_rows = dict(all=[], success=[], error=[])
        if include_logs:
            try:
                from diagnostics import read_logs, read_exceptions
                all_log,success=read_logs()
                from log_rows import parse_logs
                log_texts = dict(all=all_log, success=success, error=read_exceptions())
                # Reuse display rows for unchanged, already redacted sources.
                cached_logs = getattr(self, '_log_rows_cache', {})
                self._log_rows_cache = {
                    key: cached_logs[key] if key in cached_logs and cached_logs[key][0] == value
                    else (value, parse_logs(value)) for key, value in log_texts.items()
                }
                log_rows = {key: [dict(row) for row in cached[1]] for key, cached in self._log_rows_cache.items()}
            except Exception:
                # A diagnostic failure must not interrupt the UI/activation pipe.
                self._log_rows_cache = {}
                log_texts = dict(all='', success='', error='')
                log_rows = dict(all=[], success=[], error=[])
                logs_failed = True
        from scheduling import court_key
        from booking import DEFAULT_COURT
        court = a.client.court if hasattr(a.client,"court") and isinstance(a.client.court,dict) else DEFAULT_COURT
        plan={k:getattr(f,k).get() for k in PLAN_FIELDS}
        plan["weekly_priority"] = f.plan.weekly_priority
        plan["weekly_rules"] = dict(f.plan.weekly_rules)
        plan["has_saved_once"] = bool(f.plan.once)
        plan["court"] = f.plan.court
        plan["court_mismatch"] = bool(
            f.plan.court and getattr(a.client, "court", None)
            and court_key(f.plan.court) != court_key(a.client.court)
        )
        plan["day_rules"] = {str(i+1): f.plan.weekly_rules[str(i)] for i in range(7)
                             if isinstance(f.plan.weekly_rules.get(str(i)),dict)}
        plan["day_rules"].update({k:v for k,v in f.plan.exceptions.items() if isinstance(v,dict)})
        plan["once_rule"] = None
        if f.plan.mode == "once":
            try:
                occurrences = f.plan.occurrences()
                if occurrences:
                    _, entry = occurrences[0]
                    plan["once_rule"] = dict(f.execution_rule(f.plan, entry), once=f.plan.once,
                                             offset=f.plan.entry_offset, entry=entry)
            except (ValueError, TypeError):
                pass
        plan.update(enabled=f.plan.enabled,status=f.plan_status.get(),preview=f.preview.get('1.0','end-1c'))
        orders=f.orders
        # A snapshot can race a session replacement before a page is reopened.
        # Never export another account's cached rows or its admission QR payload.
        order_owner = getattr(orders, 'account', None)
        current_owner = getattr(a.client, 'account', None)
        if isinstance(order_owner, str) and order_owner != current_owner:
            orders.clear_account()
        self.sports.sync()
        records=[dict(display_key=self.sports.display_token(r),order_key=self.sports.display_token(r,order_only=True),cancel_key=self.sports.token(r),date=r.date,week=r.week,time=r.time,campus=r.campus,venue=r.venue,status=r.status_text,details=r.public_details,qr_payload=r.qr_payload if r.state == 'active' and not orders.loading else '') for r in getattr(orders,'visible',())]
        settings={k:getattr(f,k).get() for k in SETTING_FIELDS}
        settings["recovery_status"] = getattr(self, "recovery_status", "")
        hub=f.channel_hub
        settings.update(version=self.update.version, update=self.update.state)
        settings.update(hook_configured=bool(a.hook.get()),secret_configured=bool(a.secret.get()),
            policy_status=f.rule_status.cget('text'),
            channels=hub.public_settings(),
            reminders={**{k:getattr(f.reminders,k) for k in ('enabled','minutes','desktop','feishu','wechat','system','email','serverchan')},'status':f.reminders.status},
            events=dict(f.event_notifier.settings),event_status=f.event_notifier.status,
            identity={'status':f.identity.status.get(),'remember_account':f.identity.remember.get(),'auto_login':f.identity.auto.get()})
        test_state=a.test_cancellations.snapshot(a.test_account())
        state = dict(test_processing=bool(a._test_processing),test_blocking=test_state.get('blocking',0),test_mode=a.test_mode,test_minutes=a.test_minutes,test_pending=test_state['pending'],test_status=test_state['status'] if test_state['pending'] else a._test_error,closed=False,offline=self.offline,status=a.status.get(),account=a.account.cget('text'),
            has_session=a.client is not None,login_pending=bool(a.login_process),
            recent_order_limit=a.recent_order_limit,
            busy=a.busy,draining=a.draining,queued_action=a.queued_action,monitoring=a.monitoring,submitting=a.submitting,
            dates=a.target_dates if a.monitoring else [(date.today()+timedelta(days=i)).isoformat() for i in range(2)],
            date=a.date.get(),both_days=a.both_days.get(),poll_seconds=a.poll_seconds,monitor_start=a.monitor_start_var.get(),priority=a.selection.priority,
            times=sorted(a.selection.times),day_times=f.day_times,stopped=sorted(f.stopped),completed=sorted(a.completed_dates),
            court=court,catalog=self.sports.directory,cancelling=self.sports.cancelling,presets=self.sports.templates(),
            daily_limit=a.daily_limit() if a.client else True,
            slots=[dict(locked=a.slot_locks.get(s.date,{}).get(s.time,""),paid=s.price!=0,date=s.date,time=s.time,remaining=s.remaining,selected=s.selected,max_count=s.max_count,occupation=s.occupation,label=s.availability_label,area_name=s.area_name) for s in a.slots],
            queue=self.tasks.snapshot(),plan=plan,orders={'scope_key':self.sports.receipt_scope(),'loading':orders.loading,'cancel_message':self.sports.cancel_message,'status':orders.status.get(),'kind':orders.kind.get(),'page':orders.page+1,'total':len(orders.filtered()),'records':records},
            stats={'text':f.stats_view.text.get('1.0','end-1c'),'days':f.stats_view.days,'retention':f.stats_view.retention.get()},settings=settings,
            logs=log_texts,log_rows=log_rows,runtime={'settings':self.runtime.settings,'status':self.runtime.status,'platform':sys.platform},
            diagnostics={'running':bool(self._diag and self._diag.running),'records':[{'time':time.strftime('%H:%M:%S',time.localtime(r.timestamp)),'host':r.host,'elapsed_ms':round(r.elapsed_ms,1),'state':r.state} for r in (list(self._diag.records) if self._diag else [])]},
            notice=self.notice.active,
            reminder_notice=f.reminder_notice_for_view(),
            ui={'visible':self.visible,'page':self.page,'revision':self.revision})
        if logs_failed:
            state['error'] = '日志暂时不可用，请稍后重试'
        return state

    def error_snapshot(self, message):
        try:
            value = self.snapshot()
        except Exception:
            value = {}
        value['error'] = message
        return value

    def editable(self):
        a=self.app
        if (self.tasks and self.tasks.occupied) or a.monitoring or a.busy or a.submitting or a.login_process:
            raise ValueError('请先停止当前任务并等待在途操作结束')

    @staticmethod
    def values(request):
        values=request.get('values',{})
        if not isinstance(values,dict):raise ValueError('设置格式错误')
        return values

    def set_vars(self, target, values, allowed):
        for key,value in values.items():
            if key not in allowed:raise ValueError('不支持的设置项')
            current=getattr(target,key).get()
            if isinstance(current,bool) and not isinstance(value,bool):raise ValueError('开关需要布尔值')
            if not isinstance(value,(str,int,bool)):raise ValueError('设置格式错误')
        for key,value in values.items():getattr(target,key).set(value)

    def reveal_secret(self, request, *, browser):
        """Return one explicit field only. Never put plaintext in the polling state."""
        field = request.get("field")
        labels = {"hook":"飞书 Webhook", "secret":"飞书签名密钥", "token":"PushPlus Token"}
        if not isinstance(field, str) or field not in labels or set(request) != {"action","field"}:
            return {"error":"不支持查看此字段"}
        if browser:
            from tkinter import messagebox
            if not messagebox.askyesno("查看通知密钥",
                    f"本机网页请求显示{labels[field]}。\n仅在你刚刚点击对应的小眼睛时允许。",
                    parent=self.app, default="no"):
                return {"error":"已取消查看"}
        value = self.f.channel_hub.token if field == "token" else getattr(self.app,field).get()
        return {"value":value or ""}

    def dispatch(self, request):
        if not isinstance(request,dict):raise ValueError('请求必须为对象')
        action=request.get('action')
        a,f=self.app,self.f
        if self.offline and action in ('login','validate_login','book_now','notification_test','notification_retry','identity_official','diagnostics','diagnostics_start','diagnostics_stop','diagnostics_clear'):
            raise ValueError('隔离验收禁止此网络或外部操作')
        if self.tasks and self.tasks.occupied and action in ('start','refresh','stop','login','validate_login','book_now',
                'test_mode_set','plan_restore','identity_clear','identity_official','order_cancel'):
            raise ValueError('请先停止多任务预约并等待在途操作结束')
        if action in ('log_history', 'log_history_result'):
            from log_history import HistoryReader
            if not hasattr(self, '_history_reader'):
                self._history_reader = HistoryReader()
            return (self._history_reader.start(request) if action == 'log_history'
                    else self._history_reader.poll(request))
        if action=='snapshot':pass
        elif action == 'queue_slot_times':
            self.tasks.read_slot_times(request)
        elif action in ('queue_save','queue_start','queue_stop','queue_pause','queue_resume'):
            self.tasks.command(action, request)
        elif action in ('update_check', 'update_download', 'update_releases', 'update_online', 'update_install'):
            if self.offline:raise ValueError('隔离验收禁止软件更新')
            if action=='update_check':self.update.check()
            elif action=='update_releases':self.update.releases()
            elif action=='update_download':self.update.download()
            elif action=='update_online':self.update.online()
            else:
                self.editable()
                if a.draining or a.queued_action or a.test_cancellations.has_pending(a.test_account()):
                    raise ValueError('请等待当前任务和测试订单核对完成后再安装。')
                self.update.install(self.exit)
        elif action in ('notice_dismiss', 'notice_snooze', 'notice_open', 'notice_update'):
            nid = request.get('id') if isinstance(request.get('id'), str) else None
            if action=='notice_dismiss':self.notice.dismiss(nid)
            elif action=='notice_snooze':self.notice.snooze(nid)
            elif action=='notice_open':
                if self.offline:raise ValueError('隔离验收禁止打开浏览器')
                self.notice.open_link(nid)
            else:
                if self.offline:raise ValueError('隔离验收禁止软件更新')
                self.notice.snooze(nid)
                self.update.check()
        elif action=='web_open':
            if self.offline:raise ValueError('隔离验收禁止打开浏览器')
            self.runtime.actions['web_open']()
        elif action=='app_activate':self.show()
        elif action=='app_exit':self.exit()
        elif action=='refresh':
            self.seed_slots() if self.offline else a.refresh()
        elif action=='recent_order_limit_set':
            self.editable()
            limit = self.module['parse_recent_order_limit'](request.get('limit'))
            previous = a.recent_order_limit
            a.recent_order_limit = limit
            try:
                a.persist()
            except Exception:
                a.recent_order_limit = previous
                raise
        elif action=='test_mode_set':
            a.set_test_mode(request.get('enabled'),request.get('minutes'))
        elif action=='start':
            if not a.client:raise ValueError('请先登录学校账号')
            a.start()
        elif action=='stop':a.stop()
        elif action=='login':a.login()
        elif action=='validate_login':
            if not a.login_process:f.identity.validate()
        elif action=='exit':
            if not self.exit():raise ValueError(a.status.get())
        elif action=='window_close':
            if a.submitting or (self.tasks and self.tasks.runner.busy):
                self.exit();raise ValueError(a.status.get())
            if self.runtime.settings['close_to_tray']:
                if self.runtime.enable_tray():self.visible=False
            else:self.exit()
        elif action=='selection':
            self.editable()
            days={s.date for s in a.slots}|{(date.today()+timedelta(days=i)).isoformat() for i in range(2)}
            for key in ('date','day'):
                if key in request and request[key] not in days:raise ValueError('日期不在当前场次列表')
            if 'both_days' in request and not isinstance(request['both_days'],bool):raise ValueError('开关格式错误')
            seconds=self.module['parse_poll_seconds'](request.get('poll_seconds',a.poll_seconds))
            monitor_start=self.module['parse_monitor_start'](request.get('monitor_start',a.monitor_start_var.get()))
            base=f.day_times.get(request.get('day'),{}) if request.get('day') and not f.shared_times.get() else {}
            priority=request.get('priority',base.get('priority',a.selection.priority))
            if priority not in ('latest','earliest'):raise ValueError('优先级格式错误')
            times=request.get('times',base.get('times',sorted(a.selection.times)))
            if not isinstance(times,list) or any(not isinstance(t,str) or t not in {s.time for s in a.slots}|a.selection.times for t in times):raise ValueError('时段不在当前列表')
            a.poll_seconds_var.set(str(seconds));a.poll_seconds=seconds
            a.monitor_start_var.set(monitor_start)
            if 'date' in request:a.date.set(request['date'])
            if 'both_days' in request:a.both_days.set(request['both_days'])
            if request.get('day'):
                day=request['day'];date.fromisoformat(day)
                if request.get('independent') is True and f.shared_times.get():
                    # Preserve the visible shared selection, not stale per-day values.
                    for date_key in days:
                        f.day_times[date_key]={'times':sorted(a.selection.times),'priority':a.selection.priority}
                    f.shared_times.set(False)
                f.day_times[day]={'times':times,'priority':priority}
                if f.shared_times.get():a.selection.times=set(times);a.selection.priority=priority
            else:a.selection.times=set(times);a.selection.priority=priority
            a.priority_var.set(self.module['PRIORITY_LABELS'][a.selection.priority]);a.remember_selection();a.persist();a.render()
        elif action in ('stop_day','resume_day'):
            if not a.monitoring or request.get('day') not in a.target_dates:raise ValueError('该日期没有活动任务')
            getattr(a,action)(request['day'])
        elif action=='copy_day':
            self.editable()
            days={(date.today()+timedelta(days=i)).isoformat() for i in range(2)}|{s.date for s in a.slots}
            if request['source'] not in days or request['target'] not in days:raise ValueError('复制日期不在当前列表')
            a.copy_day(request['source'],request['target'])
        elif action=='book_now':
            from booking import is_badminton
            if a.client and is_badminton(a.client.court):
                raise ValueError("羽毛球请使用所选模式开始自动预约")
            index=request['index']
            if isinstance(index,bool) or not isinstance(index,int) or not 0<=index<len(a.slots):raise ValueError('场次已变化，请刷新')
            if request.get('date')!=a.slots[index].date or request.get('time')!=a.slots[index].time:raise ValueError('场次已变化，请刷新后重新确认')
            if not a.client:raise ValueError('请先登录学校账号')
            if request.get("court")!=a.client.court["area_id"] or a.slots[index].price!=0:raise ValueError("场地已变化或不是免费时段")
            a.book_now(a.slots[index])
        elif action in ('plan_save','plan_enable','plan_preview'):
            self.editable()
            old={key:getattr(f,key).get() for key in PLAN_FIELDS}
            try:
                values = dict(self.values(request))
                values.pop("window", None)  # Older desktop clients still send this field.
                has_rules = "weekly_rules" in values
                bind_court = values.pop("bind_court", False) is True
                weekly_priority = values.pop("weekly_priority", None)
                weekly_rules = values.pop("weekly_rules", None)
                self.set_vars(f,values,PLAN_FIELDS)
                if f.mode.get() not in ('once','weekly'):raise ValueError()
                candidate=f.read_plan()
            except (ValueError,TypeError):
                self.set_vars(f,old,PLAN_FIELDS)
                raise ValueError('请检查时间、星期、例外与预检时间格式') from None
            if any(isinstance(rule,dict) and isinstance(candidate.exceptions.get(day),bool)
                   for day,rule in f.plan.exceptions.items()):
                self.set_vars(f,old,PLAN_FIELDS)
                raise ValueError('该日期已有独立时段规则，请在该日规则中调整休息状态')
            if has_rules and candidate.mode == "weekly":
                try:
                    candidate.weekly_priority = weekly_priority
                    apply_weekly_rules(candidate, weekly_rules, court=a.badminton_mode() == "court")
                except ValueError:
                    self.set_vars(f,old,PLAN_FIELDS)
                    raise
            from scheduling import court_key, format_court, plan_court_info
            current_court = getattr(getattr(a, "client", None), "court", None)
            if action != 'plan_preview':
                if (not has_rules and not bind_court and action == 'plan_enable' and candidate.court and current_court
                        and court_key(candidate.court) != court_key(current_court)):
                    self.set_vars(f, old, PLAN_FIELDS)
                    raise ValueError(f"当前计划保存于「{format_court(candidate.court)}」，与当前场馆「{format_court(current_court)}」不一致，请先切回对应场馆或重新选择时段")
                try:
                    _validate_plan_slots(candidate, a)
                except ValueError:
                    self.set_vars(f, old, PLAN_FIELDS)
                    raise
                if has_rules or bind_court or (candidate.court is None and current_court is not None):
                    candidate.court = plan_court_info(current_court)
            if action == 'plan_enable' or (action == 'plan_save' and f.plan.enabled):
                f.enable_plan(candidate)
            elif action == 'plan_save':
                f.save_disabled_plan(candidate)
            else:
                if has_rules:
                    self.set_vars(f, old, PLAN_FIELDS)
                f.preview_plan(candidate)
        elif action == "plan_disable":
            f.disable_plan()
        elif action == "plan_restore":
            f.restore()
            self.recovery_status = "任务已恢复" if a.monitoring else f.plan_status.get()
        elif action == "day_rule_delete":
            self.editable()
            target = self.values(request).get("rule_day")
            if not isinstance(target, str) or not isinstance(f.plan.exceptions.get(target), dict):
                raise ValueError("该日没有特殊安排，请刷新后重试")
            old = f.plan.exceptions.pop(target)
            try:
                a.persist()
            except Exception:
                f.plan.exceptions[target] = old
                raise
            f.plan_status.set("已删除该日安排，恢复按星期规则执行")
        elif action=='day_rule':
            self.editable()
            fields=('rule_day','rule_times','rule_priority','rule_rest')
            target=self.values(request).get('rule_day')
            if isinstance(target,str) and (isinstance(f.plan.exceptions.get(target),bool) or
                    any(item.strip().startswith(target+"=") for item in f.exceptions.get().split(','))):
                raise ValueError('请先从日期例外移除该日并保存计划，再设置独立时段规则')
            old={key:getattr(f,key).get() for key in fields}
            try:
                self.set_vars(f,self.values(request),fields)
                if f.rule_priority.get() not in ('latest','earliest'):raise ValueError()
                if f.rule_day.get() not in [str(x) for x in range(1,8)]:datetime.strptime(f.rule_day.get(),'%Y-%m-%d')
                parsed_times = []
                for time_range in f.rule_times.get().split(','):
                    if time_range.strip():
                        start,end=time_range.strip().split('-');datetime.strptime(start,'%H:%M');datetime.strptime(end,'%H:%M')
                        if start >= end:
                            raise ValueError()
                        parsed_times.append(time_range.strip())
            except (ValueError,TypeError):
                self.set_vars(f,old,fields)
                raise ValueError('日期或时段格式错误') from None
            if not f.rule_rest.get() and parsed_times:
                try:
                    _validate_times_for_current_venue(parsed_times, a, court_mode=a.badminton_mode() == "court")
                except ValueError:
                    self.set_vars(f, old, fields)
                    raise
            f.save_day_rule()
        elif action=='daily_limit':
            self.editable()
            if not a.client or a.draining:
                raise ValueError("请先登录并等待当前任务结束")
            category = str(a.client.court["category_id"])
            enabled = request.get("enabled")
            if category not in ("2","3","8","9") or request.get("category") != category or type(enabled) is not bool:
                raise ValueError("请核对当前运动和每日预约设置")
            old = a.settings.get("daily_limits",{})
            a.settings["daily_limits"]={**old, category:enabled}
            try:
                a.persist()
            except Exception:
                a.settings["daily_limits"]=old
                raise
        elif action.startswith('template_'):
            self.editable()
            self.sports.template(action,request)
        elif action.startswith("catalog_") or action=="order_cancel":
            if self.offline:raise ValueError("隔离验收禁止操作线上场馆")
            self.editable()
            if action=="order_cancel":
                from tkinter import messagebox
                self.sports.cancel_order(request.get("key"),messagebox.askyesno)
            else:self.sports.catalog(action,request)
        elif action=='orders_open':
            if not self.sports.cancelling and not f.orders.loading:
                f.orders.open_cached()
        elif action=='orders_refresh':
            if self.sports.cancelling:raise ValueError("取消结果核对中")
            self.sports.cancel_message=""
            f.orders.refresh()
        elif action=='orders_filter':
            if request['kind'] not in ('有效预约','历史预约','全部记录'):raise ValueError('预约筛选格式错误')
            f.orders.kind.set(request['kind']);f.orders.filter_changed()
        elif action=='orders_page':
            if request['amount'] not in (-1,1):raise ValueError('分页格式错误')
            f.orders.move(request['amount'])
        elif action=='stats_refresh':
            if request.get('days',7) not in (7,30):raise ValueError('统计周期格式错误')
            f.stats_view.refresh(request.get('days',7))
        elif action=='stats_retention':f.stats_view.retention.set(str(request['days']));f.stats_view.apply_retention()
        elif action=='stats_clear':f.stats_view.clear()
        elif action=='settings_save':
            self.editable();v=self.values(request)
            if any(k not in SETTING_FIELDS+('hook','secret','clear_hook','clear_secret') for k in v):raise ValueError('不支持的设置项')
            # Validate the complete candidate before changing traced Tk variables.
            candidate={key:v.get(key,getattr(f,key).get()) for key in SETTING_FIELDS}
            try:
                ordered=[x.strip() for x in str(candidate['ordered']).split(',') if x.strip()]
                activated={}
                for text in str(candidate['activated']).split(','):
                    if text.strip():
                        key,value=text.strip().split('=',1);datetime.fromisoformat(value);activated[key]=value
                for key in ordered+list(activated):
                    left,right=key.split('-');datetime.strptime(left,'%H:%M');datetime.strptime(right,'%H:%M')
                if isinstance(candidate['cutoff'], bool) or int(candidate['cutoff']) < 0:raise ValueError()
            except (ValueError,TypeError):raise ValueError('策略格式错误，未保存') from None
            for key in ('hook','secret'):
                if key in v and not isinstance(v[key],str):raise ValueError('通知配置格式错误')
            for key in ('clear_hook','clear_secret'):
                if key in v and not isinstance(v[key],bool):raise ValueError('开关需要布尔值')
            was_shared=f.shared_times.get()
            self.set_vars(f,{k:value for k,value in v.items() if k in SETTING_FIELDS},SETTING_FIELDS)
            for key in ('hook','secret'):
                if v.get(key):
                    if not isinstance(v[key],str):raise ValueError('通知配置格式错误')
                    getattr(a,key).set(v[key])
                if v.get('clear_'+key):getattr(a,key).set('')
            from diagnostics import register_secrets
            register_secrets(a.hook.get(),a.secret.get())
            if was_shared!=f.shared_times.get():
                f.share_days()
                a.priority_var.set(self.module['PRIORITY_LABELS'][a.selection.priority])
            f.save_policy();f.notification_master_changed();a.persist()
        elif action=='events_save':
            v=self.values(request)
            if any(k not in f.event_notifier.settings or not isinstance(value,bool) for k,value in v.items()):raise ValueError('异常通知设置格式错误')
            f.event_notifier.configure(**v)
        elif action=='channels_save':
            v=self.values(request)
            if any(k not in ('pushplus','windows','email','serverchan','sound','token','smtp','sendkey','categories','events') for k in v):raise ValueError('渠道设置格式错误')
            f.channel_hub.configure(**{**f.channel_hub.settings,**v,'token':v.get('token') or None});f.prepare_channels()
        elif action=='channels_clear_token':f.channel_hub.clear_token()
        elif action=='notification_clear_credentials':
            channel=request.get('channel')
            if channel not in ('email','serverchan'):raise ValueError('未知渠道')
            f.channel_hub.clear_credentials(channel)
        elif action=='reminders_save':
            f.reminders.configure(**self.values(request))
            if not f.reminder_notice_for_view():f.clear_reminder_notice()
        elif action=='reminder_dismiss':f.dismiss_reminder_notice(request.get('id'))
        elif action=='identity_save':
            v=self.values(request)
            if any(k not in ('account','remember_account','auto_login') for k in v):raise ValueError('账号偏好格式错误')
            if 'account' in v:
                if not isinstance(v['account'],str):raise ValueError('账号备注格式错误')
                f.identity.account.set(v['account'])
            for key,var in (('auto_login',f.identity.auto),('remember_account',f.identity.remember)):
                if key in v:
                    if not isinstance(v[key],bool):raise ValueError('开关需要布尔值')
                    var.set(v[key])
            f.identity.save_preferences()
        elif action=='identity_clear':
            if a.login_process or f.identity.busy:raise ValueError('请先完成或关闭认证窗口')
            f.identity.clear()
        elif action=='identity_official':a.login(official=True)
        elif action in ('diagnostics','diagnostics_start'):
            if self._diag is None:
                from connection_diagnostics import ConnectionDiagnostics
                self._diag = ConnectionDiagnostics()
            self._diag.start(60)
        elif action=='diagnostics_stop':
            if self._diag:self._diag.stop()
        elif action=='diagnostics_clear':
            if self._diag:self._diag.clear()
        elif action=='runtime_save':
            v=self.values(request)
            if any(k not in self.runtime.settings or not isinstance(value,bool) for k,value in v.items()):raise ValueError('后台设置格式错误')
            self.runtime.configure(**v)
        elif action in ('notification_test','notification_retry','notification_clear'):
            channel=request.get('channel')
            from tkinter import messagebox
            if channel not in ('feishu','pushplus','windows','email','serverchan'):raise ValueError('未知渠道')
            if action=='notification_test':
                if messagebox.askyesno('测试通知','发送一条真实渠道测试通知？不计入预约成功。',parent=a):
                    f.test_notice() if channel=='feishu' else f.channel_hub.test(channel)
            elif action=='notification_retry':
                if messagebox.askyesno('重试通知','未知送达可能重复，继续重试？',parent=a):
                    a.retry_notice() if channel=='feishu' else f.channel_hub.retry(channel,allow_unknown=True)
            elif channel=='feishu':a.clear_notice()
            elif messagebox.askyesno('清除待发','停止这些待发通知？防重记录会保留。',parent=a):f.channel_hub.clear(channel)
        else:raise ValueError('不支持的操作')
        return self.snapshot()

    def run(self):
        output=sys.stdout
        binary_output=getattr(output, 'buffer', None)
        # OCR/upstream libraries may print. Reserve stdout exclusively for JSONL.
        sys.stdout=sys.stderr
        def encode(value):
            line = json.dumps(value,ensure_ascii=False)+'\n'
            return line.encode('utf-8') if binary_output is not None else line
        def respond(value):
            try:
                line = encode(value)
            except Exception:
                # Serialize the same action result again without large logs.
                # Never dispatch it twice or retry a partially written line.
                try:
                    self._log_rows_cache = {}
                    reduced = dict(value, logs=dict(all='', success='', error=''),
                        log_rows=dict(all=[], success=[], error=[]),
                        error=value.get('error') or '本机状态暂时无法完整显示，请稍后重试')
                    line = encode(reduced)
                except Exception:
                    if binary_output is not None:
                        line = (b'{"closed":true}\n' if value.get('closed') else
                                b'{"error":"\\u672c\\u673a\\u72b6\\u6001\\u6682\\u65f6\\u4e0d\\u53ef\\u7528"}\n')
                    else:
                        line = ('{"closed":true}\n' if value.get('closed') else
                                '{"error":"本机状态暂时不可用，请稍后重试"}\n')
            # All allocation/encoding above completes before touching the pipe.
            if binary_output is not None:
                binary_output.write(line);binary_output.flush()
            else:
                output.write(line);output.flush()
            if value.get('closed'):self.closed_sent=True
        self.closed_sent=False
        if self.closed:
            respond({'closed':True,'error':'软件已运行，已请求恢复原窗口'});return
        if sys.platform == 'darwin':
            from macos.web_entry import BrowserEntry
        else:
            from windows.web_entry import BrowserEntry
        browser = BrowserEntry(self.instance_name, self.requests)
        def open_browser(initial=False):
            try:
                browser.open()
                if initial and self.runtime.enable_tray():
                    self.visible=False
            except Exception:
                self.show()
                self.app.status.set('无法打开本地网页，请检查默认浏览器和网页文件')
        self.runtime.actions['web_open']=open_browser
        def browser_tick(first=False):
            try:
                if first:
                    open_browser(initial=True)
                else:
                    browser.poll()
            except Exception:
                self.show()
                self.app.status.set('无法打开本地网页，请检查默认浏览器和网页文件')
            if not self.closed:
                self.app.after(300, browser_tick)
        test_browser=sys.platform=='darwin' and bool(os.environ.get('FITNESS_WEB_TEST_DIR'))
        browser_tick((not self.offline or test_browser) and os.environ.pop('FITNESS_OPEN_BROWSER','') == '1')
        def read():
            for line in sys.stdin:
                self.requests.put(line)
            self.requests.put(None)
        threading.Thread(target=read,name='Fitness-IPC-reader',daemon=True).start()
        def tick():
            try:line=self.requests.get_nowait()
            except queue.Empty:
                self.app.after(20,tick);return
            if line is None:
                self.app.stop(manual=False,pause_plan=False)
                if self.app.submitting:
                    self.requests.put(None);self.app.after(100,tick);return
                self.exit()
                if not self.closed:
                    self.requests.put(None);self.app.after(100,tick)
                return
            reply = None
            if isinstance(line,tuple):
                payload,reply=line
                if not reply.set_running_or_notify_cancel():
                    self.app.after(20,tick)
                    return
            try:
                try:
                    if reply is None:
                        if len(line)>65536:raise ValueError('请求过大')
                        payload=json.loads(line)
                    if reply is not None and isinstance(payload,dict) and payload.get("action")=="web_open":
                        raise ValueError("打开本地网页仅适用于桌面版")
                    if (reply is None and not self.visible and isinstance(payload,dict)
                            and payload.get("action")=="snapshot"):
                        value=self.snapshot(include_logs=False)
                    elif isinstance(payload,dict) and payload.get("action")=="secret_reveal":
                        value=self.reveal_secret(payload,browser=reply is not None)
                    else:
                        value=self.dispatch(payload)
                except (ValueError,KeyError,TypeError,IndexError) as error:
                    value=self.error_snapshot(str(error) if isinstance(error,ValueError) else '请求格式错误')
                except Exception:
                    value=self.error_snapshot('操作未完成，请检查状态与本地权限')
                if reply is None:
                    respond(value)
                else:
                    reply.set_result(value)
            finally:
                if not self.closed:self.app.after(20,tick)
        self.app.after(20,tick)
        if not self.offline:self.tasks.tick()
        try:
            self.app.mainloop()
        finally:
            browser.close()
        # Tray exit may destroy the controller between requests.
        self.closed=True
        if not self.closed_sent:respond({'closed':True})
        logging.shutdown()
        if self.temp:self.temp.cleanup()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--offline',action='store_true')
    args=parser.parse_args()
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8',line_buffering=True)
    sys.stderr.reconfigure(encoding='utf-8')
    offline=args.offline
    if sys.platform=='darwin' and os.environ.get('FITNESS_WEB_TEST_DIR'):
        os.environ['FITNESS_OFFLINE_STORAGE']='1'
        from macos.runtime import web_test_directory
        web_test_directory()
        offline=True
    Bridge(offline).run()


if __name__=='__main__':main()
