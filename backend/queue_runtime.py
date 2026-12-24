"""Tk-thread coordinator for the serial task queue shared by both clients."""
import logging
import json
from copy import copy
from datetime import timedelta
import time

from policies import now
from diagnostics import logger
from queue_engine import QueueEngine
from queue_runner import QueueRunner

VALIDATION_TTL = 420
PREFLIGHT_LEAD = 120
LOGIN_LEAD = 300
WARM_LEAD = 30
FINAL_WARM_LEAD = 6
KEEPALIVE_INTERVAL = 600


class QueueRuntime:
    def __init__(self, app, sports, offline):
        self.app, self.sports, self.offline = app, sports, offline
        self.engine = QueueEngine(app, sports)
        self.runner = QueueRunner(app)
        self.error = ""
        self.owner = None
        self.version = 0
        self.session = None
        self._validated = None
        self._preflighting = False
        self._preflight_retry_at = 0.0
        self._last_keepalive = time.monotonic()
        self._prepared_opening = None
        self._final_warm_opening = None
        self._login_opening = None
        self._wake_clock = None
        self._preflight_epoch = 0
        self._slot_tables = []
        self._slot_preview = {}

    @property
    def occupied(self):
        return self.engine.running or self.engine.paused or self.runner.busy or self._preflighting

    def _sync_session(self):
        if self.session is not self.app.client:
            self.session = self.app.client
            self.version += 1
            self.error = ""
            self._validated = None
            self._preflight_retry_at = 0.0
            self._slot_tables = []
            self._slot_preview = {}

    def snapshot(self):
        self._sync_session()
        state = self.engine.snapshot(self._moment())
        if self.error:
            state["message"] = self.error
        state["busy"] = self.runner.busy or self._preflighting
        state["version"] = self.version
        state["slot_tables"] = self._slot_tables
        state["slot_preview"] = self._slot_preview
        return state

    def read_slot_times(self, request):
        """Read a task's own timetable without applying its court to the lobby."""
        self._sync_session()
        if request.get("version", self.version) != self.version:
            raise ValueError("账号或队列已变更，请重新打开任务")
        a = self.app
        if self.offline or not a.client:
            raise ValueError("请先登录学校账号，再核对场馆时段")
        if (self.occupied or a.features.plan.enabled or a.busy or a.monitoring or a.submitting or a.draining
                or a.login_process or self.sports.directory.get("loading") or self._slot_preview.get("loading")):
            raise ValueError("请等待当前操作结束后再核对时段")
        data = self.engine._sync()
        task = next((t for t in data["tasks"] if t["id"] == request.get("id")), None)
        if request.get("id") and task is None:
            raise ValueError("任务已变更，请重新打开")
        if task is not None:
            court = dict(task["court"])
        else:
            preset = self.sports._saved().get(request.get("preset"))
            if not preset:
                raise ValueError("任务或模板已失效，请重新打开")
            court = dict(preset["court"])
        scope = {key: court.get(key, "") for key in
                 ("category_id", "stadium_id", "venue_id", "area_id", "badminton_mode")}
        owner = a.client
        version = self.version
        self._slot_preview = dict(scope=scope, loading=True, error="")
        preview = self._slot_preview

        def read():
            client = copy(owner)
            client._court_rotation = {}
            client.use_court(court)
            rows = client.query()
            days = {}
            for row in rows:
                if row.price == 0:
                    days.setdefault(row.date, set()).add(row.time)
            coverage = {day: dict(complete=bool(value.get('complete')), opened=bool(value.get('opened')))
                        for day, value in getattr(client, '_query_timetable', {}).items()}
            return dict(scope=scope, days={day: sorted(times) for day, times in days.items()}, coverage=coverage)

        def done(table, error):
            if self._slot_preview is not preview:
                return
            if owner is not a.client or version != self.version:
                self._slot_preview = {}
                return
            self._slot_preview = dict(scope=scope, loading=False,
                                      error="场馆时段读取失败，现有选择待核验，请稍后重试" if error else "")
            if not error:
                self._slot_tables = [t for t in self._slot_tables if t["scope"] != scope] + [table]

        if a.work(read, done) is False:
            self._slot_preview = dict(scope=scope, loading=False, error="请等待当前操作结束后再核对时段")
            raise ValueError(self._slot_preview["error"])

    def check(self):
        a = self.app
        if self.offline or not a.client:
            raise ValueError("请先登录学校账号，再启动多任务预约")
        if a.features.plan.enabled:
            raise ValueError("请先关闭预约计划")
        if (a.monitoring or a.busy or a.submitting or a.draining or a.queued_action or a.login_process
                or self.runner.busy or self._preflighting or self.sports.cancelling or self.sports.directory.get("loading")
                or a.features.identity.busy or (not a.test_mode and a.test_cancellations.has_pending(a.test_account()))):
            raise ValueError("请等待当前预约、登录或订单核对结束")

    def command(self, action, request):
        self._sync_session()
        if request.get("version", self.version) != self.version:
            raise ValueError("账号或队列已变更，请检查最新任务")
        if action in ("queue_start", "queue_resume"):
            self.check()
            if action == "queue_resume" and self.owner is not self.app.client:
                raise ValueError("账号状态已变化，请停止并重新开始")
        elif action == "queue_save" and (self.runner.busy or self._preflighting):
            raise ValueError("请等待在途操作结束")
        self.engine.command(action, request)
        if action in ("queue_save", "queue_start", "queue_resume", "queue_stop", "queue_pause"):
            self._prepared_opening = self._final_warm_opening = self._login_opening = None
            self._preflight_epoch += 1
        if action == "queue_save":
            self.version += 1
        if action in ("queue_pause", "queue_stop"):
            self._validated = None
            self.runner.stop()
        elif action in ("queue_start", "queue_resume"):
            self._validated = None
            self._preflight_retry_at = 0.0
            self._last_keepalive = time.monotonic()
            self.owner = self.app.client
            self.app.features.recovery_attempted = True
        self.error = ""
        self.app.features.sync_runtime()

    def _generation(self):
        value = getattr(getattr(self.app.client, "client", None), "session_generation", 0)
        return value if type(value) is int else 0

    def _scope(self, day):
        return json.dumps(self.engine.day_tasks(day), sort_keys=True, ensure_ascii=False)

    def _token(self, day):
        return (self.app.client, getattr(self.app.client, "account", None),
                self._generation(), self.version, day, self._scope(day))

    def _on_validated(self, owner, day, ok):
        # Only callbacks from a worker given all day scopes can establish coverage.
        if ok and owner is self.app.client:
            self._validated = (self._token(day), time.monotonic(), time.time())
        else:
            self._validated = None

    def _is_validated(self, day):
        if self._validated is None:
            return False
        token, mono, wall = self._validated
        age = time.monotonic() - mono
        wall_age = time.time() - wall
        return (token == self._token(day) and 0 <= age < VALIDATION_TTL
                and abs(wall_age - age) < 2)

    def _moment(self):
        moment = now()
        clock = getattr(getattr(self.app.client, "client", None), "booking_offset", None)
        offset = clock() if callable(clock) else 0
        if type(offset) in (int, float):
            moment += timedelta(seconds=offset)
        return moment.replace(tzinfo=None)

    def _backoff(self):
        value = getattr(getattr(self.app.client, "client", None), "retry_not_before", 0)
        return max(0, value - time.monotonic()) if type(value) in (int, float) else 0

    def _background_prepare(self, moment):
        from booking import Booking, RetryLater
        if self.offline or type(self.app.client) is not Booking or self._backoff():
            return
        upcoming = self.engine.next_start(moment)
        if not upcoming:
            return
        start, day = upcoming
        lead = (start - moment).total_seconds()
        owner = self.app.client
        opening = (start, self._token(day))
        epoch, version, scope = self._preflight_epoch, self.version, self._scope(day)
        session_generation = self._generation()

        def trace(stage, event, error=None):
            # Log only the exception type. Login and order errors can contain private data.
            write = logger.warning if error is not None else logger.info
            write('队列预检%s stage=%s date=%s opening=%s%s', event, stage, day,
                  start.strftime('%H:%M:%S'), ' error=' + type(error).__name__ if error is not None else '')

        def alert(error, stage):
            trace(stage, '失败' if error is not None else '完成', error)
            from booking import QualificationError
            if stage=='qualification' and not isinstance(error,QualificationError):return
            if (error is not None and owner is self.app.client and self.engine.running
                    and not self.engine.paused and not self.app._closing
                    and session_generation == self._generation()
                    and epoch == self._preflight_epoch and version == self.version
                    and scope == self._scope(day) and self._moment() < start):
                notify=getattr(self.app.features,'preflight_failed',None)
                if callable(notify):
                    try:notify(owner,day,start,error,stage,moment=self._moment())
                    except Exception:pass

        if time.monotonic() < self._preflight_retry_at:
            return
        if 0 < lead <= PREFLIGHT_LEAD and not self._is_validated(day):
            self._preflighting = True
            version, scope = self.version, self._scope(day)
            courts = tuple(task["court"] for task in self.engine.day_tasks(day))

            def done(_result, error):
                self._preflighting = False
                alert(error,'orders')
                if (not error and owner is self.app.client and self.engine.running
                        and not self.engine.paused and version == self.version
                        and scope == self._scope(day)):
                    self._on_validated(owner, day, True)
                    self._last_keepalive = time.monotonic()
                    self._preflight_retry_at = 0.0
                else:
                    self._preflight_retry_at = time.monotonic() + 10
                if not error and not self.app._closing:
                    self.step()

            def validate_orders():
                trace('orders', '开始')
                return self.app.features.validate_client(
                    owner, target_days=(day,), queue_courts=courts)

            if self.app.work(validate_orders, done) is False:
                self._preflighting = False
        elif (15 <= lead <= WARM_LEAD and self._is_validated(day)
              and self._prepared_opening != opening):
            court = self.engine.first_court(start, day)
            if court is None:
                return
            self._preflighting = True

            def warm():
                trace('qualification', '开始')
                client = copy(owner)
                client._court_rotation = {}
                client.use_court(court)
                client.warm_hot_path(qualification=True, deadline=time.monotonic() + lead - 5)

            def warmed(_result, error):
                self._preflighting = False
                alert(error,'qualification')
                if not error and owner is self.app.client and opening == (start, self._token(day)):
                    self._prepared_opening = opening
                else:
                    self._preflight_retry_at = time.monotonic() + 10
                    if error and owner is self.app.client:
                        from booking import SafeError
                        if isinstance(error, SafeError) and not isinstance(error, RetryLater):
                            self.engine.message = '首选场馆资格需要处理，请在官方小程序核对；其他任务按计划继续'
                            logging.getLogger('fitness').warning('场馆资格准备未通过，请在官方小程序核对')
                if not error and not self.app._closing:
                    self.step()

            if self.app.work(warm, warmed) is False:
                self._preflighting = False
        elif (3 <= lead <= FINAL_WARM_LEAD and self._is_validated(day)
              and self._prepared_opening == opening and self._final_warm_opening != opening):
            court = self.engine.first_court(start, day)
            if court is None:
                return
            self._preflighting = True
            budget = round(max(0.5, min(2.0, (lead - 2.0) / 2)), 2)
            timeout = (min(1.5, budget), budget)

            def refresh_keepalive():
                trace('keepalive', '开始')
                owner.api.get_venue_config(int(court['stadium_id']), int(court['venue_id']), int(court['category_id']), timeout=timeout)

            def refreshed(_result, error):
                self._preflighting = False
                trace('keepalive', '失败' if error is not None else '完成', error)
                if owner is self.app.client and opening == (start, self._token(day)):
                    self._final_warm_opening = opening
                if not error and not self.app._closing:
                    self.step()

            if self.app.work(refresh_keepalive, refreshed) is False:
                self._preflighting = False
        elif ((PREFLIGHT_LEAD < lead <= LOGIN_LEAD and self._login_opening != opening)
              or (lead > LOGIN_LEAD and time.monotonic() - self._last_keepalive >= KEEPALIVE_INTERVAL)):
            self._preflighting = True
            self._last_keepalive = time.monotonic()
            # Read Tk settings before starting the worker.
            prewarm = getattr(self.app.features, "prewarm", None)
            load_solver = bool(prewarm.get()) if prewarm is not None else False

            def keepalive():
                if lead <= LOGIN_LEAD:
                    trace('login', '开始')
                from types import SimpleNamespace
                from identity import IdentityManager
                manager = IdentityManager(storage=SimpleNamespace(load=self.app.storage_load, save=self.app.storage_save))
                status = manager.validate(owner, force=True)
                if status.state == "expired" and manager.preferences.get("auto_login"):
                    manager.renew(owner)
                    status = manager.validate(owner, force=True)
                if status.state != "valid":
                    raise RetryLater(status.label)
                if load_solver:
                    self.app.prepare_solver()
                return status

            def kept(_status, error):
                self._preflighting = False
                if lead <= LOGIN_LEAD:alert(error,'login')
                self._last_keepalive = time.monotonic()
                if not error and owner is self.app.client:
                    if lead <= LOGIN_LEAD:
                        self._login_opening = (start, self._token(day))
                elif error:
                    self._preflight_retry_at = time.monotonic() + 10
                if not error and not self.app._closing:
                    self.step()

            if self.app.work(keepalive, kept) is False:
                self._preflighting = False

    def _halt(self):
        self._validated = None
        self.error = "多任务已中断，请到我的预约核对结果后再启动"
        logging.exception("多任务预约中断")
        self.runner.stop()
        try:
            self.engine.command("queue_stop", {})
        except Exception:
            logging.exception("停止队列失败")

    def done(self, status, message):
        try:
            if status == "unknown":
                self._validated = None
            self.engine.finish(status, message, self._moment(),
                               receipt=getattr(self.runner, "receipt", None),
                               fast_retry=bool(getattr(self.runner, "fast_retry", False)))
            if (status in ("success", "failed") or (status == "retry" and not self.app.busy and not self.app.draining)) and not self.app._closing:
                self.step()
        except Exception:
            self._halt()

    def step(self):
        wake = time.monotonic()
        previous = self._wake_clock
        self._wake_clock = wake
        if (previous is not None and wake - previous > max(30, self.app.poll_seconds * 3)
                and self._validated is not None and self._validated[1] <= previous):
            # A stopped event loop or a resumed machine must recheck the ledger.
            self._validated = None
            self._prepared_opening = self._final_warm_opening = self._login_opening = None
        if self.app._test_processing or self.error or self.runner.busy or self._preflighting or self.engine.paused or not self.engine.running:
            return
        try:
            if self.owner is not self.app.client:
                self.command("queue_stop", {})
                self.error = "登录状态变化，多任务已停止"
                return
            self.check()
            moment = self._moment()
            if self._backoff():
                return
            task = self.engine.tick(moment)
            if task:
                skip = self._is_validated(task["date"])
                courts = tuple(t["court"] for t in self.engine.day_tasks(task["date"]))
                token = self._token(task["date"])

                def validated(owner, day, ok):
                    current = self._token(day)
                    # A successful authenticated renewal may advance generation.
                    stable = token[:2] == current[:2] and token[3:] == current[3:]
                    self._on_validated(owner, day, ok and stable)

                self.runner.attempt(task, self.done, skip_validate=skip,
                                    on_validated=validated, queue_courts=courts)
            else:
                self._background_prepare(moment)
        except Exception:
            self._halt()

    def tick(self):
        if self.app._closing:
            return
        delay = 500
        try:
            self.step()
            if not self.runner.busy and not self._preflighting and not self._backoff():
                moment = self._moment()
                target = self.engine.next_wake(moment)
                if target is not None:
                    remaining = (target - moment).total_seconds()
                    if remaining < .5:
                        delay = max(1, int(remaining * 1000))
        except Exception:
            self._halt()
        finally:
            if not self.app._closing:
                self.app.after(delay, self.tick)
