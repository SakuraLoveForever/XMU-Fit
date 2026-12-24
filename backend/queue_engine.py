"""Account-scoped serial scheduler. Only the bridge performs booking I/O."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from secrets import token_hex
import time
import hashlib
from diagnostics import logger


def _date(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value:
            return day
    except (ValueError, TypeError):
        pass
    raise ValueError("入场日期应为 YYYY-MM-DD")


def _clock(value):
    try:
        parsed = datetime.strptime(value, "%H:%M").time()
        if parsed.strftime("%H:%M") == value:
            return parsed
    except (ValueError, TypeError):
        pass
    raise ValueError("时间应为 HH:MM")


def _schedule(row, defaults):
    mode = row.get("mode", "once")
    days = row.get("weekdays", [])
    skip = row.get("skip", [])
    day = row.get("date", "")
    if mode not in ("once", "weekly"):
        raise ValueError("请选择单次或每周任务")
    if mode == "once" or day != "":
        _date(day)
    if (not isinstance(days, list) or any(type(d) is not int or not 0 <= d <= 6 for d in days)
            or (mode == "weekly" and not days)):
        raise ValueError("请检查入场星期")
    if not isinstance(skip, list):
        raise ValueError("请检查跳过日期")
    for exception in skip:
        _date(exception)
    clock = row.get("time", "07:00")
    _clock(clock)
    advance = row.get("advance", 1)
    if type(advance) is not int or advance not in (0, 1):
        raise ValueError("仅支持当天或提前一天开始")
    enabled = row.get("enabled", True)
    fallback = row.get("fallback", False)
    if type(enabled) is not bool or type(fallback) is not bool:
        raise ValueError("请检查任务启用和备用设置")
    priority = row.get("priority", defaults.get("priority", "latest"))
    if priority not in ("latest", "earliest"):
        raise ValueError("请检查时段优先级")
    adjacent = row.get('adjacent_times', defaults.get('adjacent_times', False))
    if type(adjacent) is not bool:
        raise ValueError('请检查附近时段设置')
    court = defaults.get('court', {})
    if adjacent and (str(court.get('category_id')) != '3' or court.get('badminton_mode', 'time') != 'time'):
        raise ValueError('附近时段仅支持羽毛球按时段预约')
    times = [] if defaults["any_time"] else row.get("times", defaults.get("times", []))
    if not isinstance(times, list) or not (times or defaults["any_time"]):
        raise ValueError("请至少选择一个入场时段")
    for slot in times:
        if (not isinstance(slot, str) or len(slot) != 11 or slot[5] != "-"
                or _clock(slot[:5]) >= _clock(slot[6:])):
            raise ValueError("时段应为 HH:MM-HH:MM，且结束时间晚于开始时间")
    return dict(enabled=enabled, mode=mode, date=day, weekdays=sorted(set(days)),
                skip=sorted(set(skip)), time=clock, advance=advance,
                times=list(dict.fromkeys(times)), priority=priority, fallback=fallback, adjacent_times=adjacent)


def _matches(task, day):
    if day.isoformat() in task["skip"]:
        return False
    if task["mode"] == "weekly":
        return day.weekday() in task["weekdays"]
    return task["date"] == day.isoformat()


class QueueEngine:
    def __init__(self, app, sports):
        self.app = app
        self.sports = sports
        self.owner = None
        self.running = self.paused = False
        self.active = None
        self.message = ""
        self._next = {}
        self._active_owner = None
        self._window_deadlines = {}
        self._failure_clocks = {}

    def _sync(self):
        owner = getattr(self.app.client, "account", None)
        if owner != self.owner:
            self.running = self.paused = False
            self.message = ""
            self._next.clear()
            self.owner = owner
        return self.app.settings.get("booking_queues", {}).get(owner, {"tasks": [], "results": {}})

    def _store(self, data):
        old = self.app.settings.get("booking_queues", {})
        self.app.settings["booking_queues"] = {**old, self.owner: data}
        try:
            self.app.persist()
        except Exception:
            self.app.settings["booking_queues"] = old
            self.running = self.paused = False
            self.message = "队列保存失败，已停止，请核对订单"
            raise

    def _display_retry_window(self, task, day, results, moment):
        """Read the same window evidence as scheduling without changing queue state."""
        entry = _date(day)
        if entry < moment.date():
            return None
        records = results.get(day, {})
        start = datetime.combine(entry, _clock(task["time"]), tzinfo=moment.tzinfo)
        start -= timedelta(days=task["advance"])
        effective = moment
        mono = time.monotonic()
        if task["fallback"]:
            matching = [t for t in self._sync()["tasks"] if t["enabled"] and _matches(t, entry)]
            primary = [t for t in matching if not t["fallback"]]
            if (not primary or any(records.get(t["id"], {}).get("status") in ("success", "unknown") for t in matching)
                    or not all(records.get(t["id"], {}).get("status") == "failed" for t in primary)):
                return None
            failures = [datetime.fromisoformat(records[t["id"]]["failed_at"])
                        for t in primary if "failed_at" in records.get(t["id"], {})]
            if not failures:
                return None
            start = max(start, max(failures))
            for t in primary:
                clock = self._failure_clocks.get((self.owner, t["id"], day))
                if clock is not None:
                    stamp, sampled = clock
                    effective = max(effective, stamp + timedelta(seconds=max(0, mono - sampled)))
        midnight = datetime.combine(entry + timedelta(days=1), datetime.min.time(), tzinfo=moment.tzinfo)
        deadline = min(start + timedelta(minutes=min(5, task.get("minutes", 5))), midnight)
        bound = self._window_deadlines.get((self.owner, task["id"], day, start.isoformat()))
        if bound is not None:
            effective = max(effective, deadline - timedelta(seconds=bound - mono))
        return start if start <= effective < deadline else None

    def _display_day(self, task, results, moment):
        if task["mode"] == "once":
            return task["date"]
        # An unresolved submission remains visible across midnight.
        for day in sorted(results, reverse=True):
            if results[day].get(task["id"], {}).get("status") == "unknown":
                return day
        today = moment.date()
        yesterday_entry = today + timedelta(days=task["advance"] - 1)
        previous = yesterday_entry.isoformat()
        if (_matches(task, yesterday_entry)
                and results.get(previous, {}).get(task["id"], {}).get("status") == "retry"
                and self._display_retry_window(task, previous, results, moment) is not None):
            return previous
        for offset in range(15):
            operation = today + timedelta(days=offset)
            entry = operation + timedelta(days=task["advance"])
            if not _matches(task, entry):
                continue
            start = datetime.combine(operation, _clock(task["time"]), tzinfo=moment.tzinfo)
            if (offset or moment < start + timedelta(minutes=5)
                    or task["id"] in results.get(entry.isoformat(), {})):
                return entry.isoformat()
        return ""

    @staticmethod
    def receipt_key(order_id):
        return hashlib.sha256(str(order_id).encode()).hexdigest() if order_id else ""

    def cancel_receipt(self, account, row):
        data = self._sync()
        if account != self.owner or not getattr(row, "order_id", ""):
            return False
        matched = []
        order = self.receipt_key(row.order_id)
        for tid, result in data["results"].get(row.date, {}).items():
            receipt = result.get("receipt", {})
            if (result.get("status") == "success" and not result.get("cancelled")
                    and receipt.get("order") == order
                    and all(str(receipt.get(key, "")) == str(getattr(row, attr, ""))
                            for key, attr in (("time", "time"), ("stadium", "stadium_id"),
                                              ("venue", "venue_id"), ("area", "area_id")))):
                matched.append(tid)
        if not matched:
            return False
        results = deepcopy(data["results"])
        for tid in matched:
            results[row.date][tid]["cancelled"] = True
        self._store(dict(data, results=results))
        return True

    def snapshot(self, moment=None):
        data = self._sync()
        rows = []
        recent = sorted(data["results"], reverse=True)
        for task in data["tasks"]:
            row = {k: deepcopy(v) for k, v in task.items() if k != "court"}
            row["slot_scope"] = {key: task["court"].get(key, "") for key in
                                 ("category_id", "stadium_id", "venue_id", "area_id", "badminton_mode")}
            row['adjacent_times'] = task.get('adjacent_times', False)
            row['supports_adjacent_times'] = (str(task['court'].get('category_id')) == '3'
                                               and task['court'].get('badminton_mode', 'time') == 'time')
            row.update(status="waiting", message="")
            if task["mode"] == "once" and task["date"] in task["skip"]:
                row.update(status="skipped", message="已跳过该入场日")
            display_day = self._display_day(task, data["results"], moment) if moment is not None else None
            if display_day is not None:
                row["display_date"] = display_day
                operation = _date(display_day) - timedelta(days=task["advance"]) if display_day else None
                row["display_start"] = (datetime.combine(operation, _clock(task["time"])).isoformat()
                                        if operation else "")
                if (display_day and data["results"].get(display_day, {}).get(task["id"], {}).get("status") == "retry"):
                    actual = self._display_retry_window(task, display_day, data["results"], moment)
                    if actual is not None:
                        row["display_start"] = actual.isoformat()
            for day in recent:
                result = data["results"][day].get(task["id"])
                if result and _matches(task, date.fromisoformat(day)) and (display_day is None or day == display_day):
                    row.update(status=result["status"], message=f"{day} · {result['message']}")
                    if result["status"] == "success":
                        if result.get("cancelled"):
                            row.update(status="cancelled", message=f"{day} · 该次预约已确认取消")
                        elif moment is not None and not result.get("receipt"):
                            row.update(status="recorded", message=f"{day} · 曾执行成功，当前预约状态请查我的预约")
                    break
            if self.active and self.owner == self._active_owner and self.active["id"] == task["id"]:
                row.update(status="running", message=self.active["date"] + " · 执行中",
                           display_date=self.active["date"], display_start=self.active.get("_planned_start", ""))
            rows.append(row)
        message = self.message
        old_success = any(result.get("status") == "success" and result.get("message") == message
                          for records in data["results"].values() for result in records.values())
        if moment is not None and old_success and not any(row["status"] == "running" for row in rows):
            message = "队列运行中" if self.running else "队列已停止"
        return dict(tasks=rows, running=self.running, paused=self.paused, message=message)

    def _save(self, rows, data):
        if not isinstance(rows, list):
            raise ValueError("任务列表格式错误")
        self.sports.sync()
        old = {task["id"]: task for task in data["tasks"]}
        tasks = []
        results = deepcopy(data["results"])
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("任务格式错误")
            key = row.get("id", "")
            if not isinstance(key, str) or (key and key not in old):
                raise ValueError("任务已变更或重复，请刷新后重试")
            previous = old.pop(key, {})
            preset = row.get("preset", previous.get("preset"))
            source = previous
            if not previous or preset != previous["preset"]:
                template = next((t for t in self.sports.templates() if t["id"] == preset), None)
                if not template:
                    raise ValueError("请选择当前账号的有效模板")
                court = self.sports._saved()[preset]["court"]
                source = dict(template, court=deepcopy(court))
            task = {k: source[k] for k in ("title", "detail", "court", "any_time")}
            if "daily_limit" in source:
                task["daily_limit"] = source["daily_limit"]
            task.update(id=key or token_hex(12), preset=preset, **_schedule(row, source))
            if previous and {**{k:v for k,v in previous.items() if k != "minutes"},
                             'adjacent_times': previous.get('adjacent_times', False)} != task:
                # Editing an expired window must not invalidate an order or an uncertain attempt.
                for records in results.values():
                    if records.get(key, {}).get("status") in ("failed", "skipped"):
                        del records[key]
            tasks.append(task)
        self._store(dict(tasks=tasks, results=results))
        self.message = "任务已保存"

    def command(self, action, request):
        data = self._sync()
        if not self.owner:
            raise ValueError("请先登录")
        if action == "queue_stop":
            self.running = self.paused = False
            self.message = "正在收尾" if self.active else "队列已停止"
        elif action in ("queue_save", "queue_start"):
            if self.running or self.active:
                raise ValueError("请先停止队列并等待当前任务完成")
            if action == "queue_save":
                self._save(request.get("tasks"), data)
                return
            if not any(t["enabled"] and not t["fallback"] for t in data["tasks"]):
                raise ValueError("请至少启用一个普通任务")
            self.running = True
            self.message = "队列运行中"
        elif action in ("queue_pause", "queue_resume") and self.running:
            self.paused = action == "queue_pause"
            self.message = "队列已暂停" if self.paused else "队列运行中"
        else:
            raise ValueError("当前队列状态不支持该操作")

    def _choose(self, tasks, results, now):
        # Include the previous start day for advance windows spanning midnight.
        today = now.date()
        monotonic_now = time.monotonic()
        oldest = (today - timedelta(days=1)).isoformat()
        self._window_deadlines = {k: v for k, v in self._window_deadlines.items() if k[2] >= oldest}
        self._failure_clocks = {k: v for k, v in self._failure_clocks.items() if k[2] >= oldest}
        days = {}
        for index, task in enumerate(tasks):
            dates = ([today, today + timedelta(days=1)] if task["mode"] == "weekly"
                     else [_date(task["date"])])
            for day in dates:
                if _matches(task, day):
                    days.setdefault(day, []).append((index, task))
        candidates = []
        for day in sorted(days):
            if day > today + timedelta(days=1):
                continue
            key = day.isoformat()
            matching = [task for _, task in days[day]]
            records = results.setdefault(key, {})
            primary = [t for t in matching if not t["fallback"]]
            for index, task in sorted(days[day], key=lambda pair: pair[1]["fallback"]):
                tid = task["id"]
                if tid in records and records[tid]["status"] != "retry":
                    continue
                if day < today:
                    records[tid] = dict(status="failed", message="已过入场日")
                    continue
                start = datetime.combine(day, _clock(task["time"]), tzinfo=now.tzinfo)
                if task["advance"]:
                    start -= timedelta(days=1)
                effective_now = now
                if task["fallback"]:
                    outcomes = [records.get(t["id"], {}) for t in primary]
                    won = any(records.get(t["id"], {}).get("status") in ("success", "unknown")
                              for t in matching)
                    if not primary or won:
                        records[tid] = dict(status="skipped", message="无同日普通任务或已有成功、待核对结果")
                        continue
                    if not all(r.get("status") == "failed" for r in outcomes):
                        continue
                    # Only an actual attempt can open a second window, never a stale startup.
                    failures = [datetime.fromisoformat(r["failed_at"]) for r in outcomes if "failed_at" in r]
                    if not failures:
                        records[tid] = dict(status="skipped", message="同日普通任务均已错过")
                        continue
                    start = max(start, max(failures))
                    for primary_task in primary:
                        clock = self._failure_clocks.get((self.owner, primary_task['id'], key))
                        if clock is not None:
                            stamp, sampled = clock
                            effective_now = max(effective_now, stamp + timedelta(seconds=max(0, monotonic_now - sampled)))
                midnight = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=now.tzinfo)
                # Discard stale schedules; never use this deadline to repeat a failed booking.
                deadline = min(start + timedelta(minutes=min(5, task.get("minutes", 5))), midnight)
                window = (self.owner, tid, key, start.isoformat())
                bound = self._window_deadlines.get(window)
                if bound is not None:
                    effective_now = max(effective_now, deadline - timedelta(seconds=bound - monotonic_now))
                if effective_now >= start:
                    estimate = monotonic_now + (deadline - effective_now).total_seconds()
                    bound = estimate if bound is None else min(bound, estimate)
                    self._window_deadlines[window] = bound
                expired = bound is not None and monotonic_now >= bound
                if effective_now < start and not expired:
                    continue
                if effective_now >= deadline or expired:
                    attempted = tid in records
                    if task["mode"] == "weekly" and not attempted:
                        continue
                    last_message = records[tid].get("message", "") if attempted else ""
                    records[tid] = dict(status="failed",
                                        message=(f"执行窗口已结束（{last_message}）" if attempted and last_message else "已错过执行时间"))
                    if attempted:
                        records[tid]["failed_at"] = deadline.isoformat()
                        self._failure_clocks[self.owner, tid, key] = (deadline, bound if bound is not None else monotonic_now)
                        logger.warning('队列任务结束 status=failed title=%s date=%s reason=执行窗口已结束 detail=%s',
                                       task.get('title', ''), key, records[tid]['message'])
                elif (tid, key) not in self._next or effective_now >= self._next[tid, key]:
                    attempted = tid in records
                    due = self._next.get((tid, key), start) if attempted else now
                    candidates.append((task["fallback"], attempted, due, index, key, task, deadline, start, bound))
        if candidates:
            _, _, _, _, key, task, deadline, start, bound = min(candidates)
            return dict(task, date=key, deadline=deadline.isoformat(), _planned_start=start.isoformat(),
                        _deadline_monotonic=bound)

    def next_start(self, now):
        """Return (start_datetime, entry_date_str) for the earliest upcoming enabled primary task."""
        data = self._sync()
        if not self.running or self.paused or self.active:
            return None
        today = now.date()
        results = data["results"]
        upcoming = []
        for task in data["tasks"]:
            if not task["enabled"] or task["fallback"]:
                continue
            dates = ([today + timedelta(days=offset) for offset in range(8)] if task["mode"] == "weekly"
                     else [_date(task["date"])])
            for day in dates:
                if day < today or not _matches(task, day):
                    continue
                key = day.isoformat()
                if task["id"] in results.get(key, {}) and results[key][task["id"]].get("status") != "retry":
                    continue
                start = datetime.combine(day, _clock(task["time"]), tzinfo=now.tzinfo)
                if task["advance"]:
                    start -= timedelta(days=1)
                if start > now:
                    upcoming.append((start, key))
        return min(upcoming) if upcoming else None

    def next_wake(self, now):
        """Return earliest upcoming start or retry timestamp for sub-second wakeup."""
        data = self._sync()
        if not self.running or self.paused or self.active:
            return None
        candidates = []
        upcoming = self.next_start(now)
        if upcoming:
            candidates.append(upcoming[0])
        enabled = {t["id"] for t in data["tasks"] if t["enabled"]}
        results = data["results"]
        for (tid, key), due in self._next.items():
            if tid in enabled and results.get(key, {}).get(tid, {}).get("status") == "retry" and due > now:
                candidates.append(due)
        return min(candidates) if candidates else None

    def day_tasks(self, day):
        """Frozen account task scopes, including backups, for one entry date."""
        parsed = _date(day)
        return tuple(deepcopy(t) for t in self._sync()["tasks"]
                     if t["enabled"] and _matches(t, parsed))

    def first_court(self, start, day):
        """Prepare only the first primary due at this opening."""
        records = self._sync()['results'].get(day, {})
        for task in self.day_tasks(day):
            if task["fallback"] or records.get(task['id'], {}).get('status') not in (None, 'retry'):
                continue
            opening = datetime.combine(_date(day), _clock(task["time"]), tzinfo=start.tzinfo)
            if task["advance"]:
                opening -= timedelta(days=1)
            if opening == start:
                return deepcopy(task["court"])
        return None

    def tick(self, now):
        data = self._sync()
        if not self.running or self.paused or self.active:
            return None
        tasks = [t for t in data["tasks"] if t["enabled"]]
        results = deepcopy(data["results"])
        task = self._choose(tasks, results, now)
        if task:
            # Write ahead: a crash during submission must not repeat a possible order.
            results[task["date"]][task["id"]] = dict(status="unknown", message="执行中断，请核对订单")
        results = {day: rows for day, rows in results.items() if rows}
        if results != data["results"]:
            self._store(dict(data, results=results))
        if task:
            self.active = deepcopy(task)
            self._active_owner = self.owner
            self._started = now
            self.message = task["title"] + " · 执行中"
        elif all(t["mode"] == "once" and (t["date"] in t["skip"] or
                 results.get(t["date"], {}).get(t["id"], {}).get("status") not in (None, "retry"))
                 for t in tasks):
            self.running = False
            self.message = "队列已完成"
        return deepcopy(task)

    def finish(self, status, message, now=None, receipt=None, fast_retry=False):
        if status not in ("success", "retry", "failed", "unknown"):
            raise ValueError("任务结果格式错误")
        data = self._sync()
        task, self.active = self.active, None
        if not task or self._active_owner != self.owner:
            return
        if now is not None and task.get('_deadline_monotonic') is not None:
            end = datetime.fromisoformat(task['deadline'])
            now = max(now, end - timedelta(seconds=task['_deadline_monotonic'] - time.monotonic()))
        results = deepcopy(data["results"])
        results[task["date"]][task["id"]] = dict(status=status, message=message)
        if status == "success" and isinstance(receipt, dict) and receipt:
            results[task["date"]][task["id"]]["receipt"] = deepcopy(receipt)
        if status == "failed":
            results[task["date"]][task["id"]]["failed_at"] = (now or self._started).isoformat()
            self._failure_clocks[self.owner, task['id'], task['date']] = (now or self._started, time.monotonic())
        if status == "retry":
            delay = min(0.25, self.app.poll_seconds) if fast_retry else self.app.poll_seconds
            self._next[task["id"], task["date"]] = (now or self._started) + timedelta(seconds=delay)
        else:
            self._next.pop((task["id"], task["date"]), None)
        self._store(dict(data, results=results))
        if status == "unknown" and self.running:
            self.paused = True
            self.message = "结果待核对，队列已暂停，请检查官方订单"
        elif not self.running:
            self.message = "队列已停止"
        elif not self.paused:
            self.message = message
