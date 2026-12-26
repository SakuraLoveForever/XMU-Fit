"""One serial booking attempt. Scheduling and persistence belong to QueueEngine."""
from contextlib import nullcontext
from copy import copy, deepcopy
from datetime import datetime, timedelta
import time
from threading import Event

from booking import Booking, Cancelled, RetryLater, SafeError, CapacityFull, AuthenticationExpired, PreSubmitAuthenticationExpired, badminton_mode
from diagnostics import logger, redact
from policies import BEIJING, SubmissionGuard, now, prefer_roomier


UNKNOWN = ("unknown", "提交结果待核对，请检查官方预约记录")


def adjacent_times(slots, day, targets):
    """One position either side in the returned same-day timetable, including full slots."""
    timetable = sorted({s.time for s in slots if s.date == day})
    neighbors = set()
    for index, value in enumerate(timetable):
        if value in targets:
            neighbors.update(timetable[max(0, index - 1):index + 2])
    return neighbors - targets


def covered_time(target, timetable):
    """Absence is conclusive only inside a continuous returned time range."""
    start, end = target.split('-')
    cursor = start
    for interval in sorted(timetable):
        left, right = interval.split('-')
        if left <= cursor < right:
            cursor = right
        if cursor >= end:
            return True
    return False


def timetable_check(client, slots, day, targets):
    returned = {s.time for s in slots if s.date == day}
    missing = targets - returned
    evidence = getattr(client, '_query_timetable', {}).get(day, {})
    complete = bool(evidence.get('complete') and evidence.get('opened') and returned
                    and all(covered_time(t, returned) for t in missing))
    return returned, missing, complete


def failure_kind(message):
    if message.startswith('提交预约失败'):
        return 'submit'
    if '不存在' in message:
        return 'missing'
    if '不完整' in message or '未返回' in message:
        return 'incomplete'
    if '网络' in message or '超时' in message:
        return 'network'
    if '未开放' in message or '暂时受限' in message:
        return 'unopened'
    if '验证码' in message:
        return 'captcha'
    if '策略' in message:
        return 'policy'
    if any(word in message for word in ('教学占用', '学校锁定', '收费')):
        return 'unavailable'
    if '已满' in message or '暂无可用' in message:
        return 'full'
    return 'other'


def query_details(rows, day):
    details = {}
    for row in rows:
        if row.date == day:
            # Never copy school lock text or area names into diagnostics.
            reason = getattr(row, 'unavailable_reason', '') or ('可约' if row.remaining > 0 else getattr(row, 'availability_label', '状态未知'))
            details.setdefault(row.time, []).append((str(row.column_id), row.remaining, reason))
    return {tm: tuple(sorted(values)) for tm, values in details.items()}


def record_query(evidence, client, slots, day, mode, targets, sport, elapsed_ms):
    """Observe every successful query without changing its rows or booking outcome."""
    try:
        evidence['queries'] += 1
        logger.info('预约阶段耗时 phase=query outcome=success sport=%s elapsed_ms=%.1f', sport, elapsed_ms)
        rows = (getattr(client, '_candidate_slots', ()) or slots) if mode == 'time' else slots
        details = query_details(rows, day)
        for tm in sorted(evidence['details'].keys() | details.keys()):
            value = details.get(tm, ())
            if evidence['details'].get(tm) != value:
                kind = 'first' if not evidence['details'] else 'changed'
                logger.info('队列场次详情 kind=%s sport=%s date=%s time=%s courts=%s',
                            kind, sport, day, tm,
                            ','.join(f'{court}:{remaining}:{reason}' for court, remaining, reason in value) or '本轮未返回')
        evidence['details'] = details
        if mode != 'court':
            returned, missing, complete = timetable_check(client, slots, day, targets)
            validation = (tuple(sorted(returned)), tuple(sorted(missing)), complete)
            if validation != evidence['validation']:
                log = logger.warning if missing else logger.info
                log('队列时段校验 sport=%s date=%s targets=%s timetable=%s missing=%s complete=%s',
                    sport, day, ','.join(sorted(targets)), ','.join(sorted(returned)) or '未返回',
                    ','.join(sorted(missing)) or '无', complete)
                evidence['validation'] = validation
    except Exception:
        # Optional diagnostics must never interrupt a confirmed query or submission.
        pass


