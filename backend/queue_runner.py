"""One serial booking attempt. Scheduling and persistence belong to QueueEngine."""
from contextlib import nullcontext
from copy import copy, deepcopy
from datetime import datetime
from threading import Event

from booking import Booking, Cancelled, RetryLater, SafeError, badminton_mode
from diagnostics import logger
from policies import BEIJING, SubmissionGuard, now


UNKNOWN = ("unknown", "提交结果待核对，请检查官方预约记录")


class QueueRunner:
    def __init__(self, app):
        self.app = app
        self._cancel = None
        self._rotations = {}

    @property
    def busy(self):
        return self._cancel is not None

    def stop(self):
        if self.busy:
            self._cancel.set()

    def attempt(self, task, done, *, skip_validate=False, on_validated=None):
        if self.busy:
            raise RuntimeError("正在执行其他预约任务")
        app = self.app
        owner = app.client
        test_minutes = app.test_minutes if app.test_mode else None
        test_token = None
        validated = False
        task = deepcopy(task)
        event = Event()
        self._cancel = event

        def perform():
            nonlocal test_token, validated
            # Share authentication, HTTP lock and durable ledger. use_court clears
            # rotation in place, so detach that mutable field before calling it.
            client = copy(owner)
            client._court_rotation = {}
            client.use_court(task["court"])
            day = task["date"]
            mode = badminton_mode(client.court)
            if mode == "time":
                key = (client.account, task["id"])
                previous = self._rotations.get(key, {})
                client._court_rotation = {k: v for k, v in previous.items() if k[0] == day}
                self._rotations[key] = client._court_rotation

            deadline = (datetime.fromisoformat(task["deadline"]).replace(tzinfo=BEIJING)
                        if task.get("deadline") else None)

            def allowed():
                return (not event.is_set() and app.client is owner and not app._closing
                        and (deadline is None or now() < deadline))

            def check(*_):
                if not allowed():
                    raise Cancelled("本次任务已停止或到期")

            check()
            if not skip_validate:
                app.features.validate_client(client, progress=check, target_days=(day,))
                validated = True
            if type(client) is Booking:
                client.warm_hot_path()
            check()
            legacy = client.day_state(day)
            sport = client.sport_locks(day)
            locked = client.locked_times(day)
            if legacy == "unknown" or "unknown" in sport.values() or "unknown" in locked.values():
                return UNKNOWN
            limit = task["daily_limit"] if "daily_limit" in task else app.daily_limit(client)
            if legacy or (limit and sport):
                return "success", "当日已有官方预约，未重复提交"

            slots = client.query()
            check()
            times = {s.time for s in slots if s.date == day} if mode == "court" else set(task["times"])
            if times and times <= locked.keys():
                return "success", "所选时段已有官方预约，未重复提交"
            policy = app.features.policy
            slot = policy.choose(slots, day, times - locked.keys(), task["priority"], use_order=False)
            if slot is None:
                return "retry", "目标时段暂无可用名额，等待重试"

            solver = app.prepare_solver()
            check()
            guard = SubmissionGuard(event, slot, (), policy)
            if test_minutes is not None:
                test_token = app.test_cancellations.prepare(client, slot, test_minutes, cancel_event=guard)
                check()
            try:
                with (client.fast_path() if type(client) is Booking else nullcontext()):
                    client.auto_book(slot, solver, guard, submit_gate=allowed)
            except Exception as error:
                # A pending journal entry outranks even a cancellation or timeout.
                try:
                    if client.slot_state(slot) == "unknown":
                        return UNKNOWN
                except Exception:
                    return UNKNOWN
                if not isinstance(error, SafeError):
                    return UNKNOWN
                raise
            return slot

        def report(status, message, *, keep_validation=False):
            if callable(on_validated):
                if keep_validation and validated:
                    on_validated(owner, task["date"], True)
                elif not keep_validation:
                    on_validated(owner, task["date"], False)
            title = task.get("title", "")
            if status == "success":
                logger.info("队列任务完成 title=%s date=%s result=%s", title, task["date"], message)
            elif status == "retry":
                logger.info("队列任务等待重试 title=%s date=%s reason=%s", title, task["date"], message)
            else:
                logger.warning("队列任务结束 status=%s title=%s date=%s reason=%s", status, title, task["date"], message)
            done(status, message)

        def finish(result, error):
            self._cancel = None
            if isinstance(error, Cancelled):
                report("retry", "本次任务已停止或到期")
            elif isinstance(error, RetryLater):
                reason = str(error) or "核对或预约未成功，等待重试"
                # Post-validation query/precheck timeouts must not wipe a valid
                # session/order check and drag the opening window into full order syncs.
                validation_ok = skip_validate or validated
                report("retry", reason, keep_validation=validation_ok)
            elif error is not None:
                report("failed", str(error) if isinstance(error, SafeError) else "任务执行失败，请核对登录和预约记录")
            elif isinstance(result, tuple):
                report(*result, keep_validation=result[0] != "unknown")
            else:
                if test_minutes is not None:
                    if not app.register_test_success(owner, result, test_minutes, test_token):
                        report("unknown", "预约已成功，自动取消登记失败，请立即核对并手动取消")
                        return
                try:
                    app.features.notify_success(result, account=owner.account)
                    if app.client is owner:
                        app.features.orders.add_receipt(result, owner.account)
                    app.enqueue_feishu_notice(result, owner.account)
                except Exception:
                    logger.exception("多任务预约已成功，通知或回执未更新")
                report("success", f"预约成功 · {result.time} {result.area_name}", keep_validation=True)

        try:
            accepted = app.work(perform, finish)
        except Exception:
            self._cancel = None
            raise
        if accepted is False:
            self._cancel = None
            done("retry", "正在等待其他操作结束")
