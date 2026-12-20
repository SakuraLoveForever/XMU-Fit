"""One serial booking attempt. Scheduling and persistence belong to QueueEngine."""
from contextlib import nullcontext
from copy import copy, deepcopy
from datetime import datetime, timedelta
import time
from threading import Event

from booking import Booking, Cancelled, RetryLater, SafeError, CapacityFull, AuthenticationExpired, PreSubmitAuthenticationExpired, badminton_mode
from diagnostics import logger
from policies import BEIJING, SubmissionGuard, now


UNKNOWN = ("unknown", "提交结果待核对，请检查官方预约记录")


class QueueRunner:
    def __init__(self, app):
        self.app = app
        self._cancel = None
        self._rotations = {}
        self.receipt = None

    @property
    def busy(self):
        return self._cancel is not None

    def stop(self):
        if self.busy:
            self._cancel.set()

    def attempt(self, task, done, *, skip_validate=False, on_validated=None, queue_courts=None):
        if self.busy:
            raise RuntimeError("正在执行其他预约任务")
        self.receipt = None
        app = self.app
        owner = app.client
        test_minutes = app.test_minutes if app.test_mode else None
        test_token = None
        validated = False
        renewed = False
        began = time.perf_counter()
        sport = {'2':'乒乓球','3':'羽毛球','8':'健身房','9':'网球'}.get(str(task.get('court', {}).get('category_id')), '其他')
        task = deepcopy(task)
        deadline = (datetime.fromisoformat(task['deadline']).replace(tzinfo=BEIJING) if task.get('deadline') else None)
        deadline_monotonic = task.get('_deadline_monotonic', float('inf'))
        if deadline is not None:
            offset = owner.client.booking_offset() if type(owner) is Booking else 0
            remaining = (deadline - (now() + timedelta(seconds=offset))).total_seconds()
            deadline_monotonic = min(deadline_monotonic, time.monotonic() + max(0, remaining))
        event = Event()
        self._cancel = event

        def perform():
            nonlocal test_token, validated, renewed
            # Share authentication, HTTP lock and durable ledger. use_court clears
            # rotation in place, so detach that mutable field before calling it.
            client = copy(owner)
            client._court_rotation = {}
            client._candidate_slots = ()
            client.use_court(task["court"])
            day = task["date"]
            mode = badminton_mode(client.court)
            if mode == "time":
                key = (client.account, task["id"])
                previous = self._rotations.get(key, {})
                client._court_rotation = {k: v for k, v in previous.items() if k[0] == day}
                self._rotations[key] = client._court_rotation

            def allowed():
                offset = owner.client.booking_offset() if type(owner) is Booking else 0
                return (not event.is_set() and app.client is owner and not app._closing
                        and time.monotonic() < deadline_monotonic
                        and (deadline is None or now() + timedelta(seconds=offset) < deadline))

            def check(*_):
                if not allowed():
                    raise Cancelled("本次任务已停止或到期")

            check()
            if not skip_validate and not validated:
                kwargs = dict(queue_courts=queue_courts) if queue_courts is not None else {}
                app.features.validate_client(client, progress=check, target_days=(day,), **kwargs)
                owner._monitor_order_states = getattr(client, '_monitor_order_states', {})
                validated = True
            legacy = client.day_state(day)
            sport_locks = client.sport_locks(day)
            locked = client.locked_times(day)
            if legacy == "unknown" or "unknown" in sport_locks.values() or "unknown" in locked.values():
                return UNKNOWN
            limit = task["daily_limit"] if "daily_limit" in task else app.daily_limit(client)
            if legacy or (limit and sport_locks):
                return "success", "当日已有官方预约，未重复提交"
            if type(client) is Booking:
                client.warm_hot_path(query_only=True)
            check()

            def recover_authentication():
                nonlocal renewed, validated
                check()
                if renewed:
                    raise AuthenticationExpired('学校登录续登未完成，请重新验证账号')
                renewed = True
                kwargs = dict(queue_courts=queue_courts) if queue_courts is not None else {}
                try:
                    app.features.validate_client(client, progress=check, target_days=(day,), renew_expired=True, **kwargs)
                except Cancelled:
                    raise
                except Exception:
                    raise AuthenticationExpired('学校登录续登未完成，请重新验证账号') from None
                owner._monitor_order_states = getattr(client, '_monitor_order_states', {})
                validated = True
                check()

            try:
                planned = task.get('_planned_start')
                delay_ms = max(0, ((now() + timedelta(seconds=owner.client.booking_offset())) - datetime.fromisoformat(planned).replace(tzinfo=BEIJING)).total_seconds() * 1000) if planned and type(owner) is Booking else 0
                logger.info('预约阶段耗时 phase=query_start outcome=started sport=%s elapsed_ms=%.1f', sport, delay_ms)
                slots = client.query()
            except PreSubmitAuthenticationExpired:
                recover_authentication()
                return perform()
            logger.info('预约阶段耗时 phase=query outcome=success sport=%s elapsed_ms=%.1f', sport, (time.perf_counter() - began) * 1000)
            check()
            times = {s.time for s in slots if s.date == day} if mode == "court" else set(task["times"])
            if times and times <= locked.keys():
                return "success", "所选时段已有官方预约，未重复提交"
            policy = app.features.policy
            slot = policy.choose(slots, day, times - locked.keys(), task["priority"], use_order=False)
            if slot is None:
                return "retry", "目标时段暂无可用名额，等待重试"
            logger.info('预约阶段耗时 phase=candidate outcome=success sport=%s elapsed_ms=%.1f', sport, (time.perf_counter() - began) * 1000)

            solver = app.prepare_solver()
            check()
            attempted = set()
            while slot is not None:
                attempted.add(slot.key)
                guard = SubmissionGuard(event, slot, (), policy)
                if test_minutes is not None:
                    test_token = app.test_cancellations.prepare(client, slot, test_minutes, cancel_event=guard)
                    check()
                try:
                    with (client.fast_path() if type(client) is Booking else nullcontext()):
                        client.auto_book(slot, solver, guard, submit_gate=allowed)
                    return slot
                except PreSubmitAuthenticationExpired:
                    if client.slot_state(slot) == 'unknown':
                        return UNKNOWN
                    recover_authentication()
                    return perform()
                except CapacityFull:
                    # Only an explicit rejection allows another already-authorized candidate.
                    check()
                    if len(attempted) >= 3:
                        raise
                    candidates = getattr(client, '_candidate_slots', ()) if mode == 'time' else slots
                    if not any(s.key not in attempted and s.remaining > 0 and s.date == day and s.time in times for s in candidates):
                        raise
                    # Bound same-response fallback and refresh after any rejected attempt.
                    try:
                        slots = client.query()
                    except PreSubmitAuthenticationExpired:
                        recover_authentication()
                        return perform()
                    candidates = getattr(client, '_candidate_slots', slots) if mode == 'time' else slots
                    slot = policy.choose([s for s in candidates if s.key not in attempted], day,
                                         times - client.locked_times(day).keys(), task['priority'], use_order=False)
                    if slot is None:
                        raise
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

        def report(status, message, *, keep_validation=False):
            logger.info('预约阶段耗时 phase=total outcome=%s sport=%s elapsed_ms=%.1f', status, sport, (time.perf_counter() - began) * 1000)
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
                validation_ok = (skip_validate or validated) and not isinstance(error, AuthenticationExpired)
                report("retry", reason, keep_validation=validation_ok)
            elif error is not None:
                report("failed", str(error) if isinstance(error, SafeError) else "任务执行失败，请核对登录和预约记录", keep_validation=isinstance(error, SafeError) and not isinstance(error, AuthenticationExpired) and (skip_validate or validated))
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
                from queue_engine import QueueEngine
                self.receipt = dict(order=QueueEngine.receipt_key(getattr(result, "confirmed_id", "")),
                                    time=result.time, stadium=str(result.stadium_id),
                                    venue=str(result.venue_id), area=str(result.column_id))
                if not self.receipt["order"]:
                    self.receipt = None
                report("success", f"预约成功 · {result.time} {result.area_name}", keep_validation=True)

        try:
            accepted = app.work(perform, finish)
        except Exception:
            self._cancel = None
            raise
        if accepted is False:
            self._cancel = None
            done("retry", "正在等待其他操作结束")