class QueueRunner:
    def __init__(self, app):
        self.app = app
        self._cancel = None
        self._rotations = {}
        self._first_queries = {}
        self._evidence = {}
        self.receipt = None
        self.fast_retry = False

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
        self.fast_retry = False
        app = self.app
        owner = app.client
        test_minutes = app.test_minutes if app.test_mode else None
        test_token = None
        validated = False
        renewed = False
        failure_stage = ''
        last_rejection = ''
        statistics_slot = None
        began = time.perf_counter()
        sport = {'2':'乒乓球','3':'羽毛球','8':'健身房','9':'网球'}.get(str(task.get('court', {}).get('category_id')), '其他')
        task = deepcopy(task)
        evidence_key = (owner.account, task['id'], task['date'], task.get('_planned_start', ''))
        self._evidence = {k: v for k, v in self._evidence.items() if k[2] >= now().date().isoformat()}
        evidence = self._evidence.setdefault(evidence_key, dict(details={}, validation=None, attempts=0, queries=0,
                                                                counts={}, last=''))
        evidence['attempts'] += 1
        deadline = (datetime.fromisoformat(task['deadline']).replace(tzinfo=BEIJING) if task.get('deadline') else None)
        deadline_monotonic = task.get('_deadline_monotonic', float('inf'))
        if deadline is not None:
            offset = owner.client.booking_offset() if type(owner) is Booking else 0
            remaining = (deadline - (now() + timedelta(seconds=offset))).total_seconds()
            deadline_monotonic = min(deadline_monotonic, time.monotonic() + max(0, remaining))
        event = Event()
        self._cancel = event
        logger.info('队列任务本轮开始 sport=%s date=%s targets=%s', sport, task['date'],
                    ','.join(task.get('times', ())) or '按场地筛选')

        def perform():
            nonlocal test_token, validated, renewed, failure_stage, last_rejection, statistics_slot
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
                if planned and type(owner) is Booking:
                    # Keep the local first send time in each retry, even when the log rolls over.
                    key = (owner.account, task['id'], day, planned)
                    first = self._first_queries.get(key)
                    if first is None:
                        sent = now()
                        target = datetime.fromisoformat(planned).replace(tzinfo=BEIJING)
                        delay = sent + timedelta(seconds=owner.client.booking_offset()) - target
                        # Overlapping windows can span midnight.
                        cutoff = sent - timedelta(days=1)
                        self._first_queries = {k: v for k, v in self._first_queries.items() if v >= cutoff}
                        self._first_queries[key] = sent
                        logger.info('预约阶段耗时 phase=query_first outcome=started sport=%s elapsed_ms=%.1f',
                                    sport, max(0, delay.total_seconds() * 1000))
                    else:
                        logger.info('预约阶段耗时 phase=query_retry outcome=started sport=%s first=%s elapsed_ms=%.1f',
                                    sport, first.strftime('%H:%M:%S.%f')[:-3], (time.perf_counter() - began) * 1000)
                failure_stage = 'query'
                slots = client.query()
            except PreSubmitAuthenticationExpired:
                recover_authentication()
                return perform()
            record_query(evidence, client, slots, day, mode, set(task['times']), sport, (time.perf_counter() - began) * 1000)
            check()
            times = {s.time for s in slots if s.date == day} if mode == "court" else set(task["times"])
            if times and times <= locked.keys():
                return "success", "所选时段已有官方预约，未重复提交"
            policy = app.features.policy
            use_adjacent = task.get('adjacent_times', False) and mode == 'time'
            all_rows = (getattr(client, '_candidate_slots', ()) or slots) if mode == 'time' else slots
            returned, missing, complete = timetable_check(client, slots, day, times)

            def choose(rows, excluded, locks):
                candidates = [s for s in rows if s.key not in excluded]
                allowed_targets = times - locks.keys()
                primary = policy.choose(candidates, day, allowed_targets, task['priority'], use_order=False)
                if mode == 'time' and primary is not None and len(allowed_targets) > 1:
                    pool = [s for s in (getattr(client, '_candidate_slots', ()) or rows) if s.key not in excluded]
                    better = prefer_roomier(policy, candidates, pool, day, allowed_targets, task['priority'], primary)
                    if better is not None and better.time != primary.time:
                        logger.info('队列时段余量择优 sport=%s preferred=%s selected=%s',
                                    sport, primary.time, better.time)
                        primary = better
                nearby = adjacent_times(rows, day, times) if use_adjacent else set()
                # An existing target booking must never trigger an extra nearby booking.
                fallback = (policy.choose(candidates, day, nearby - locks.keys(), task['priority'], use_order=False)
                            if use_adjacent and primary is None and not times.intersection(locks) else None)
                selected = primary if primary is not None else fallback
                if use_adjacent:
                    logger.info('队列附近时段筛选 sport=%s date=%s targets=%s nearby=%s selected=%s',
                                sport, day, ','.join(sorted(times)), ','.join(sorted(nearby)) or '无',
                                selected.time if selected is not None else '未选中符合条件的场次')
                return selected

            slot = choose(slots, set(), locked)
            available = sorted({s.time for s in slots if s.date == day and s.remaining > 0})
            logger.info('队列任务场次筛选 sport=%s date=%s targets=%s available_times=%s locked_times=%s selected=%s',
                        sport, day, ','.join(sorted(times)) or '无', ','.join(available) or '无',
                        ','.join(sorted(times & locked.keys())) or '无', slot.time if slot is not None else '未选中符合条件的场次')
            if slot is None:
                def unavailable(message):
                    if missing and mode != 'court':
                        label = '部分目标时段不存在' if complete else '部分目标时段未返回'
                        message += '，' + label + '（' + ','.join(sorted(missing)) + '）'
                    return 'retry', message

                if mode != 'court' and missing == times and times:
                    if complete and not times.intersection(locked):
                        return 'failed', '目标时段不存在于学校返回的完整场次表，请修改任务时段（' + ','.join(sorted(missing)) + '）'
                    return 'retry', '学校返回的场次表不完整或尚未开放，目标时段未返回，等待重试'
                target_rows = [r for r in all_rows if r.date == day and r.time in times]
                if target_rows and all(getattr(r, 'occupation', '') == 'closed' for r in target_rows):
                    return unavailable('目标时段尚未开放，等待重试')
                if any(r.remaining > 0 and r.time not in locked for r in target_rows):
                    return unavailable('目标时段被预约策略排除，等待重试')
                reasons = {getattr(r, 'unavailable_reason', '') for r in target_rows}
                if reasons and reasons <= {'教学占用', '学校锁定', '收费或价格未知', '状态未知', '未开放'}:
                    return unavailable('目标时段不可预约（' + '、'.join(sorted(reasons)) + '），等待重试')
                return unavailable('目标时段暂无可用名额，等待重试')
            logger.info('预约阶段耗时 phase=candidate outcome=success sport=%s elapsed_ms=%.1f', sport, (time.perf_counter() - began) * 1000)

            solver = app.prepare_solver()
            check()
            attempted = set()
            while slot is not None:
                statistics_slot = slot
                attempted.add(slot.key)
                guard = SubmissionGuard(event, slot, (), policy)
                if test_minutes is not None:
                    test_token = app.test_cancellations.prepare(client, slot, test_minutes, cancel_event=guard)
                    check()
                try:
                    failure_stage = 'prepare'
                    client._last_attempt_stage = ''
                    with (client.fast_path(prepare_check=check) if type(client) is Booking else nullcontext()):
                        client.auto_book(slot, solver, guard, submit_gate=allowed)
                    return slot
                except PreSubmitAuthenticationExpired:
                    if client.slot_state(slot) == 'unknown':
                        return UNKNOWN
                    recover_authentication()
                    return perform()
                except CapacityFull as rejection:
                    failure_stage = getattr(client, '_last_attempt_stage', '')
                    rejected_stage = failure_stage
                    if rejected_stage == 'submit':
                        last_rejection = '提交预约失败，' + str(rejection)
                    # Only an explicit rejection allows another already-authorized candidate.
                    check()
                    if len(attempted) >= 3:
                        raise
                    candidates = getattr(client, '_candidate_slots', ()) if mode == 'time' else slots
                    has_candidate = (choose(candidates, attempted, client.locked_times(day)) is not None if use_adjacent
                                     else any(s.key not in attempted and s.remaining > 0 and s.date == day and s.time in times
                                              for s in candidates))
                    if not has_candidate:
                        raise
                    # Bound same-response fallback and refresh after any rejected attempt.
                    try:
                        failure_stage = 'query'
                        slots = client.query()
                    except PreSubmitAuthenticationExpired:
                        recover_authentication()
                        return perform()
                    record_query(evidence, client, slots, day, mode, times, sport, (time.perf_counter() - began) * 1000)
                    candidates = getattr(client, '_candidate_slots', slots) if mode == 'time' else slots
                    slot = choose(candidates, attempted, client.locked_times(day))
                    if slot is None:
                        failure_stage = rejected_stage
                        raise
                except Exception as error:
                    failure_stage = getattr(client, '_last_attempt_stage', '')
                    # A pending journal entry outranks even a cancellation or timeout.
                    try:
                        if client.slot_state(slot) == "unknown":
                            return UNKNOWN
                    except Exception:
                        return UNKNOWN
                    if not isinstance(error, SafeError):
                        return UNKNOWN
                    raise

        def report(status, message, *, keep_validation=False, confirmed=False):
            if status in ('retry', 'failed') and failure_stage == 'submit' and message != '本次任务已停止或到期':
                message = '提交预约失败，' + message
            elif status in ('retry', 'failed') and failure_stage == 'query' and last_rejection:
                message += '，此前' + last_rejection
            if status in ('retry', 'failed') and message != '本次任务已停止或到期':
                kind = failure_kind(message)
                evidence['counts'][kind] = evidence['counts'].get(kind, 0) + 1
                evidence['last'] = message
            if message == '本次任务已停止或到期' and evidence['last']:
                message += '，最近原因为' + evidence['last']
            if status in ('retry', 'failed'):
                logger.info('队列失败汇总 sport=%s date=%s attempts=%s queries=%s outcomes=%s last=%s',
                            sport, task['date'], evidence['attempts'], evidence['queries'],
                            ','.join(f'{key}:{value}' for key, value in sorted(evidence['counts'].items())) or '无',
                            redact(evidence['last']) or '无')
            self.fast_retry = (status == 'retry' and failure_stage in ('prepare', 'submit')
                               and message != '本次任务已停止或到期' and '繁忙' not in message)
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
            if status in ("unknown", "success"):
                # The booking and any test cancellation are already journalled.
                # A statistics failure must never interrupt queue completion.
                try:
                    if status == "unknown" and not confirmed and statistics_slot is None:
                        app.features.record_pending_submissions(owner, task["date"], mode="queue")
                    else:
                        app.features.record_task(task["date"], "success" if confirmed else status,
                                                 owner=owner, mode="queue", slot=statistics_slot)
                except Exception:
                    logger.debug("未能记录队列任务统计")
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
                        report("unknown", "预约已成功，自动取消登记失败，请立即核对并手动取消", confirmed=True)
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
