"""Tk-thread coordinator for the serial task queue shared by both clients."""
import logging

from policies import now
from queue_engine import QueueEngine
from queue_runner import QueueRunner


class QueueRuntime:
    def __init__(self, app, sports, offline):
        self.app, self.sports, self.offline = app, sports, offline
        self.engine = QueueEngine(app, sports)
        self.runner = QueueRunner(app)
        self.error = ""
        self.owner = None
        self.version = 0
        self.session = None

    @property
    def occupied(self):
        return self.engine.running or self.engine.paused or self.runner.busy

    def _sync_session(self):
        if self.session is not self.app.client:
            self.session = self.app.client
            self.version += 1
            self.error = ""

    def snapshot(self):
        self._sync_session()
        state = self.engine.snapshot()
        if self.error:
            state["message"] = self.error
        state["busy"] = self.runner.busy
        state["version"] = self.version
        return state

    def check(self):
        a = self.app
        if self.offline or not a.client:
            raise ValueError("请先登录学校账号，再启动多任务预约")
        if a.features.plan.enabled:
            raise ValueError("请先关闭预约计划")
        if (a.monitoring or a.busy or a.submitting or a.draining or a.queued_action or a.login_process
                or self.runner.busy or self.sports.cancelling or self.sports.directory.get("loading")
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
        elif action == "queue_save" and self.runner.busy:
            raise ValueError("请等待在途操作结束")
        self.engine.command(action, request)
        if action == "queue_save":
            self.version += 1
        if action in ("queue_pause", "queue_stop"):
            self.runner.stop()
        elif action in ("queue_start", "queue_resume"):
            self.owner = self.app.client
            self.app.features.recovery_attempted = True
        self.error = ""
        self.app.features.sync_runtime()

    def _halt(self):
        self.error = "多任务已中断，请到我的预约核对结果后再启动"
        logging.exception("多任务预约中断")
        self.runner.stop()
        try:
            self.engine.command("queue_stop", {})
        except Exception:
            logging.exception("停止队列失败")

    def done(self, status, message):
        try:
            self.engine.finish(status, message, now().replace(tzinfo=None))
            if status == "failed" and not self.app._closing:
                self.step()
        except Exception:
            self._halt()

    def step(self):
        if self.app._test_processing or self.error or self.runner.busy or self.engine.paused or not self.engine.running:
            return
        try:
            if self.owner is not self.app.client:
                self.command("queue_stop", {})
                self.error = "登录状态变化，多任务已停止"
                return
            self.check()
            task = self.engine.tick(now().replace(tzinfo=None))
            if task:
                self.runner.attempt(task, self.done)
        except Exception:
            self._halt()

    def tick(self):
        if not self.app._closing:
            self.step()
            self.app.after(500, self.tick)
