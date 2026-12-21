"""只读官方预约适配。状态映射来自 2026-12-17 只读官方响应schema，未知状态保守处理。"""
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
import re
import hashlib
import json
import threading
import time
from collections import OrderedDict
from diagnostics import logger, order_query_batch

# Only display reads may opt in. Reconciliation and reminders always read live.
_history_cache = OrderedDict()
_history_cache_lock = threading.Lock()
_HISTORY_CACHE_LIMIT = 512
_HISTORY_CACHE_TTL = 300

class ValidatedFirstPage:
    """One-use response retained by the same authentication check and HTTP session."""
    def __init__(self, api, response, uid):
        from copy import deepcopy
        self.api, self.client = api, api.client
        self.generation = getattr(self.client, 'session_generation', None)
        self.uid, self.created = str(uid), time.monotonic()
        self.response = deepcopy(response)

    def take(self, api):
        response, self.response = self.response, None
        if (api is not self.api or api.client is not self.client
                or getattr(api.client, 'session_generation', None) != self.generation
                or str(getattr(api, '_uid', '')) != self.uid
                or not 0 <= time.monotonic() - self.created <= 10):
            return None
        return response

def _history_key(api, raw):
    uid = getattr(api, "_uid", None)
    if not isinstance(uid, (str, int)) or not uid:
        return None
    base = getattr(getattr(api, "client", None), "base_url", "")
    if not isinstance(base, str):
        return None
    encoded = json.dumps([base, str(uid), raw], sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(encoded.encode()).digest()

def _cached_history(key):
    with _history_cache_lock:
        value = _history_cache.get(key)
        if value and time.monotonic() - value[0] < _HISTORY_CACHE_TTL:
            _history_cache.move_to_end(key)
            return value[1]
        _history_cache.pop(key, None)
    return None

def _store_history(key, records):
    if not key or not records or any(r.state not in ("ended", "cancelled") for r in records):
        return
    with _history_cache_lock:
        _history_cache[key] = (time.monotonic(), tuple(records))
        _history_cache.move_to_end(key)
        while len(_history_cache) > _HISTORY_CACHE_LIMIT:
            _history_cache.popitem(last=False)

class OrdersError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind

@dataclass(frozen=True)
class OfficialOrder:
    order_id: str
    order_num: str
    date: str
    time: str
    week: str
    campus: str
    venue: str
    stadium_id: str
    venue_id: str
    area_id: str
    state: str
    status_text: str
    whole_cancelled: bool = False
    qr_payload: str = field(default='', repr=False, compare=False)

    @property
    def is_gym(self):
        if self.stadium_id and self.stadium_id != '16':return False
        if self.venue_id and self.venue_id != '14':return False
        if '思明' in self.venue:return False
        return (self.stadium_id == '16' and self.venue_id in ('', '14')) or ('翔安' in self.venue and '健身' in self.venue)

    @property
    def public_details(self):
        return '\n'.join((f'日期：{self.date} {self.week}', f'时段：{self.time}', f'校区：{self.campus}', f'场馆：{self.venue}', f'状态：{self.status_text}'))

@dataclass(frozen=True)
class OrderSnapshot:
    records: tuple
    complete: bool
    pages: int
    warning: str = ''
    # A monitoring projection may establish a lock, never clear one.
    history_omitted: bool = False

    @property
    def active_count(self):
        return sum(r.state == 'active' for r in self.records)

@dataclass(frozen=True)
class ReconcileResult:
    snapshot: OrderSnapshot
    confirmed: tuple = ()
    unlocked: tuple = ()


def _text(value):
    # UI accepts only bounded scalar business fields, never a raw response.
    return str(value)[:160] if isinstance(value, (str, int, float)) else ''


def _saved_order(row):
    data = asdict(row)
    data.pop('qr_payload', None)
    return data


def _qr_payload(record, detail, payload):
    # Match the official page's per-session QR content. Never truncate a code.
    if record.state != 'active' or detail.get('status') not in (1, '1'):
        return ''
    token, detail_id = payload.get('qrcode'), detail.get('details_id')
    if not isinstance(token, (str, int)) or isinstance(token, bool):
        return ''
    if not isinstance(detail_id, (str, int)) or isinstance(detail_id, bool):
        return ''
    token, detail_id = str(token), str(detail_id)
    if not token.strip() or not detail_id.strip():
        return ''
    content = detail_id + '|' + token
    try:
        return content if len(content.encode('utf-8')) <= 1024 else ''
    except UnicodeEncodeError:
        return ''


def _state(raw):
    label = _text(raw.get('audit_status_text') or raw.get('status_name') or raw.get('audit_status_name') or raw.get('status_text'))
    code = raw.get('audit_status')
    # Read-only school schema verified 2026-12-17: 1=已预约, 2=已核销, 3=已取消, 4=未核销.
    if label in ('已取消', '已撤销', '预约已取消') or code in (3, '3'):
        return 'cancelled', label or '已取消'
    if label in ('已结束', '已完成', '已过期', '已核销') or code in (2, '2'):
        return 'ended', label or '已核销'
    if code == 1 or code == '1':
        return 'active', '有效预约'
    return 'unknown', '待核对（' + (label or _text(code) or '未知状态') + '）'


def _record(raw, detail):
    state, label = _state(raw)
    # audit_status describes the order header. A single cancelled court can
    # coexist with active siblings under the same header.
    if 'status' in detail:
        code = detail['status']
        if code in (3, '3'):
            state, label = 'cancelled', '已取消'
        elif code in (2, '2'):
            state, label = 'ended', '已核销'
        elif code not in (1, '1'):
            # Per-detail 1/2/3 are verified; 4 remains unverified no-show. Preserve the lock for
            # unfamiliar detail states even when the header looks active.
            state, label = 'unknown', '待核对（场次状态无法确认）'
    merged = {**raw, **detail}
    day = _text(merged.get('date'))
    if day and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        raise OrdersError('data', '官方预约日期格式异常')
    return OfficialOrder(_text(raw.get('order_id')), _text(raw.get('order_num')), day,
        _text(merged.get('interval_time')), _text(merged.get('week_msg') or merged.get('week')),
        _text(merged.get('campus_name')) or ('翔安' if '翔安' in _text(merged.get('stadium_name')) else ('思明' if '思明' in _text(merged.get('stadium_name')) else '待核对')),
        ' / '.join(dict.fromkeys(_text(merged.get(k)) for k in ('stadium_name','venue_name','project_name','area_name') if _text(merged.get(k)))),
        _text(merged.get('stadium_id')), _text(merged.get('venue_id')), _text(merged.get('area_id')), state, label)


def _whole_cancelled(raw, payload):
    # The school removes all detail rows after cancelling an entire order.
    # Both headers must explicitly confirm cancellation and the same identity.
    return (raw.get('audit_status') in (3,'3') and
            raw.get('audit_status_text') == '已取消' and
            payload.get('audit_status') in (3,'3') and
            payload.get('audit_status_text') in (None,'','已取消') and
            all(_text(raw.get(key)) and _text(raw.get(key)) == _text(payload.get(key))
                for key in ('order_id','order_num')))


def fetch_orders(api, *, max_pages=100, monitor_ids=None, progress=None, on_records=None, active_only=False, use_history_cache=False, saved_history=None, reuse_saved=False, unlock_ids=(), target_order_id=None, recent_order_limit=None, target_date=None, target_days=None, first_page=None, include_qr=False):
    if recent_order_limit is not None and (type(recent_order_limit) is not int or recent_order_limit < 1):
        raise ValueError('最近预约检查条数须为正整数')
    metrics = dict(list_requests=0, cache_hits=0, detail_requests=0, count=0)
    token = order_query_batch.set(metrics)
    started = time.perf_counter()
    snapshot = None
    try:
        snapshot = _fetch_orders(api, max_pages=max_pages, monitor_ids=monitor_ids, progress=progress,
                                 on_records=on_records, active_only=active_only, use_history_cache=use_history_cache,
                                 saved_history=saved_history, reuse_saved=reuse_saved, unlock_ids=unlock_ids,
                                 metrics=metrics, target_order_id=target_order_id, recent_order_limit=recent_order_limit, target_date=target_date, target_days=target_days, first_page=first_page, include_qr=include_qr)
        if (snapshot.complete and snapshot.history_omitted and reuse_saved and unlock_ids
                and any(row.state == 'cancelled' and row.order_id in unlock_ids for row in snapshot.records)):
            # Some servers report a partly cancelled order as active in the list.
            # Its detail can reveal a cancellation only after other history was reused.
            snapshot = None
            snapshot = _fetch_orders(api, max_pages=max_pages, monitor_ids=monitor_ids, progress=progress,
                                     on_records=on_records, active_only=active_only, use_history_cache=False,
                                     saved_history=saved_history, reuse_saved=False, unlock_ids=(), metrics=metrics, target_order_id=target_order_id, recent_order_limit=recent_order_limit, target_date=target_date, target_days=target_days, include_qr=include_qr)
        return snapshot
    finally:
        order_query_batch.reset(token)
        complete = snapshot is not None and snapshot.complete
        log = logger.info if complete else logger.warning
        log('订单同步%s count=%s list_requests=%s cache_hits=%s detail_requests=%s elapsed_ms=%.1f',
            '完成' if complete else '未完成', metrics['count'],
            metrics['list_requests'], metrics['cache_hits'], metrics['detail_requests'],
            (time.perf_counter() - started) * 1000)


def _fetch_orders(api, *, max_pages, monitor_ids, progress, on_records, active_only, use_history_cache,
                  saved_history, reuse_saved, unlock_ids, metrics, target_order_id=None, recent_order_limit=None, target_date=None, target_days=None, first_page=None, include_qr=False):
    """Exhaust pagination. Live projections omit history, display may cache terminal rows.

    use_history_cache is for views that already prohibit unlocks. A cached
    result always sets history_omitted, so reconciliation cannot clear a lock.
    """
    pending, seen, fingerprints = [], set(), set()
    complete = True
    warning = ''
    full = monitor_ids is None and not active_only
    targeted_unlock = False
    focus_days = {str(day) for day in (target_days or ()) if day}
    used_cache = False
    saved_updates = {}
    first_response = first_page.take(api) if isinstance(first_page, ValidatedFirstPage) else None
    for page in range(1, max_pages + 1):
        if progress:
            progress(f"正在核对官方预约 · 第 {page} 页")
        try:
            if page == 1 and first_response is not None:
                response = first_response
            else:
                metrics['list_requests'] += 1
                response = api.my_subscribe(page=page)
        except Exception:
            raise OrdersError('offline', '官方预约查询网络异常；未解除任何防重') from None
        if not isinstance(response, dict) or response.get('status') != 1:
            logger.warning('订单列表业务请求失败 page=%s', page)
            info = str(response.get('info', '')) if isinstance(response, dict) else ''
            if any(s in info for s in ('登录', '认证', '会话')):
                raise OrdersError('expired', '登录已过期，请重新认证')
            raise OrdersError('data', '官方预约接口返回异常；未解除任何防重')
        rows = response.get('data')
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            logger.warning('订单列表响应格式异常 page=%s', page)
            raise OrdersError('data', '官方预约列表格式异常')
        expected_uid = getattr(api, '_uid', None)
        if isinstance(expected_uid, (str, int)) and expected_uid:
            if any(str(row['uid']) != str(expected_uid) for row in rows if row.get('uid')):
                raise OrdersError('expired', '预约列表账号变化，请重新认证')
        if not rows:
            break
        fingerprint = repr(rows)
        if fingerprint in fingerprints:
            complete, warning = False, '服务器重复返回分页；保留防重，请人工核对'
            break
        fingerprints.add(fingerprint)
        new_ids = 0
        for raw in rows:
            order_id = _text(raw.get('order_id'))
            if not order_id:
                complete = False
                continue
            identity = (order_id, _text(raw.get('order_num')))
            if identity in seen:
                continue
            new_ids += 1
            seen.add(identity)
            state = _state(raw)[0]
            if not full and monitor_ids is not None and order_id in monitor_ids:
                # The list header can remain active or become 未核销 after a
                # detail was cancelled. Persisted locks always need live details.
                if recent_order_limit is not None:
                    targeted_unlock = True
                elif state in ('cancelled', 'ended', 'unknown'):
                    full = True
            # 未核销 remains unknown for cancellation conflict checks. It is
            # never converted into an ended/cancelled order.
            historical = state in ('ended', 'cancelled') or (
                state == 'unknown' and raw.get('audit_status') in (4, '4')
                and raw.get('audit_status_text') == '未核销')
            pending.append((raw, historical))
        if not new_ids:
            complete, warning = False, '分页未增加记录；保留防重'
            break
    else:
        complete, warning, page = False, '分页达到安全上限；保留防重', max_pages
    if target_order_id is not None:
        full = False
        targeted_unlock = False
    recent_ids = {_text(raw.get('order_id')) for raw,_ in pending[:recent_order_limit]} if recent_order_limit is not None else None
    def select_detail(raw, historical):
        oid = _text(raw.get('order_id'))
        if target_order_id is not None:
            if oid == target_order_id or not historical:
                return True
            return (recent_ids is not None and oid in recent_ids
                    and (not target_date or not raw.get('date') or raw.get('date') == target_date))
        if active_only:
            return _state(raw)[0] not in ('ended','cancelled')
        if targeted_unlock:
            if not historical or (monitor_ids is not None and oid in monitor_ids):
                return True
            if _state(raw)[0] == 'unknown':
                day = _text(raw.get('date'))
                return (recent_ids is not None and oid in recent_ids) or (bool(focus_days) and day in focus_days)
            return False
        return full or not historical
    selected = [raw for raw,historical in pending if select_detail(raw,historical)]
    # A manual read that could release a persisted lock must use the original
    # full live evidence path. Other display reads can reuse unchanged history.
    if reuse_saved and (unlock_ids is None or any(
            _state(raw)[0] == 'cancelled' and _text(raw.get('order_id')) in unlock_ids for raw in selected)):
        reuse_saved = use_history_cache = False
    metrics['count'] = len(selected)
    if reuse_saved or on_records:
        selected.sort(key=lambda raw: _state(raw)[0] != 'active')
    if on_records:
        # List status is official, while this projection never permits unlocks.
        on_records(tuple(_record(raw, {}) for raw in selected))
    records = []
    fail_fast = monitor_ids is not None and not on_records
    for index, raw in enumerate(selected, 1):
        if fail_fast and not complete:
            break
        if progress:
            progress(f"正在核对订单详情 · {index}/{len(selected)}")
        key = (_history_key(api, raw) if use_history_cache and monitor_ids is None
               and not active_only and _state(raw)[0] in ('ended', 'cancelled') else None)
        persistent_key = _history_key(api, raw)
        persistent_key = persistent_key.hex() if persistent_key and saved_history is not None else None
        historical = (_state(raw)[0] in ('ended', 'cancelled') or
                      raw.get('audit_status') in (4, '4') and raw.get('audit_status_text') == '未核销')
        cached = None
        if reuse_saved and historical and persistent_key:
            try:
                cached = tuple(OfficialOrder(**row) for row in saved_history.get(persistent_key, ())) or None
                if cached and any(row.state == 'active' for row in cached):
                    cached = None
            except (TypeError, ValueError):
                cached = None
        if cached is None:
            cached = _cached_history(key) if key else None
        if cached is not None:
            metrics['cache_hits'] += 1
            records.extend(cached)
            used_cache = True
            if persistent_key: saved_updates[persistent_key] = [_saved_order(row) for row in cached]
            if on_records:
                on_records(tuple(records) + tuple(_record(raw, {}) for raw in selected[index:]))
            continue
        if (reuse_saved and historical and recent_ids is not None
                and _text(raw.get('order_id')) not in recent_ids):
            # Keep bounded list metadata visible without querying older details.
            records.append(_record(raw, {}))
            used_cache = True
            if on_records:
                on_records(tuple(records) + tuple(_record(raw, {}) for raw in selected[index:]))
            continue
        first_record = len(records)
        try:
            metrics['detail_requests'] += 1
            res = api.order_details(_text(raw.get('order_id')), _text(raw.get('order_num')))
            if not isinstance(res, dict) or res.get('status') != 1 or not isinstance(res.get('data'), dict):
                raise ValueError()
            payload = res['data']
            details = payload.get('details', [])
            if not isinstance(details, list) or any(not isinstance(d, dict) for d in details):
                raise ValueError()
            if not details:
                if not _whole_cancelled(raw,payload):
                    raise ValueError()
                context = {key:value for key,value in payload.items() if key not in ('status','details')}
                record = _record(raw,context)
                records.append(replace(record,date='',time='',area_id='',whole_cancelled=True))
            for d in details:
                # payload.status belongs to the header, never to a court.
                context = {key:value for key,value in payload.items() if key not in ('status','details')}
                record = _record(raw, {**context, **d})
                if include_qr:
                    record = replace(record, qr_payload=_qr_payload(record, d, payload))
                if (monitor_ids is not None or active_only) and record.state == 'active' and not record.date:
                    complete = False
                records.append(record)
            if key:
                _store_history(key, records[first_record:])
            if historical and persistent_key and records[first_record:] and not any(row.state == 'active' for row in records[first_record:]):
                saved_updates[persistent_key] = [_saved_order(row) for row in records[first_record:]]
        except OrdersError:
            raise
        except Exception:
            logger.warning('订单详情查询失败或响应不完整 index=%s', index)
            complete = False
            records.append(_record(raw, {}))
        if on_records:
            on_records(tuple(records) + tuple(_record(raw, {}) for raw in selected[index:]))
    if not complete and not warning:
        warning = '官方订单详情不全；保留防重，请人工核对'
    if complete and saved_history is not None:
        saved_history.clear()
        saved_history.update(saved_updates)
    if used_cache and not warning:
        warning = "已复用状态未变化的历史详情，当前预约已实时查询"
    return OrderSnapshot(
        tuple(records), complete, page, warning,
        target_order_id is not None or used_cache or (not targeted_unlock and len(selected) != len(pending))
    )
