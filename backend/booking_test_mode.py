"""Durable delayed cancellation of newly confirmed test reservations.

Call process_due on a worker. Capture and snapshot perform local storage only.
The durable submitted state is written before cancellation, so a lost response
or process restart can only verify the result and cannot repeat the write.
"""
from copy import deepcopy
from dataclasses import asdict
import math
import threading
import time
import uuid

from orders import _record
from sports_catalog import CancelTarget, read_cancel_target, cancel, verify_cancelled, _free
from booking import Cancelled
from diagnostics import logger


def parse_test_minutes(value):
    if isinstance(value, bool):
        raise ValueError('测试取消时间须为 1–1440 分钟的整数')
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = float('nan')
    if not math.isfinite(number) or not number.is_integer() or not 1 <= number <= 1440:
        raise ValueError('测试取消时间须为 1–1440 分钟的整数')
    return int(number)


class BookingTestMode:
    def __init__(self, load, save, clock=time.time):
        self.load, self.save, self.clock = load, save, clock
        self._lock = threading.RLock()
        self._working = threading.Lock()
        self._accounts = {}

    def _rows(self, account):
        if account not in self._accounts:
            value = self.load('booking-test-' + account) or {}
            rows = value.get('entries', [])
            self._accounts[account] = deepcopy(rows) if isinstance(rows, list) else []
        return self._accounts[account]

    def _persist(self, account):
        self.save('booking-test-' + account, {'entries': deepcopy(self._rows(account))})

    def register(self, client, slot, minutes=1, token=None):
        """Caller invokes only for successes of a run armed in test mode."""
        delay = parse_test_minutes(minutes)
        if not getattr(slot, '_confirmed', False):
            raise ValueError('仅能登记本轮官方确认成功的测试预约')
        account = client.account
        with self._lock:
            rows = self._rows(account)
            identity = str(getattr(slot, 'confirmed_id', '') or '')
            if identity and any(r.get('order_id') == identity for r in rows):
                return False
            if token and any(r.get('token_id') == token.get('token_id') for r in rows):
                return False
            entry = dict(order_id=identity, attempt_id=getattr(slot, '_attempt_id', None), account=account, due_at=self.clock()+delay*60,
                         identify_until=self.clock()+300,
                         minutes=delay, state='queued', next_check=0,
                         date=slot.date, time=slot.time, area_id=str(slot.column_id),
                         area_name=slot.area_name, stadium_id=str(slot.stadium_id),
                         venue_id=str(slot.venue_id), venue=slot.venue, target=None,
                         message='测试预约已成功，正在核对自动取消目标')
            valid_token = isinstance(token, dict) and token.get('account') == account and token.get('context') == self._context(slot) and token.get('minutes') == delay
            entry['old_ids'] = list(token['old_ids']) if valid_token else None
            entry['token_id'] = token.get('token_id') if valid_token else None
            if (not identity.isdigit() and not valid_token) or (valid_token and identity and identity in token['old_ids']) or not all(entry[k] for k in ('stadium_id','venue_id','area_id','area_name','date','time')) or not _free(slot.price):
                entry.update(state='attention', message='测试预约信息不完整，请在官方预约中人工核对取消')
            rows.append(entry)
            try:
                self._persist(account)
            except Exception:
                rows.remove(entry)
                raise
            logger.info("测试预约已登记 sport=%s date=%s time=%s delay_minutes=%s", slot.project, slot.date, slot.time, delay)
            return True

    def capture(self, client, slot, delay_minutes=1):
        return self.register(client, slot, delay_minutes)

    def snapshot(self, account):
        with self._lock:
            rows = self._rows(account) if account else []
            pending = [r for r in rows if r.get('state') != 'done']
            attention = any(r.get('state') in ('attention','submitted') for r in pending)
            pending.sort(key=lambda r: r["due_at"], reverse=True)
            status = pending[-1]['message'] if pending else ''
            if pending and pending[-1].get('state') == 'waiting':
                from datetime import datetime, timezone, timedelta
                at = datetime.fromtimestamp(pending[-1]['due_at'],timezone(timedelta(hours=8))).strftime('%H:%M:%S')
                seconds = max(0, math.ceil(pending[-1]['due_at']-self.clock()))
                if seconds:
                    status = f'测试预约已成功，预计北京时间 {at} 自动取消（剩余 {seconds} 秒）'
            status = getattr(self, '_phases', {}).get(account, status)
            return dict(pending=len(pending), needs_attention=attention,
                        blocking=sum(r.get('state') in ('queued','waiting') for r in pending),
                        due_at=min((r['due_at'] for r in pending), default=None),
                        status=status,
                        completed=sum(r.get('state') == 'done' for r in rows))

    def has_pending(self, account):
        return bool(self.snapshot(account)['blocking'])

    def next_action(self, account):
        with self._lock:
            moment = self.clock()
            return any(r.get('state') in ('queued','submitted') and r.get('next_check',0)<=moment
                       or r.get('state') == 'waiting' and r['due_at']<=moment and r.get('next_check',0)<=moment
                       for r in self._rows(account)) if account else False

    @staticmethod
    def _context(slot):
        return [slot.date, slot.time, str(slot.stadium_id), str(slot.venue_id), str(slot.column_id), slot.area_name]

    def _list(self, client, cancel_event=None):
        collected, seen = [], set()
        for page in range(1, 101):
            if cancel_event is not None and cancel_event.is_set():
                raise Cancelled('测试预约已停止')
            response = client.api.my_subscribe(page=page)
            if cancel_event is not None and cancel_event.is_set():
                raise Cancelled('测试预约已停止')
            if not isinstance(response, dict) or response.get('status') != 1 or not isinstance(response.get('data'), list):
                raise ValueError('官方列表暂不可核对，测试预约未提交')
            rows = response['data']
            if not rows:
                return collected
            if any(not isinstance(r,dict) or not str(r.get('order_id','')).isdigit() for r in rows):
                raise ValueError('官方订单标识不完整，测试预约未提交')
            fingerprint = repr(rows)
            if fingerprint in seen:
                raise ValueError('官方分页重复，测试预约未提交')
            seen.add(fingerprint)
            collected.extend(rows)
        raise ValueError('官方分页不全，测试预约未提交')

    def prepare(self, client, slot, minutes=1, cancel_event=None):
        delay = parse_test_minutes(minutes)
        if not _free(slot.price):
            raise ValueError('测试模式仅支持免费预约')
        with client._lock:
            rows = self._list(client, cancel_event)
        return dict(account=client.account, context=self._context(slot), minutes=delay,
                    old_ids=sorted({str(r['order_id']) for r in rows}), token_id=uuid.uuid4().hex)

    def _identify(self, client, entry):
        rows = self._list(client)
        expected = entry['order_id']
        candidates = [r for r in rows if (str(r['order_id']) == expected if expected else
                      entry['old_ids'] is not None and str(r['order_id']) not in entry['old_ids'])]
        targets = []
        for raw in candidates:
            if any(raw.get(k) is not None and str(raw[k]) != entry[k] for k in ('stadium_id','venue_id')):
                continue
            if str(raw.get('stadium_id','')) != entry['stadium_id'] and raw.get('stadium_name') != entry['venue']:
                continue
            oid, number = str(raw['order_id']), str(raw.get('order_num',''))
            payload = client.api.order_details(oid, number)
            if not isinstance(payload,dict) or payload.get('status') != 1 or not isinstance(payload.get('data'),dict):
                raise ValueError('详情不可读')
            data = payload['data']
            if any(data.get(k) is not None and str(data[k]) != entry[k] for k in ('stadium_id','venue_id')):
                raise ValueError('详情场馆发生变化')
            details = data.get('details')
            if not isinstance(details,list) or len(details)!=1:
                continue
            detail = details[0]
            if detail.get('area_id') is not None and str(detail['area_id']) != entry['area_id']:
                continue
            if (detail.get('date'),detail.get('interval_time'),detail.get('area_name')) != (entry['date'],entry['time'],entry['area_name']):
                continue
            row = _record(raw, {**detail, 'stadium_name':entry['venue']})
            targets.append(read_cancel_target(client.api, row))
        if len(targets)!=1:
            raise ValueError('新增预约无法唯一匹配')
        return targets[0]

    def restore_order_links(self, client):
        """Recover identified tasks before live reconciliation, including old done tasks."""
        from booking import Booking
        if not isinstance(client, Booking):
            return
        with client._lock:
            with self._lock:
                rows = self._rows(client.account)
                changed = False
                for row in rows:
                    target = row.get('target') or {}
                    oid = row.get('order_id')
                    if (row.get('state') in ('waiting','submitted','done') and oid
                            and str(target.get('order_id')) == str(oid)
                            and target.get('date') == row.get('date') and target.get('time') == row.get('time')
                            and target.get('area_name') == row.get('area_name')):
                        before = row.get('attempt_id')
                        client.bind_confirmed_order(row, oid)
                        changed |= before != row.get('attempt_id')
                if changed:
                    try:
                        self._persist(client.account)
                    except Exception:
                        logger.warning('已核对测试订单关联，任务记录保存失败')

    def confirmed_result(self, row):
        result = self.snapshot(row['account'])
        result['confirmed_cancellations'] = [deepcopy(row)]
        result['status'] = '学校已确认取消，正在核对本地防重'
        return result

    def phase(self, account, message):
        with self._lock:
            self._phases = getattr(self, '_phases', {})
            if message:
                self._phases[account] = message
            else:
                self._phases.pop(account,None)

    def process_due(self, client):
        """Do at most one network operation sequence. Never call on the UI thread."""
        if not self._working.acquire(False):
            return None
        try:
            account = client.account
            self.restore_order_links(client)
            with self._lock:
                moment = self.clock()
                row = next((r for r in self._rows(account) if
                    (r.get('state') in ('queued','submitted') and r.get('next_check',0)<=moment)
                    or (r.get('state')=='waiting' and r['due_at']<=moment and r.get('next_check',0)<=moment)), None)
                if row is None or row.get('account') != account:
                    return None
            with client._lock:
                if row['state'] == 'queued':
                    if self.clock() > row.get('identify_until', row['due_at']+300):
                        row.update(state='attention',message='测试预约超过目标核对时间，请在官方预约中人工取消')
                        with self._lock:self._persist(account)
                        return self.snapshot(account)
                    try:
                        target = self._identify(client, row)
                        row.update(order_id=target.order_id, target=asdict(target), state='waiting', message='测试预约已核对，等待到期自动取消')
                        from booking import Booking
                        if isinstance(client, Booking):
                            client.bind_confirmed_order(row, target.order_id)
                        with self._lock:self._persist(account)
                    except Exception:
                        row.update(next_check=self.clock()+30, message='测试预约目标暂未核对成功，将继续只读核对')
                        with self._lock:self._persist(account)
                        return self.snapshot(account)
                if row['state'] == 'waiting' and row['due_at'] <= self.clock():
                    target = CancelTarget(**row['target'])
                    # A person may have cancelled the order while the timer ran.
                    try:
                        response = client.api.order_details(target.order_id,target.order_num)
                    except Exception:
                        row.update(next_check=self.clock()+30, message='测试预约暂时无法读取，30 秒后重新核对')
                        with self._lock:self._persist(account)
                        return self.snapshot(account)
                    try:
                        if response.get('status') != 1:raise ValueError()
                        verify_cancelled(response['data'],target)
                    except Exception:
                        pass
                    else:
                        row.update(state='done',message='测试预约已由官方确认取消')
                        logger.info('测试订单已确认取消 date=%s time=%s', row['date'], row['time'])
                        with self._lock:self._persist(account)
                        return self.confirmed_result(row)
                    row.update(state='submitted', message='正在取消测试预约，结果未确认前不会重复发送', next_check=self.clock()+30)
                    # If this durable write fails, no cancellation is sent.
                    with self._lock:self._persist(account)
                    try:
                        cancel(client.api, CancelTarget(**row['target']))
                        row.update(state='done',message='测试预约已确认取消')
                        logger.info('测试订单已确认取消 date=%s time=%s', row['date'], row['time'])
                    except Exception:
                        row['message'] = '测试取消结果待核对，请查看官方订单；程序仅查询结果'
                        logger.warning('测试订单取消待核对 date=%s time=%s', row['date'], row['time'])
                    with self._lock:self._persist(account)
                elif row['state'] == 'submitted':
                    target = CancelTarget(**row['target'])
                    try:
                        response = client.api.order_details(target.order_id,target.order_num)
                        if response.get('status') != 1:raise ValueError()
                        verify_cancelled(response['data'],target)
                        row.update(state='done',message='测试预约已确认取消')
                        logger.info('测试订单已确认取消 date=%s time=%s', row['date'], row['time'])
                    except Exception:
                        row.update(next_check=self.clock()+30,message='测试取消结果待核对，请在官方预约中确认')
                    with self._lock:self._persist(account)
            return self.confirmed_result(row) if row.get('state') == 'done' else self.snapshot(account)
        finally:
            self._working.release()
