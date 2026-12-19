"""Tk-thread coordinator for the serial task queue shared by both clients."""
import logging
import time

from policies import now
from queue_engine import QueueEngine
from queue_runner import QueueRunner

VALIDATION_TTL = 300
PREFLIGHT_LEAD = 60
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

    def snapshot(self):
        self._sync_session()
        state = self.engine.snapshot()
        if self.error:
            state["message"] = self.error
        state["busy"] = self.runner.busy or self._preflighting
        state["version"] = self.version
        return state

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

    def _on_validated(self, owner, day, ok):
        if ok and owner is self.app.client:
            self._validated = (owner, day, time.monotonic())
        else:
            self._validated = None

    def _is_validated(self, day):
        return (self._validated is not None
                and self._validated[0] is self.app.client
                and self._validated[1] == day
                and time.monotonic() - self._validated[2] < VALIDATION_TTL)

    def _background_prepare(self, moment):
        from booking import Booking
        if self.offline or type(self.app.client) is not Booking:
            return
        upcoming = self.engine.next_start(moment)
        if not upcoming:
            return
        start, day = upcoming
        lead = (start - moment).total_seconds()
        owner = self.app.client
        if 0 < lead <= PREFLIGHT_LEAD:
            if self._is_validated(day) or time.monotonic() < self._preflight_retry_at:
                return
            self._preflighting = True

            def done(_result, error):
                self._preflighting = False
                if not error and owner is self.app.client and self.engine.running:
                    self._validated = (owner, day, time.monotonic())
                    self._last_keepalive = time.monotonic()
                    self._preflight_retry_at = 0.0
                else:
                    self._preflight_retry_at = time.monotonic() + 10
                if not error and not self.app._closing:
                    self.step()

            if self.app.work(lambda: self.app.features.validate_client(owner, target_days=(day,)), done) is False:
                self._preflighting = False
        elif lead > PREFLIGHT_LEAD and time.monotonic() - self._last_keepalive >= KEEPALIVE_INTERVAL:
            self._preflighting = True
            self._last_keepalive = time.monotonic()

            def keepalive():
                from types import SimpleNamespace
                from identity import IdentityManager
                manager = IdentityManager(storage=SimpleNamespace(load=self.app.storage_load, save=self.app.storage_save))
                status = manager.validate(owner, force=True)
                if status.state == "expired" and manager.preferences.get("auto_login"):
                    manager.renew(owner)
                    status = manager.validate(owner, force=True)
                return status

            def kept(_status, _error):
                self._preflighting = False
                self._last_keepalive = time.monotonic()
                if not self.app._closing:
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
            if status in ("unknown", "failed"):
                self._validated = None
            self.engine.finish(status, message, now().replace(tzinfo=None))
            if (status in ("success", "failed") or (status == "retry" and not self.app.busy and not self.app.draining)) and not self.app._closing:
                self.step()
        except Exception:
            self._halt()

    def step(self):
        if self.app._test_processing or self.error or self.runner.busy or self._preflighting or self.engine.paused or not self.engine.running:
            return
        try:
            if self.owner is not self.app.client:
                self.command("queue_stop", {})
                self.error = "登录状态变化，多任务已停止"
                return
            self.check()
            moment = now().replace(tzinfo=None)
            task = self.engine.tick(moment)
            if task:
                skip = self._is_validated(task["date"])
                self.runner.attempt(task, self.done, skip_validate=skip, on_validated=self._on_validated)
            else:
                self._background_prepare(moment)
        except Exception:
            self._halt()

    def tick(self):
        if not self.app._closing:
            self.step()
            self.app.after(500, self.tick)
