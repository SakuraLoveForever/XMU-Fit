"""厦大体育场馆的 HTTP 适配层。复用 MIT 上游 xdty_booking。"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid
from urllib.parse import urlsplit

import requests
from platform_support import data_root

from xdty_booking.api import ApiClient, XdtyApi
from diagnostics import logger, register_secrets, business_result, poll_interval_ms


class SafeError(Exception):
    """适合直接呈现的错误，不含请求凭据。"""


class RetryLater(SafeError):
    """明确未成功的暂时失败，可在正常轮询间隔后重试。"""


class AuthenticationExpired(SafeError):
    pass


class PreSubmitAuthenticationExpired(AuthenticationExpired):
    """The school rejected authentication before any order was sent."""


class CapacityFull(RetryLater):
    pass


class QualificationError(SafeError):
    kind = 'qualification'


def response_failure(info, fallback):
    text = str(info)
    if any(word in text for word in ('登录', '登陆', '认证', 'login', 'session', 'expired')):
        return PreSubmitAuthenticationExpired('学校登录已失效，需要重新验证')
    request_frequency = any(word in text for word in (
        '请求次数', '访问次数', '操作次数', '请求频率', '访问频率', '操作频率'))
    booking_quota = (any(word in text for word in (
        '预约次数', '可预约次数', '预约额度', '预约配额', '预约限额', '预约名额', '预约资格'))
        or re.search(r'(?:每天|每日|当日|今日|本日).*(?:最多|上限|只能预约|限约)', text))
    if request_frequency and not booking_quota:
        return RetryLater('学校请求频率暂时受限，请稍后重试')
    # Account entitlements can use the same "full" wording as court capacity.
    # They must take precedence over both fallback and a generic retry hint.
    quota_scope = (any(word in text for word in ('次数', '额度', '配额', '限额', '资格'))
                   or re.search(r'(?:账号|账户|个人|每人).*(?:名额|上限|限约)', text)
                   or re.search(r'(?:每天|每日|当日|今日|本日).*(?:最多|上限|只能预约|限约)', text))
    quota_refused = any(word in text for word in (
        '已满', '已约满', '不足', '用完', '已尽', '耗尽', '达到', '上限',
        '超过', '超出', '限制', '最多', '只能', '不允许', '不可', '无法'))
    if quota_scope and quota_refused:
        return QualificationError('学校预约额度或资格限制未通过，请在官方小程序核对')
    if any(word in text for word in ('频繁', '繁忙', '稍后', '维护', '未开放', '暂不开放')):
        return RetryLater('场馆尚未开放或暂时受限，请稍后重试')
    if any(word in text for word in ('已约满', '已满', '满员', '被预约', '被占用', '余量不足', '名额不足')):
        return CapacityFull('目标场次已满或已被占用')
    return SafeError(fallback)


class CaptchaError(RetryLater):
    pass


class CaptchaRejected(CaptchaError):
    pass


class Cancelled(SafeError):
    pass


DEFAULT_COURT = dict(stadium_id='16', venue_id='14', category_id='8',
    stadium_name="翔安校区健身房", project_name="健身房", campus="翔安",
    user_range="[67]", area_id="67", name="爱秋体育馆健身房")


def is_badminton(court):
    return str(court.get("category_id", "")) == "3"


def badminton_mode(court):
    return court.get("badminton_mode", "time") if is_badminton(court) else ""


@dataclass(frozen=True)
class Slot:
    date: str
    time: str
    remaining: int
    interval_id: str
    column_id: str
    area_name: str
    week: str
    week_name: str
    price: float
    _confirmed: bool = field(default=False, compare=False, repr=False)

    notice_owner: str = field(default="", compare=False, repr=False)
    selected: int | None = None
    max_count: int | None = None
    occupation: str = "unknown"
    stadium_id: str = ""
    venue_id: str = ""
    campus: str = "翔安"
    venue: str = "翔安校区健身房"
    project: str = "健身房"
    category_id: str = "8"
    confirmed_id: str = field(default="", compare=False, repr=False)
    unavailable_reason: str = field(default="", compare=False)

    @property
    def availability_label(self):
        if self.occupation == "course": return "教学占用"
        if self.occupation == "closed": return "未开放"
        if self.occupation == "unknown": return "未知"
        if self.remaining <= 0: return "已满"
        return "紧张" if self.remaining <= 2 else "可约"

    @property
    def key(self):
        return (self.date, self.time, self.interval_id, self.column_id)


class Booking:
    STADIUM = 16
    VENUE = 14

    def __init__(self, sid, uid, *, state_path=None, observer=None, multi=False):
        if not sid or not uid:
            raise SafeError("请先完成学校账号登录")
        register_secrets(str(sid), str(uid))
        self.client = ApiClient()
        self.client.set_session_token(str(sid))
        self.api = XdtyApi(self.client, str(uid))
        self.account = hashlib.sha256(str(uid).encode()).hexdigest()
        self._cache_account = str(uid)
        self.observer = observer
        self.multi = bool(multi)
        self.court = dict(DEFAULT_COURT)
        self._lock = threading.RLock()
        self._tls = threading.local()
        self._prepared = None
        self._prepared_at = 0
        self._prepared_behavior = False
        self._court_rotation = {}
        self.state_path = Path(state_path or data_root() / "orders.sqlite3")
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            with self._db() as db:
                db.execute("CREATE TABLE IF NOT EXISTS orders (account TEXT, day TEXT, state TEXT, PRIMARY KEY(account,day))")
                db.execute("CREATE TABLE IF NOT EXISTS order_meta (account TEXT, day TEXT, slot_time TEXT, area_id TEXT, order_id TEXT DEFAULT '', PRIMARY KEY(account,day))")
                db.execute("CREATE TABLE IF NOT EXISTS order_events (id INTEGER PRIMARY KEY, account TEXT, day TEXT, old_state TEXT, new_state TEXT, reason TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)")
                db.execute("CREATE TABLE IF NOT EXISTS order_slots (account TEXT, day TEXT, stadium TEXT, venue TEXT, slot_time TEXT, area_id TEXT, state TEXT, order_id TEXT DEFAULT '', PRIMARY KEY(account,day,stadium,venue,slot_time))")
                db.execute("CREATE TABLE IF NOT EXISTS sport_venues (stadium TEXT, venue TEXT, category TEXT, PRIMARY KEY(stadium,venue))")
                db.execute("CREATE TABLE IF NOT EXISTS sport_orders (account TEXT, order_id TEXT, category TEXT, PRIMARY KEY(account,order_id))")
                db.execute("CREATE TABLE IF NOT EXISTS order_legacy_resolved (account TEXT, day TEXT, slot_time TEXT, area_id TEXT, order_id TEXT, PRIMARY KEY(account,day))")
                columns={row[1] for row in db.execute("PRAGMA table_info(order_legacy_resolved)")}
                for column in ("slot_time", "area_id", "order_id"):
                    if column not in columns:db.execute("ALTER TABLE order_legacy_resolved ADD COLUMN " + column + " TEXT")
                db.execute("PRAGMA user_version=1")
        except (OSError, sqlite3.Error):
            raise SafeError("无法保存预约状态，请检查本地数据目录权限") from None

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.state_path, timeout=5)
        try:
            with db:
                yield db
        finally:
            db.close()

    def _observe(self, **event):
        """Only scalar timing/business outcomes; telemetry must never interrupt booking."""
        if self.observer is not None:
            try:self.observer(event)
            except Exception:pass

    def use_court(self, court):
        import json
        try:
            ids = ("stadium_id","venue_id","category_id","area_id")
            if court.get("paid") or not all(str(court[k]).isdigit() and int(court[k])>0 for k in ids):
                raise ValueError()
            area_ids = json.loads(court["user_range"])
            if (not isinstance(area_ids, list) or not area_ids or
                    any(type(value) is not int or value <= 0 for value in area_ids) or
                    len(set(area_ids)) != len(area_ids) or int(court["area_id"]) not in area_ids):
                raise ValueError()
            chosen = {k:str(court[k]) for k in DEFAULT_COURT}
            if is_badminton(chosen):
                mode = badminton_mode(court)
                if mode not in ("time", "court"):
                    raise ValueError()
                chosen["badminton_mode"] = mode
        except (KeyError, ValueError, TypeError):
            raise SafeError("保存的场馆信息无效，请重新选择") from None
        with self._lock:
            self._prepared = None
            self._court_rotation.clear()
            self.court = chosen
            self.STADIUM, self.VENUE = int(chosen["stadium_id"]), int(chosen["venue_id"])

    def query(self):
        return self._query()

    def _query(self, exact=False):
        started = time.perf_counter()
        try:
            with self._lock:
                court = self.court
                result = self.api.get_intervals(self.VENUE, self.STADIUM, int(court["category_id"]), court["user_range"])
            business_result("场次查询业务结果", result)
            if result.status == -1:
                raise PreSubmitAuthenticationExpired('学校登录已失效，需要重新验证')
            if result.status != 1:
                raise response_failure(result.info, '场次查询失败，请检查学校账号是否过期或系统是否开放')
            if result.is_can_choose is False:
                raise response_failure(result.choice_tip, '学校当前不允许选场，请在官方小程序核对预约资格')
            if result.minimum_people > 1:
                raise SafeError('该场馆要求添加同行人员，请在官方小程序预约')
            if str(result.venue_id) != court["venue_id"]:
                raise SafeError("返回场馆与当前选择不一致")
            slots = []
            keys = set()
            any_court = badminton_mode(court) == "time"
            allowed = {str(value) for value in json.loads(court["user_range"])} if any_court else {court["area_id"]}
            timetable = {}
            listed_days = set()
            for item in result.date_list:
                for value in (item.date, item.date_int):
                    value = str(value)
                    if re.fullmatch(r'\d{8}', value):
                        value = f'{value[:4]}-{value[4:6]}-{value[6:]}'
                    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                        listed_days.add(value)
            for group in result.time_slot_list:
                # A timetable is useful evidence only when every requested court
                # survived parsing. It never changes slot availability or rotation.
                info = timetable.setdefault(group.date, dict(complete=group.date in listed_days, opened=False))
                matching = [raw for raw in group.slots if raw.date == group.date and raw.interval_id
                            and str(raw.column_id) in allowed]
                info['complete'] &= ({str(raw.column_id) for raw in matching} == allowed)
                info['opened'] |= any(raw.status in ('available', 'full') for raw in matching)
                for raw in group.slots:
                    if raw.date != group.date or not raw.interval_id or str(raw.column_id) not in allowed:
                        continue
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", group.date):
                        raise SafeError("服务器返回的日期格式无法确认")
                    if not re.fullmatch(r"\d{2}:\d{2}-\d{2}:\d{2}", group.time_range):
                        raise SafeError("服务器返回的时段格式无法确认")
                    # is_lock 的服务端取值与名称不一致，按已核验的 status/select_type 解释。
                    # Official choose.html uses status and selected versus personal capacity.
                    # An empty single court returns select_type=0 even when bookable.
                    empty_court = (court["category_id"] in ("2","3","9") and raw.status=="available"
                                   and raw.max_count==1 and raw.selected==0 and raw.select_type==0
                                   and not raw.lock_reason)
                    available = (raw.is_available or empty_court) and raw.price == 0
                    if is_badminton(court) and raw.lock_reason:
                        available = False
                    slot = Slot(group.date, group.time_range,
                                (1 if empty_court else raw.remaining_capacity) if available else 0,
                                raw.interval_id, raw.column_id, raw.area_name,
                                group.week, group.week_name, raw.price,
                                selected=raw.selected, max_count=raw.max_count,
                                stadium_id=court["stadium_id"], venue_id=court["venue_id"],
                                campus=court["campus"], venue=court["stadium_name"],
                                project=court["project_name"], category_id=court["category_id"],
                                occupation="course" if raw.is_course_occupied and not empty_court else ("available" if raw.status == "available" else ("closed" if raw.status in ("closed", "unopened") else "unknown")),
                                unavailable_reason=('收费或价格未知' if raw.price != 0 else
                                    '教学占用' if raw.is_course_occupied and not empty_court else
                                    '学校锁定' if is_badminton(court) and raw.lock_reason else
                                    '未开放' if raw.status in ('closed', 'unopened') else
                                    '已满' if raw.selected >= raw.max_count or raw.status == 'full' else
                                    '状态未知' if not available else ''))
                    if slot.key in keys:
                        raise SafeError("服务器返回重复场次，无法确认对应关系")
                    keys.add(slot.key)
                    slots.append(slot)
            self._query_timetable = timetable
            if any_court and not exact:
                self._candidate_slots = tuple(slots)
                grouped = {}
                for slot in slots:
                    grouped.setdefault((slot.date, slot.time), []).append(slot)
                chosen = []
                with self._lock:
                    for key, rows in grouped.items():
                        free = sorted((row for row in rows if row.remaining > 0), key=lambda row: row.key)
                        options = free or sorted(rows, key=lambda row: (row.price != 0, row.key))
                        index = self._court_rotation.get(key, 0) % len(options)
                        chosen.append(options[index])
                        self._court_rotation[key] = index + 1
                slots = chosen
            logger.info("场次查询成功 count=%s available=%s elapsed_ms=%.1f sport=%s campus=%s%s", len(slots), sum(s.remaining > 0 for s in slots), (time.perf_counter()-started)*1000, self.court["project_name"], self.court["campus"], (" interval_ms=%.1f" % poll_interval_ms.get()) if poll_interval_ms.get() is not None else "")
            self._query_at = time.monotonic()
            self._query_generation = self.client.session_generation
            self._query_scope = (self.STADIUM, self.VENUE)
            return slots
        except SafeError:
            logger.warning("场次查询未成功 elapsed_ms=%.1f", (time.perf_counter()-started)*1000)
            raise
        except Exception:
            raise RetryLater("场次查询网络异常") from None
        finally:
            self._observe(event_id=uuid.uuid4().hex,kind='query',elapsed_ms=(time.perf_counter()-started)*1000,captcha_ok=None)

    @contextmanager
    def fast_path(self, *, prepare_check=None):
        """Skip redundant getInterval re-queries inside automated poll-to-submit flow."""
        previous = getattr(self._tls, "recheck", True)
        previous_check = getattr(self._tls, "prepare_check", None)
        self._tls.recheck = False
        self._tls.prepare_check = prepare_check
        try:
            yield
        finally:
            self._tls.recheck = previous
            self._tls.prepare_check = previous_check

    BEHAVIOR_CACHE_SECONDS = 180

    def _remember_behavior(self, info):
        enabled = isinstance(info, dict) and info.get('behavior_captcha') in (True, 1, '1', 'true')
        kind = ''
        if enabled:
            kind = 'clickWord' if str(info.get('behavior_captcha_type') or '').strip() == 'clickWord' else 'blockPuzzle'
        try:
            self.api._behavior_captcha = (
                self.STADIUM, self.VENUE, getattr(self.client, 'session_generation', 0),
                time.monotonic(), kind)
        except Exception:
            pass
        return kind

    def _cached_behavior_kind(self):
        cached = getattr(self.api, '_behavior_captcha', None)
        if not isinstance(cached, tuple) or len(cached) != 5:
            return None
        stadium, venue, generation, at, kind = cached
        if (stadium, venue, generation) != (self.STADIUM, self.VENUE, getattr(self.client, 'session_generation', 0)):
            return None
        try:
            age = time.monotonic() - float(at)
        except (TypeError, ValueError):
            return None
        if not 0 <= age <= self.BEHAVIOR_CACHE_SECONDS:
            return None
        return kind if isinstance(kind, str) else ''

    def _behavior_kind(self):
        kind = self._cached_behavior_kind()
        if kind is not None:
            return kind
        # Real XdtyApi is primed by warm_hot_path so preparation does not add
        # another network round-trip to the release-time hot path.
        if isinstance(self.api, XdtyApi):
            return ''
        try:
            config = self.api.get_venue_config(self.STADIUM, self.VENUE, int(self.court['category_id']))
        except Exception:
            return ''
        if (isinstance(config, dict) and config.get('status') == 1
                and isinstance(config.get('data'), dict) and isinstance(config['data'].get('info'), dict)):
            return self._remember_behavior(config['data']['info'])
        return ''

    def _behavior_verification(self, challenge, solution):
        from behavior_captcha import encrypt_payload
        kind = challenge.get('captchaType') if isinstance(challenge, dict) else None
        if kind == 'clickWord':
            points = solution.get('points') if isinstance(solution, dict) else solution
            words = challenge.get('wordList') or []
            if not isinstance(points, (list, tuple)) or len(points) != len(words):
                raise CaptchaError('行为验证码识别结果数量不符')
            payload = []
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise CaptchaError('行为验证码识别坐标异常')
                try:
                    x, y = int(round(float(point[0]))), int(round(float(point[1])))
                except (TypeError, ValueError, OverflowError):
                    raise CaptchaError('行为验证码识别坐标异常') from None
                if not (0 <= x <= 10000 and 0 <= y <= 10000):
                    raise CaptchaError('行为验证码识别坐标异常')
                payload.append({'x': x, 'y': y})
        elif kind == 'blockPuzzle':
            raw_x = solution.get('x') if isinstance(solution, dict) else solution
            if isinstance(raw_x, bool) or not isinstance(raw_x, (int, float)):
                raise CaptchaError('滑块验证码识别结果异常')
            try:
                x = int(round(float(raw_x)))
            except (TypeError, ValueError, OverflowError):
                raise CaptchaError('滑块验证码识别结果异常') from None
            if not 0 <= x <= 10000:
                raise CaptchaError('滑块验证码识别结果异常')
            payload = {'x': x, 'y': 5}
        else:
            raise CaptchaError('不支持的行为验证码类型')
        try:
            point_json = encrypt_payload(payload, challenge.get('secretKey'))
        except Exception:
            raise CaptchaError('行为验证码校验准备失败') from None
        try:
            result = self.api.verify_behavior_captcha(kind, challenge.get('challengeToken'), point_json)
        except SafeError:
            raise
        except Exception:
            raise RetryLater('行为验证码校验请求网络异常') from None
        if isinstance(result, dict) and result.get('status') == -1:
            raise PreSubmitAuthenticationExpired('学校登录已失效，需要重新验证')
        if not isinstance(result, dict) or result.get('status') != 1:
            info = str(result.get('info', '')) if isinstance(result, dict) else ''
            error = response_failure(info, '行为验证未通过，请重试')
            if isinstance(error, (AuthenticationExpired, RetryLater)):
                raise error
            raise CaptchaError('行为验证未通过，请重试') from None
        data = result.get('data')
        proof = data.get('captchaVerification') if isinstance(data, dict) else None
        if not isinstance(proof, str) or not proof.strip() or len(proof) > 4096:
            raise CaptchaError('行为验证结果异常，请重试')
        return proof.strip()

    def warm_hot_path(self, *, qualification=False, deadline=None, query_only=False):
        """Pre-warm UID, stadium session context, and TLS keep-alive before drop time."""
        try:
            if not query_only or self.api.can_query_without_warm(self.STADIUM) is not True:
                self.api.warm_context(self.STADIUM)
        except Exception:
            if (query_only and isinstance(self.api, XdtyApi)
                    and self.api.context_probe_rejected(self.STADIUM) is True):
                # A parameter rejection already proved this server session needs
                # exact activation. Avoid another rejected query and repair here.
                logger.info('场馆会话激活未完成，跳过本轮无效余量探测 stadium=%s', self.STADIUM)
                raise RetryLater('学校场馆会话准备暂未完成') from None
            logger.debug("开抢前会话预热跳过（非致命）", exc_info=True)
        config_due = deadline is None or deadline - time.monotonic() >= 10
        if config_due and (qualification or (not query_only and self._cached_behavior_kind() is None)):
            try:
                config = self.api.get_venue_config(self.STADIUM, self.VENUE, int(self.court['category_id']))
                info = config.get('data', {}).get('info', {}) if isinstance(config, dict) else {}
                if isinstance(config, dict) and config.get('status') == 1 and isinstance(info, dict):
                    self._remember_behavior(info)
                    if qualification:
                        if info.get('isCanAppoint') in (False, 0, '0'):
                            error = response_failure(info.get('isCanAppointMsg', ''), '学校当前不允许预约，请在官方小程序核对预约资格')
                            if isinstance(error, RetryLater) or isinstance(error, AuthenticationExpired):
                                raise error
                            self.api._qualification = (self.STADIUM, self.VENUE, self.client.session_generation, time.monotonic(), str(error))
                            raise QualificationError(str(error))
                        if info.get('needRemark') in (1, '1'):
                            self.api._qualification = (self.STADIUM, self.VENUE, self.client.session_generation, time.monotonic(), '场馆要求填写预约备注，请在官方小程序预约')
                            raise QualificationError(self.api._qualification[-1])
                        if info.get('verify_phone') in (True, 1, '1') and not info.get('phone'):
                            self.api._qualification = (self.STADIUM, self.VENUE, self.client.session_generation, time.monotonic(), '场馆要求验证手机号，请在官方小程序完成')
                            raise QualificationError(self.api._qualification[-1])
                        self.api._qualification = None
            except SafeError:
                raise
            except Exception:
                logger.debug('场馆资格准备暂不可用', exc_info=True)
        if not query_only and self._cached_behavior_kind():
            try:
                import behavior_captcha
                from cryptography.hazmat.primitives import padding
                from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
                _ = (behavior_captcha, padding, Cipher, algorithms, modes)
            except Exception:
                pass

    def _validate_local_slot(self, slot, *, prepared=False):
        if (not prepared and hasattr(self, '_query_at') and (time.monotonic() - self._query_at > 5
                or self._query_generation != self.client.session_generation
                or self._query_scope != (self.STADIUM, self.VENUE))):
            return self._fresh(slot)
        any_court = badminton_mode(self.court) == "time"
        area_ids = {str(value) for value in json.loads(self.court["user_range"])} if any_court else {self.court["area_id"]}
        if slot.stadium_id and ((slot.stadium_id, slot.venue_id, slot.category_id) != (
                self.court["stadium_id"], self.court["venue_id"], self.court["category_id"]) or str(slot.column_id) not in area_ids):
            raise SafeError("场馆已切换，请重新选择")
        if slot.remaining <= 0:
            raise RetryLater("目标场次已变化、锁定或满员")
        if not math.isfinite(slot.price) or slot.price != 0:
            raise SafeError("目标场次需要付费，请在官方小程序中处理")
        return slot

    def _fresh(self, slot):
        any_court = badminton_mode(self.court) == "time"
        area_ids = {str(value) for value in json.loads(self.court["user_range"])} if any_court else {self.court["area_id"]}
        if slot.stadium_id and ((slot.stadium_id, slot.venue_id, slot.category_id) != (
                self.court["stadium_id"], self.court["venue_id"], self.court["category_id"]) or str(slot.column_id) not in area_ids):
            raise SafeError("场馆已切换，请重新选择")
        logger.info('提交前场次复查开始 date=%s time=%s', slot.date, slot.time)
        try:
            current = next((s for s in (self._query(exact=True) if any_court else self.query()) if s.key == slot.key), None)
        except Exception as error:
            logger.warning('提交前场次复查失败 date=%s time=%s error_type=%s', slot.date, slot.time, type(error).__name__)
            raise
        if current is None or current.remaining <= 0:
            logger.info('提交前场次复查未通过 date=%s time=%s reason=场次消失或无余量', slot.date, slot.time)
            raise RetryLater("目标场次已变化、锁定或满员")
        if not math.isfinite(current.price) or current.price != 0:
            logger.info('提交前场次复查未通过 date=%s time=%s reason=场次收费', slot.date, slot.time)
            raise SafeError("目标场次需要付费，请在官方小程序中处理")
        if (current.area_name, current.week, current.week_name) != (slot.area_name, slot.week, slot.week_name):
            logger.info('提交前场次复查未通过 date=%s time=%s reason=场次信息变化', slot.date, slot.time)
            raise SafeError("目标场次信息已变化，请重新查询")
        logger.info('提交前场次复查通过 date=%s time=%s remaining=%s', slot.date, slot.time, current.remaining)
        return current

    def _slot_identity(self, slot):
        return (self.account, slot.date, str(getattr(slot, "stadium_id", None) or self.STADIUM),
                str(getattr(slot, "venue_id", None) or self.VENUE), slot.time)

    def day_state(self, day):
        """Legacy locks stay conservative until identified against official records."""
        with self._db() as db:
            query = "SELECT state FROM orders WHERE account=? AND day=?"
            if self.multi:
                query += " AND NOT EXISTS (SELECT 1 FROM order_legacy_resolved r JOIN order_meta m ON m.account=r.account AND m.day=r.day WHERE r.account=orders.account AND r.day=orders.day AND r.slot_time=m.slot_time AND r.area_id=m.area_id AND COALESCE(r.order_id,'')=COALESCE(m.order_id,''))"
            row = db.execute(query, (self.account, day)).fetchone()
            meta = db.execute("SELECT slot_time,order_id FROM order_meta WHERE account=? AND day=?",
                              (self.account, day)).fetchone() if row else None
        if row and meta:
            return self._monitor_lock_state(day, meta[0], meta[1], row[0])
        return row[0] if row else None

    @staticmethod
    def _unattributed_schema(db):
        db.execute("CREATE TABLE IF NOT EXISTS order_unattributed (account TEXT, day TEXT, slot_time TEXT, order_id TEXT, PRIMARY KEY(account,day,slot_time,order_id))")

    def _venue_locks(self, db, day):
        return {tm: self._monitor_lock_state(day, tm, oid, state) for tm,state,oid in db.execute(
            "SELECT slot_time,state,order_id FROM order_slots WHERE account=? AND day=? AND stadium=? AND venue=?",
            (self.account,day,str(self.STADIUM),str(self.VENUE)))}

    def _monitor_lock_state(self, day, tm, oid, state):
        # Observation affects the explanation, never deletes persisted protection.
        observed = getattr(self, '_monitor_order_states', {}).get((day, tm, oid), ())
        return 'unknown' if 'unknown' in observed else state

    def scoped_locks(self, day):
        """Only orders known to belong to this venue count towards its one-order cap."""
        with self._db() as db:
            return self._venue_locks(db, day)

    def sport_locks(self, day):
        """Count the same sport across campuses, but never infer a sport from time alone."""
        with self._db() as db:
            self._unattributed_schema(db)
            category = self.court["category_id"]
            locks = self._venue_locks(db, day)
            rows = db.execute("""
                SELECT s.slot_time,s.state,s.order_id FROM order_slots s
                LEFT JOIN sport_venues v ON v.stadium=s.stadium AND v.venue=s.venue
                LEFT JOIN sport_orders o ON o.account=s.account AND o.order_id=s.order_id
                WHERE s.account=? AND s.day=? AND COALESCE(o.category,v.category)=?
                UNION ALL
                SELECT u.slot_time,'success',u.order_id FROM order_unattributed u
                JOIN sport_orders o ON o.account=u.account AND o.order_id=u.order_id
                WHERE u.account=? AND u.day=? AND o.category=?
            """, (self.account,day,category,self.account,day,category))
            for tm,state,oid in rows:
                value = self._monitor_lock_state(day, tm, oid, state)
                locks[tm] = 'unknown' if value == 'unknown' or locks.get(tm) == 'unknown' else value
            return locks

    def locked_times(self, day):
        with self._db() as db:
            locked=self._venue_locks(db, day)
            self._unattributed_schema(db)
            for tm, in db.execute("SELECT DISTINCT slot_time FROM order_unattributed WHERE account=? AND day=?",(self.account,day)):
                locked.setdefault(tm,'success')
            return locked

    def slot_state(self, slot):
        if not self.multi:
            return self.day_state(slot.date)
        legacy = self.day_state(slot.date)
        if legacy:
            return legacy
        with self._db() as db:
            row = db.execute("SELECT state FROM order_slots WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?", self._slot_identity(slot)).fetchone()
            if row:return row[0]
            self._unattributed_schema(db)
            official=db.execute("SELECT 1 FROM order_unattributed WHERE account=? AND day=? AND slot_time=? LIMIT 1",(self.account,slot.date,slot.time)).fetchone()
        return 'success' if official else None

    def _check_day(self, slot):
        if self.slot_state(slot):
            raise SafeError("该场次已有成功或结果未知的提交，请先核对官方预约记录" if self.multi else
                            "该日期已有成功或结果未知的提交，请先核对官方预约记录")

    @staticmethod
    def _attempt_schema(db):
        db.execute("CREATE TABLE IF NOT EXISTS order_attempts (account TEXT,day TEXT,stadium TEXT,venue TEXT,slot_time TEXT,area_id TEXT,attempt_id TEXT,order_id TEXT DEFAULT '',PRIMARY KEY(account,day,stadium,venue,slot_time))")

    def bind_confirmed_order(self, entry, order_id):
        """Bind one independently identified test order to its original local attempt."""
        from datetime import datetime, timezone
        if entry.get('account') != self.account or not str(order_id).isdigit():
            return False
        context = (self.account, entry['date'], str(entry['stadium_id']), str(entry['venue_id']), entry['time'])
        with self._lock, self._db() as db:
            self._attempt_schema(db)
            current = db.execute("SELECT area_id,state,order_id FROM order_slots WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?", context).fetchone()
            if not current or current[0] != str(entry['area_id']) or current[1] != 'success':
                return False
            attempt = db.execute("SELECT attempt_id,order_id FROM order_attempts WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?", context).fetchone()
            expected = entry.get('attempt_id')
            if expected:
                if not attempt or attempt[0] != expected:
                    return False
            else:
                # Older releases saved the precise test registration time and a
                # submit event. Require the latest event to identify that attempt.
                if not entry.get('token_id') or not isinstance(entry.get('old_ids'), list) or str(order_id) in entry['old_ids']:
                    return False
                event = db.execute("SELECT reason,created FROM order_events WHERE account=? AND day=? AND reason LIKE '提交前持久化:%' ORDER BY id DESC LIMIT 1", (self.account,entry['date'])).fetchone()
                if not event:
                    return False
                if db.execute("SELECT COUNT(*) FROM order_events WHERE account=? AND day=? AND reason LIKE '提交前持久化:%' AND created=?", (self.account,entry['date'],event[1])).fetchone()[0] != 1:
                    return False
                registered = float(entry['due_at']) - int(entry['minutes'])*60
                submitted = datetime.fromisoformat(event[1]).replace(tzinfo=timezone.utc).timestamp()
                if not 0 <= registered - submitted <= 5:
                    return False
                expected = event[0].split(':',1)[1]
                if attempt and attempt[0] != expected:
                    return False
            if current[2] and str(current[2]) != str(order_id):
                return False
            if attempt and attempt[1] and str(attempt[1]) != str(order_id):
                return False
            db.execute("UPDATE order_slots SET order_id=? WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?", (str(order_id),*context))
            db.execute("INSERT OR REPLACE INTO order_attempts VALUES (?,?,?,?,?,?,?,?)", (*context,str(entry['area_id']),expected,str(order_id)))
            entry['attempt_id'] = expected
            return True

    def _journal_attempt(self, db, slot, attempt_id):
        self._attempt_schema(db)
        db.execute("INSERT OR REPLACE INTO order_attempts VALUES (?,?,?,?,?,?,?,?)", (*self._slot_identity(slot),str(slot.column_id),attempt_id,''))
        db.execute("CREATE TABLE IF NOT EXISTS order_attempt_names (attempt_id TEXT PRIMARY KEY,venue TEXT,area_name TEXT)")
        db.execute("INSERT OR REPLACE INTO order_attempt_names VALUES (?,?,?)", (attempt_id,slot.venue,slot.area_name))
        object.__setattr__(slot, '_attempt_id', attempt_id)
        if self.multi:
            db.execute("INSERT OR REPLACE INTO sport_venues VALUES (?,?,?)",
                       (*self._slot_identity(slot)[2:4], self.court["category_id"]))
            db.execute("INSERT INTO order_slots(account,day,stadium,venue,slot_time,area_id,state) VALUES (?,?,?,?,?,?,?)",
                       (*self._slot_identity(slot), slot.column_id, "unknown"))
        else:
            db.execute("INSERT INTO orders VALUES (?,?,?)", (self.account, slot.date, "unknown"))
            db.execute("INSERT OR REPLACE INTO order_meta(account,day,slot_time,area_id) VALUES (?,?,?,?)", (self.account, slot.date, slot.time, slot.column_id))
        db.execute("INSERT INTO order_events(account,day,old_state,new_state,reason) VALUES (?,?,?,?,?)",
                   (self.account,slot.date,None,'unknown','提交前持久化:'+attempt_id))

    def _discard_attempt(self, db, slot):
        if self.multi:
            db.execute("DELETE FROM order_slots WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=? AND state='unknown'", self._slot_identity(slot))
        else:
            db.execute("DELETE FROM orders WHERE account=? AND day=?", (self.account, slot.date))

    def _confirm_attempt(self, db, slot, result):
        data = result.get('data', {})
        oid = data.get('order_id', '') if isinstance(data, dict) else ''
        if oid:
            self._attempt_schema(db)
            db.execute("UPDATE order_attempts SET order_id=? WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?", (str(oid),*self._slot_identity(slot)))
        if self.multi:
            db.execute("UPDATE order_slots SET state='success',order_id=? WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?",
                       (str(oid or ''), *self._slot_identity(slot)))
        else:
            db.execute("UPDATE orders SET state='success' WHERE account=? AND day=?", (self.account, slot.date))
            if oid:
                db.execute("UPDATE order_meta SET order_id=? WHERE account=? AND day=?", (str(oid),self.account,slot.date))

    def prepare(self, slot, *, recheck=None):
        do_recheck = getattr(self._tls, "recheck", True) if recheck is None else recheck
        with self._lock:
            qualification = getattr(self.api, '_qualification', None)
            if (isinstance(qualification, tuple) and qualification[:3] == (self.STADIUM, self.VENUE, self.client.session_generation)
                    and time.monotonic() - qualification[3] < 120):
                raise QualificationError(qualification[-1])
            # Submission activates the exact scope unless getInterval just proved it live.
            from xdty_booking.api.endpoints import XdtyApi
            check = getattr(self._tls, 'prepare_check', None)
            if isinstance(self.api, XdtyApi):
                try:
                    if check is not None:
                        self.api.prepare_candidate_context(self.STADIUM, check)
                    elif self.api.has_active_context(self.STADIUM) is not True:
                        self.api.warm_context(self.STADIUM)
                except Cancelled:
                    raise
                except Exception:
                    raise RetryLater('学校场馆会话准备暂未完成') from None
            self._prepared = None
            self._prepared_behavior = False
            try:
                self._check_day(slot)
                fresh = self._fresh(slot) if do_recheck else self._validate_local_slot(slot)
                prepared_context = (dict(self.court), self.client.session_generation, replace(fresh))
                selected = [{"date": fresh.date, "week": fresh.week, "week_msg": fresh.week_name,
                             "area_name": fresh.area_name, "interval_time": fresh.time,
                             "interval_id": fresh.interval_id, "area_id": fresh.column_id, "price": "0"}]
                logger.info("预约预校验 date=%s time=%s", slot.date, slot.time)
                result = self.api.choose_verify(self.STADIUM, self.VENUE, selected)
                if (isinstance(result, dict) and result.get("status") == 0
                        and "参数错误" in str(result.get("info", ""))
                        and isinstance(self.api, XdtyApi)):
                    logger.info("预约预校验提示参数错误，强制重新激活场馆上下文并重试 stadium=%s", self.STADIUM)
                    try:
                        self.api.prepare_candidate_context(self.STADIUM, check or (lambda: None), force=True)
                    except Cancelled:
                        raise
                    except Exception:
                        raise RetryLater('学校场馆会话准备暂未完成') from None
                    result = self.api.choose_verify(self.STADIUM, self.VENUE, selected)
                business_result("预约预校验完成", result)
                if isinstance(result, dict) and result.get('status') == -1:
                    raise PreSubmitAuthenticationExpired('学校登录已失效，需要重新验证')
                if not isinstance(result, dict) or result.get("status") != 1:
                    info = str(result.get("info", "")) if isinstance(result, dict) else ""
                    raise response_failure(info, '学校预约预校验未通过，请在官方小程序核对预约资格和场次')
                behavior_kind = self._behavior_kind()
                if behavior_kind:
                    try:
                        response = self.api.get_behavior_captcha()
                    except SafeError:
                        raise
                    except Exception:
                        raise CaptchaError('行为验证码获取失败') from None
                    if isinstance(response, dict) and response.get('status') == -1:
                        raise PreSubmitAuthenticationExpired('学校登录已失效，需要重新验证')
                    if not isinstance(response, dict) or response.get('status') != 1:
                        info = str(response.get('info', '')) if isinstance(response, dict) else ''
                        error = response_failure(info, '行为验证码获取失败，请稍后重试')
                        if isinstance(error, RetryLater):
                            raise CaptchaError('行为验证码获取失败，请稍后重试') from None
                        raise error
                    try:
                        from behavior_captcha import normalize_challenge
                        challenge = normalize_challenge(response)
                    except ValueError:
                        raise CaptchaError('行为验证码数据异常') from None
                    if prepared_context[:2] != (self.court, self.client.session_generation):
                        raise SafeError('场馆或登录状态已变化，请重新获取验证码')
                    self._prepared = slot.key
                    self._prepared_at = time.monotonic()
                    self._prepared_context = prepared_context
                    self._prepared_behavior = True
                    logger.info("行为验证码已获取 type=%s", challenge['captchaType'])
                    return challenge
                image = self.api.get_captcha()
                if not isinstance(image, bytes) or not image or len(image) > 2_000_000:
                    raise SafeError("验证码获取失败")
                if not (image.startswith(b"\x89PNG\r\n\x1a\n") or image.startswith(b"\xff\xd8\xff") or image.startswith((b"GIF87a", b"GIF89a"))):
                    raise SafeError("验证码响应不是支持的图片格式")
                if prepared_context[:2] != (self.court, self.client.session_generation):
                    raise SafeError('场馆或登录状态已变化，请重新获取验证码')
                self._prepared = slot.key
                self._prepared_at = time.monotonic()
                self._prepared_context = prepared_context
                return image
            except SafeError:
                raise
            except Exception:
                raise RetryLater("预约预校验或验证码请求网络异常") from None

    def submit(self, slot, code, cancel_event=None, submit_gate=None, *, recheck=None, behavior=False):
        do_recheck = getattr(self._tls, "recheck", True) if recheck is None else recheck
        with self._lock:
            if self._prepared != slot.key or time.monotonic() - self._prepared_at > 120:
                raise SafeError("请重新获取该场次验证码")
            if bool(behavior) != bool(getattr(self, "_prepared_behavior", False)):
                raise SafeError("验证方式已变化，请重新获取验证码")
            verification = ""
            if behavior:
                verification = code.strip() if isinstance(code, str) else ""
                if (not verification or len(verification) > 4096
                        or any(ord(char) < 33 for char in verification)):
                    raise SafeError("行为验证结果无效，请重新获取验证码")
            elif not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9]{4}", code.strip()):
                raise SafeError("请输入四位验证码")
            try:
                self._check_day(slot)
                if do_recheck:
                    fresh = self._fresh(slot)
                else:
                    court, generation, confirmed = self._prepared_context
                    fields = ('date', 'time', 'interval_id', 'column_id', 'area_name', 'week', 'week_name',
                              'stadium_id', 'venue_id', 'category_id', 'venue', 'project', 'price')
                    if (court != self.court or generation != self.client.session_generation
                            or any(getattr(slot, key) != getattr(confirmed, key) for key in fields)):
                        raise SafeError('预校验场次或登录状态已变化，请重新获取验证码')
                    self._validate_local_slot(slot, prepared=True)
                    fresh = confirmed
                    logger.info('提交预约复用校方预校验 date=%s time=%s', slot.date, slot.time)
                self._cancelled(cancel_event)
                with self._db() as db:
                    attempt_id = uuid.uuid4().hex
                    self._journal_attempt(db, slot, attempt_id)
            except SafeError:
                raise
            except Exception:
                raise SafeError("无法锁定本地预约状态，未提交预约") from None
            try:
                self._cancelled(cancel_event)
                if submit_gate is not None and submit_gate() is False:
                    raise Cancelled("已停止或场次已截止")
            except Cancelled:
                try:
                    with self._db() as db:
                        self._discard_attempt(db, slot)
                except sqlite3.Error:
                    raise SafeError("已停止且本地状态无法更新，请先核对预约记录") from None
                raise Cancelled("已停止自动预约")
            self._prepared = None
            # 先持久化 unknown，断电或响应丢失后都不能自动重试下单。
            logger.info("提交预约 date=%s time=%s", slot.date, slot.time)
            self._last_attempt_stage = 'submit'
            submit_started = time.perf_counter()
            try:
                result = self.api.add_order(
                    stadium_id=self.STADIUM, venue_id=self.VENUE,
                    stadium_name=fresh.venue, project_name=fresh.project,
                    area_name=fresh.area_name, date=fresh.date, week=fresh.week,
                    week_msg=fresh.week_name, interval_time=fresh.time,
                    interval_id=fresh.interval_id, area_id=fresh.column_id,
                    captcha="" if behavior else code.strip(), price=0, category_id=int(fresh.category_id),
                    captcha_verification=verification)
            except Exception:
                self._observe(event_id=attempt_id,kind='submit',elapsed_ms=(time.perf_counter()-submit_started)*1000,captcha_ok=None)
                logger.exception("预约提交结果未知，已保留防重记录")
                raise SafeError("预约提交结果未知，请先在官方预约记录核对，程序不会重复提交") from None
            known = isinstance(result, dict) and not any(result.get(k) for k in ('outcome_unknown','duplicate','in_progress')) and result.get('status') in (0,1,-1)
            sport_name = {'2':'乒乓球','3':'羽毛球','8':'健身房','9':'网球'}.get(self.court['category_id'], '其他')
            outcome = ('success' if result.get('status') == 1 else 'failed') if known else 'unknown'
            logger.info('预约阶段耗时 phase=submit outcome=%s sport=%s elapsed_ms=%.1f', outcome, sport_name, (time.perf_counter()-submit_started)*1000)
            info_text = str(result.get('info', '')) if isinstance(result, dict) else ''
            captcha_ok = (True if result.get('status') == 1 else
                          (False if ('验证码' in info_text or (behavior and '验证' in info_text)) else None)) if known else None
            self._observe(event_id=attempt_id,kind='submit',elapsed_ms=(time.perf_counter()-submit_started)*1000,captcha_ok=captcha_ok)
            business_result("预约提交业务结果", result)
            if not isinstance(result, dict) or result.get("outcome_unknown") or result.get("duplicate") or result.get("in_progress") or result.get("status") not in (0, 1, -1):
                logger.error("预约返回结果未知，已保留防重记录")
                raise SafeError("预约提交结果未知，请先在官方预约记录核对，程序不会重复提交")
            if result.get("status") != 1:
                logger.warning("学校明确拒绝预约")
                try:
                    with self._db() as db:
                        self._discard_attempt(db, slot)
                except sqlite3.Error:
                    raise SafeError("预约未成功且本地状态保存失败，请核对官方预约记录") from None
                info = str(result.get("info", ""))
                if behavior:
                    if "验证" in info or "参数错误" in info:
                        raise CaptchaRejected("行为验证未通过，正在重新获取验证")
                else:
                    if "验证码" in info:
                        raise CaptchaRejected("学校未接受本次验证码，正在重新识别")
                    if ("验证参数错误" in info or "安全验证" in info
                            or "验证失败" in info or "验证未通过" in info):
                        self._remember_behavior({'behavior_captcha': True, 'behavior_captcha_type': ''})
                        raise CaptchaRejected("学校已启用行为验证，正在重新获取验证")
                error = response_failure(info, '学校拒绝了本次预约，请核对预约资格或重新登录')
                if isinstance(error, AuthenticationExpired):
                    raise SafeError('学校拒绝了本次预约，请核对预约资格或重新登录')
                raise error
            object.__setattr__(slot, "_confirmed", True)
            if isinstance(result.get("data"),dict):
                object.__setattr__(slot, "confirmed_id", str(result["data"].get("order_id") or ""))
            logger.info("预约成功 date=%s time=%s", slot.date, slot.time)
            try:
                with self._db() as db:
                    self._confirm_attempt(db, slot, result)
            except sqlite3.Error:
                # 已持久化 unknown，仍能防重。实际预约成功必须交给调用方通知。
                pass

    def order_unlock_candidates(self):
        """Read-only hint for display caching. Reconciliation remains authoritative."""
        with self._lock, self._db() as db:
            legacy = "SELECT COALESCE(m.order_id,'') FROM orders o LEFT JOIN order_meta m USING(account,day) WHERE o.account=?"
            if self.multi:
                legacy += " AND NOT EXISTS (SELECT 1 FROM order_legacy_resolved r WHERE r.account=o.account AND r.day=o.day AND r.slot_time=m.slot_time AND r.area_id=m.area_id AND COALESCE(r.order_id,'')=COALESCE(m.order_id,''))"
            rows = list(db.execute(legacy, (self.account,)))
            # A success without an ID cannot be released by historical details.
            # Live active rows can still identify it. Keep unknown submissions conservative.
            rows += list(db.execute("SELECT order_id FROM order_slots WHERE account=? AND (state<>'success' OR COALESCE(order_id,'')<>'')", (self.account,)))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='order_unattributed'").fetchone():
                rows += list(db.execute("SELECT order_id FROM order_unattributed WHERE account=?", (self.account,)))
        return None if any(not row[0] for row in rows) else {str(row[0]) for row in rows}

    def fetch_orders(self, *, active_only=False):
        from orders import fetch_orders
        with self._lock:
            return fetch_orders(self.api, active_only=active_only)

    def release_test_order(self, entry, recent_order_limit=5):
        """Release one confirmed test attempt using live targeted evidence only."""
        from types import SimpleNamespace
        from sports_catalog import CancelTarget, verify_cancelled
        from orders import fetch_orders
        from xdty_booking.api.endpoints import cancelled_order_cache
        if entry.get('account') != self.account or not entry.get('attempt_id') or entry.get('state') != 'done':
            raise SafeError('测试订单关联不完整，请刷新官方记录核对防重')
        target = CancelTarget(**entry['target'])
        if (str(entry.get('order_id')) != target.order_id or entry['date'] != target.date
                or entry['time'] != target.time or entry['area_name'] != target.area_name):
            raise SafeError('测试订单身份不一致，防重记录已保留')
        context = (self.account,entry['date'],str(entry['stadium_id']),str(entry['venue_id']),entry['time'])
        with self._lock:
            evidence = {}
            def details(oid, number):
                response = self.api.order_details(oid,number)
                if str(oid) == target.order_id:
                    evidence['target'] = response
                return response
            api = SimpleNamespace(my_subscribe=self.api.my_subscribe,order_details=details)
            snapshot = fetch_orders(api,target_order_id=target.order_id,recent_order_limit=recent_order_limit,target_date=entry['date'])
            payload = evidence.get('target', {})
            if not snapshot.complete or payload.get('status') != 1:
                raise SafeError('测试订单已取消，实时核对不完整；防重暂保留，请刷新官方记录')
            verify_cancelled(payload['data'],target)
            for row in snapshot.records:
                if row.order_id == target.order_id:
                    if row.state != 'cancelled':
                        raise SafeError('该订单仍含有效或待核对场次，防重已保留')
                elif row.state not in ('ended','cancelled'):
                    if (not row.date or not row.time or
                        row.date == entry['date'] and row.time == entry['time']
                        and row.stadium_id in ('',str(entry['stadium_id']))
                        and row.venue_id in ('',str(entry['venue_id']))):
                        raise SafeError('存在可能冲突的有效或待核对订单，防重已保留')
            with cancelled_order_cache(self._cache_account,entry['stadium_id'],entry['venue_id']) as cache, self._db() as db:
                self._attempt_schema(db)
                attempt = db.execute("SELECT attempt_id,order_id,area_id FROM order_attempts WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?",context).fetchone()
                lock = db.execute("SELECT state,order_id,area_id FROM order_slots WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?",context).fetchone()
                expected = (entry['attempt_id'],target.order_id,str(entry['area_id']))
                if attempt != expected:
                    raise SafeError('本地提交身份已变化，防重记录已保留')
                if not lock:
                    return True
                if lock != ('success',target.order_id,str(entry['area_id'])):
                    raise SafeError('本地预约已变化，防重记录已保留')
                if not cache.stage(entry['date'],entry['time'],entry['area_id'],target.order_id):
                    raise SafeError('仍有提交正在处理，防重记录已保留，请稍后核对')
                db.execute("DELETE FROM order_slots WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?",context)
                self._unattributed_schema(db)
                db.execute("DELETE FROM order_unattributed WHERE account=? AND day=? AND slot_time=? AND order_id=?", (self.account,entry['date'],entry['time'],target.order_id))
            logger.info('测试订单防重已清理 date=%s time=%s',entry['date'],entry['time'])
            return True

    def release_cancelled_slot(self, row, target):
        """Release one confirmed local success lock right after verified in-app cancellation."""
        from xdty_booking.api.endpoints import cancelled_order_cache
        oid = str(getattr(target, 'order_id', '') or '')
        day = str(getattr(target, 'date', '') or '')
        tm = str(getattr(target, 'time', '') or '')
        area_name = str(getattr(target, 'area_name', '') or '')
        if not (oid and day and tm):
            return False
        parts = set((getattr(row, 'venue', '') or '').split(' / '))
        with self._lock:
            with self._db() as db:
                self._attempt_schema(db)
                has_names = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='order_attempt_names'").fetchone())
                candidates = list(db.execute(
                    "SELECT stadium,venue,area_id,order_id FROM order_slots "
                    "WHERE account=? AND day=? AND slot_time=? AND state='success'",
                    (self.account, day, tm)))
                matched = []
                for stadium, venue, area, existing_oid in candidates:
                    if existing_oid == oid:
                        matched.append((stadium, venue, area, existing_oid))
                    elif not existing_oid and has_names and area_name:
                        attempt = db.execute(
                            "SELECT a.attempt_id, n.venue, n.area_name "
                            "FROM order_attempts a JOIN order_attempt_names n ON n.attempt_id=a.attempt_id "
                            "WHERE a.account=? AND a.day=? AND a.stadium=? AND a.venue=? AND a.slot_time=?",
                            (self.account, day, stadium, venue, tm)).fetchone()
                        if attempt and attempt[1] and attempt[1] in parts and attempt[2] == area_name:
                            matched.append((stadium, venue, area, existing_oid))
            if len(matched) != 1:
                return False
            stadium, venue, area, existing_oid = matched[0]
            with cancelled_order_cache(self._cache_account, stadium, venue) as cache, self._db() as db:
                if not cache.stage(day, tm, area, oid):
                    return False
                db.execute(
                    "DELETE FROM order_slots WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=? AND state='success' AND COALESCE(order_id,'')=?",
                    (self.account, day, stadium, venue, tm, existing_oid or ''))
                self._attempt_schema(db)
                db.execute(
                    "UPDATE order_attempts SET order_id=? WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=? AND COALESCE(order_id,'')=''",
                    (oid, self.account, day, stadium, venue, tm))
                self._unattributed_schema(db)
                db.execute(
                    "DELETE FROM order_unattributed WHERE account=? AND day=? AND slot_time=? AND order_id=?",
                    (self.account, day, tm, oid))
                db.execute(
                    "INSERT INTO order_events(account,day,old_state,new_state,reason) VALUES (?,?,?,?,?)",
                    (self.account, day, 'success', None, '应用内确认取消并清理防重'))
            logger.info('应用内取消防重已清理 date=%s time=%s', day, tm)
            return True

    def reconcile_monitor(self, progress=None, target_days=None, *, scope_current_sport=False, recent_order_limit=None, queue_courts=None, first_page=None):
        """Check all pages, expanding history only for locks relevant to target_days."""
        from orders import fetch_orders
        days = None if target_days is None else tuple(sorted({str(day) for day in target_days if day}))
        scopes = None
        if queue_courts is not None:
            scopes = set()
            for court in queue_courts:
                try:
                    values = tuple(str(court[k]) for k in ('stadium_id', 'venue_id', 'category_id'))
                    if not all(v.isdigit() and int(v) > 0 for v in values):raise ValueError()
                except (KeyError, TypeError, ValueError):
                    raise SafeError('队列场馆范围无效，请重新选择') from None
                scopes.add(values)
            if not scopes:raise SafeError('队列没有可核对的场馆')
        with self._lock:
            with self._db() as db:
                if days is not None and not days:
                    locked_ids = set()
                else:
                    day_clause = ""
                    day_params = ()
                    if days is not None:
                        placeholders = ",".join("?" for _ in days)
                        day_clause = f" AND day IN ({placeholders})"
                        day_params = days
                    # A resolved legacy entry remains as migration evidence. It no
                    # longer owns a lock in multi-slot mode. Including its cancelled
                    # identifier here would expand every poll to the entire history.
                    legacy_filter = (" AND NOT EXISTS (SELECT 1 FROM order_legacy_resolved r "
                                     "WHERE r.account=o.account AND r.day=o.day "
                                     "AND r.slot_time=m.slot_time AND r.area_id=m.area_id "
                                     "AND COALESCE(r.order_id,'')=COALESCE(m.order_id,''))") if self.multi else ""
                    legacy_day = day_clause.replace(" day ", " o.day ") if day_clause else ""
                    locked_ids = {row[0] for row in db.execute(
                        "SELECT m.order_id FROM order_meta m JOIN orders o USING(account,day) "
                        "WHERE o.account=? AND m.order_id<>''" + legacy_day + legacy_filter,
                        (self.account, *day_params))}
                    if self.multi:
                        if scope_current_sport:
                            slot_day = day_clause.replace(" day ", " s.day ") if day_clause else ""
                            covered = scopes if scopes is not None else {(str(self.STADIUM), str(self.VENUE), self.court['category_id'])}
                            conditions = ' OR '.join('(s.stadium=? AND s.venue=?) OR COALESCE(o.category,v.category)=?' for _ in covered)
                            params = tuple(value for scope in sorted(covered) for value in scope)
                            locked_ids.update(row[0] for row in db.execute(
                                "SELECT s.order_id FROM order_slots s "
                                "LEFT JOIN sport_venues v ON v.stadium=s.stadium AND v.venue=s.venue "
                                "LEFT JOIN sport_orders o ON o.account=s.account AND o.order_id=s.order_id "
                                "WHERE s.account=? AND s.order_id<>''" + slot_day +
                                " AND (" + conditions + ")",
                                (self.account, *day_params, *params)))
                        else:
                            locked_ids.update(row[0] for row in db.execute(
                                "SELECT order_id FROM order_slots WHERE account=? AND order_id<>''" + day_clause,
                                (self.account, *day_params)))
                        self._unattributed_schema(db)
                        locked_ids.update(row[0] for row in db.execute(
                            "SELECT order_id FROM order_unattributed WHERE account=? AND order_id<>''" + day_clause,
                            (self.account, *day_params)))
            fetch_kwargs = dict(monitor_ids=locked_ids, progress=progress)
            if first_page is not None:
                fetch_kwargs['first_page'] = first_page
            if recent_order_limit is not None:
                fetch_kwargs.update(recent_order_limit=recent_order_limit, target_days=days)
            snapshot = fetch_orders(self.api, **fetch_kwargs)
            if progress:
                progress("正在核对本地预约记录…")
            if not snapshot.complete:
                raise RetryLater(snapshot.warning or "官方预约记录不完整，保留防重")
            observed = {}
            for row in snapshot.records:
                observed.setdefault((row.date, row.time, row.order_id), set()).add(row.state)
            self._monitor_order_states = observed
            logger.info("监控订单核对完成 pages=%s details=%s history_omitted=%s",
                        snapshot.pages, len(snapshot.records), snapshot.history_omitted)
            return self.reconcile_orders(snapshot)

    def reconcile_orders(self, snapshot=None):
        """只读官方记录，并保守修复本账号防重。缺记录和不全分页绝不解锁。"""
        from orders import ReconcileResult
        from xdty_booking.api.endpoints import cancelled_order_cache
        snapshot = self.fetch_orders() if snapshot is None else snapshot
        if self.multi:
            return self._reconcile_slots(snapshot)
        confirmed, unlocked = [], []
        with self._lock, cancelled_order_cache(self._cache_account,self.STADIUM,self.VENUE) as cache, self._db() as db:
            local = dict(db.execute("SELECT day,state FROM orders WHERE account=?", (self.account,)))
            meta = {r[0]: r[1:] for r in db.execute("SELECT day,slot_time,area_id,order_id FROM order_meta WHERE account=?", (self.account,))}
            days = set(local) | {r.date for r in snapshot.records if r.is_gym and r.date}
            for day in days:
                rows = [r for r in snapshot.records if r.is_gym and r.date == day]
                active = [r for r in rows if r.state == 'active']
                old = local.get(day)
                new = old
                reason = ''
                if active:
                    if day in meta:
                        tm, area, oid = meta[day]
                        identified = next((r for r in active if r.time == tm and (not r.area_id or r.area_id == area) and (not oid or oid == r.order_id)), None)
                        if identified and identified.order_id:
                            db.execute("UPDATE order_meta SET order_id=? WHERE account=? AND day=?", (identified.order_id,self.account,day))
                    new, reason = 'success', '官方有效预约'
                    if old == 'unknown' and day in meta:
                        tm, area, oid = meta[day]
                        matched = next((r for r in active if r.time == tm and (not r.area_id or r.area_id == area) and (not oid or oid == r.order_id)), None)
                        if matched: confirmed.append(matched)
                elif old and snapshot.complete and not snapshot.history_omitted and day in meta:
                    tm, area, oid = meta[day]
                    matched = [r for r in rows if r.time == tm and (not r.area_id or r.area_id == area) and (not oid or oid == r.order_id)]
                    # Cancellation needs an identifiable exact order; legacy rows stay locked.
                    if oid and matched and all(r.state == 'cancelled' for r in matched) and all(r.state in ('cancelled','ended') for r in rows) and cache.stage(day,tm,area,oid):
                        new, reason = None, '官方明确取消且无同日冲突'
                        unlocked.append(day)
                if new != old:
                    if new:
                        db.execute("INSERT OR REPLACE INTO orders VALUES (?,?,?)", (self.account,day,new))
                        if active and day not in meta:
                            r=active[0]
                            db.execute("INSERT OR REPLACE INTO order_meta VALUES (?,?,?,?,?)", (self.account,day,r.time,r.area_id,r.order_id))
                    else:
                        db.execute("DELETE FROM orders WHERE account=? AND day=?", (self.account,day))
                        db.execute("DELETE FROM order_meta WHERE account=? AND day=?", (self.account,day))
                    db.execute("INSERT INTO order_events(account,day,old_state,new_state,reason) VALUES (?,?,?,?,?)", (self.account,day,old,new,reason))
        return ReconcileResult(snapshot,tuple(confirmed),tuple(unlocked))

    def _reconcile_slots(self, snapshot):
        """Each exact official order may release only its own persisted slot."""
        from orders import ReconcileResult
        from xdty_booking.api.endpoints import cancelled_order_cache
        confirmed, unlocked = [], []
        from dataclasses import replace
        # An order identifier already persisted at submit time can supply omitted
        # fields. Conflicting values and unidentified orders remain conservative.
        with self._db() as db:
            contexts = list(db.execute("SELECT day,slot_time,stadium,venue,area_id,order_id FROM order_slots WHERE account=? AND order_id<>''", (self.account,)))
            contexts += [(day,tm,'16','14',area,oid) for day,tm,area,oid in db.execute("SELECT day,slot_time,area_id,order_id FROM order_meta WHERE account=? AND order_id<>''", (self.account,))]
            self._unattributed_schema(db)
            whole_contexts = contexts + [(day,tm,'','','',oid) for day,tm,oid in db.execute("SELECT day,slot_time,order_id FROM order_unattributed WHERE account=? AND order_id<>''",(self.account,))]
        # Active official records can identify a successful local attempt even
        # when the service omits numeric venue fields. Require both saved names.
        with self._lock, self._db() as db:
            self._attempt_schema(db)
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='order_attempt_names'").fetchone():
                pending = list(db.execute("""SELECT s.day,s.slot_time,s.stadium,s.venue,s.area_id,a.attempt_id,n.venue,n.area_name
                    FROM order_slots s JOIN order_attempts a USING(account,day,stadium,venue,slot_time)
                    JOIN order_attempt_names n ON n.attempt_id=a.attempt_id
                    WHERE s.account=? AND s.state='success' AND COALESCE(s.order_id,'')=''""",(self.account,)))
                for day,tm,stadium,venue,area,attempt,name,area_name in pending:
                    matches = [r for r in snapshot.records if r.state=='active' and r.order_id and r.date==day and r.time==tm
                               and name and area_name and name in r.venue.split(' / ') and area_name in r.venue.split(' / ')
                               and (not r.stadium_id or r.stadium_id==stadium) and (not r.venue_id or r.venue_id==venue)
                               and (not r.area_id or r.area_id==area)]
                    candidates = {r.order_id for r in matches}
                    owners = [(d,t) for d,t,st,v,ar,at,n,an in pending if d==day and t==tm and n==name and an==area_name]
                    if snapshot.complete and len(candidates)==1 and len(owners)==1:
                        oid=next(iter(candidates))
                        db.execute("UPDATE order_slots SET order_id=? WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=?", (oid,self.account,day,stadium,venue,tm))
                        db.execute("UPDATE order_attempts SET order_id=? WHERE attempt_id=?", (oid,attempt))
                        contexts.append((day,tm,stadium,venue,area,oid))
                        whole_contexts.append((day,tm,stadium,venue,area,oid))
        normalized=[]
        for r in snapshot.records:
            if (getattr(r,'whole_cancelled',False) and r.state=='cancelled' and r.order_id
                    and not r.date and not r.time and snapshot.complete and not snapshot.history_omitted):
                associations={ctx for ctx in whole_contexts if ctx[5]==r.order_id and ctx[0] and ctx[1]}
                positions={(ctx[0],ctx[1]) for ctx in associations}
                scopes={ctx[2:5] for ctx in associations if any(ctx[2:5])}
                peers=[other for other in snapshot.records if other.order_id==r.order_id]
                if len(positions)==1 and len(scopes)<=1 and len(peers)==1:
                    day,tm=next(iter(positions))
                    stadium,venue,area=next(iter(scopes),('','',''))
                    if ((not r.stadium_id or r.stadium_id==stadium) and
                            (not r.venue_id or r.venue_id==venue) and
                            (not r.area_id or r.area_id==area)):
                        r=replace(r,date=day,time=tm,stadium_id=stadium,venue_id=venue,area_id=area)
            normalized.append(r)
        snapshot=replace(snapshot,records=tuple(normalized))
        records=[]
        unattributed=[]
        for r in snapshot.records:
            matches={ctx for ctx in contexts if ctx[5]==r.order_id and ctx[0]==r.date and ctx[1]==r.time}
            if len(matches)==1:
                _,_,stadium,venue,area,_=matches.pop()
                if ((not r.stadium_id or r.stadium_id==stadium) and (not r.venue_id or r.venue_id==venue)
                        and (not r.area_id or r.area_id==area)):
                    r=replace(r,stadium_id=stadium,venue_id=venue,area_id=area)
            if r.date and r.time and r.stadium_id and r.venue_id and r.area_id:
                records.append(r)
            elif r.date and r.time and r.state=='active':
                unattributed.append(r)
        with self._lock:
            with self._db() as db:
                self._unattributed_schema(db)
                for r in snapshot.records:
                    if r.state!='active' or not r.order_id:
                        continue
                    categories = [key for key, name in (("2","乒乓球"),("3","羽毛球"),("8","健身房"),("9","网球"))
                                  if name in (r.venue or "")]
                    if len(categories)==1:
                        db.execute("INSERT OR REPLACE INTO sport_orders VALUES (?,?,?)",
                                   (self.account,r.order_id,categories[0]))
                for r in unattributed:
                    db.execute("INSERT OR IGNORE INTO order_unattributed VALUES (?,?,?,?)",(self.account,r.date,r.time,r.order_id))
                # A later active record with all fields can move this official lock
                # to its known scope. A missing record can never release it.
                for r in records:
                    if r.state=='active' and r.order_id:
                        db.execute("INSERT OR IGNORE INTO order_slots VALUES (?,?,?,?,?,?,?,?)",(self.account,r.date,r.stadium_id,r.venue_id,r.time,r.area_id,'success',r.order_id))
                        db.execute("DELETE FROM order_unattributed WHERE account=? AND day=? AND slot_time=? AND order_id=?",(self.account,r.date,r.time,r.order_id))
                if snapshot.complete and not snapshot.history_omitted:
                    prior=list(db.execute("SELECT day,slot_time,order_id FROM order_unattributed WHERE account=?",(self.account,)))
                    for day,tm,oid in prior:
                        if not oid:continue
                        matched=[r for r in snapshot.records if r.order_id==oid]
                        if (matched and all(r.state=='cancelled' and r.date==day and r.time==tm for r in matched)):
                            db.execute("DELETE FROM order_unattributed WHERE account=? AND day=? AND slot_time=? AND order_id=?",(self.account,day,tm,oid))
                            unlocked.append(day)
            # The old ledger represents the original Xiang'an gym only. Resolve its
            # scope against an identifiable official order before allowing more slots.
            with cancelled_order_cache(self._cache_account,16,14) as cache, self._db() as db:
                legacy = list(db.execute("SELECT o.day,o.state,m.slot_time,m.area_id,m.order_id FROM orders o LEFT JOIN order_meta m USING(account,day) WHERE o.account=? AND NOT EXISTS (SELECT 1 FROM order_legacy_resolved r WHERE r.account=o.account AND r.day=o.day AND r.slot_time=m.slot_time AND r.area_id=m.area_id AND COALESCE(r.order_id,'')=COALESCE(m.order_id,''))", (self.account,)))
                for day, state, tm, area, oid in legacy:
                    matched = [r for r in records if r.stadium_id=='16' and r.venue_id=='14' and r.date==day and r.time==tm and r.area_id==area and (not oid or r.order_id==oid)]
                    active = [r for r in matched if r.state=='active' and r.order_id]
                    if len(active)==1:
                        r=active[0]
                        db.execute("INSERT OR REPLACE INTO order_slots VALUES (?,?,?,?,?,?,?,?)", (self.account,day,'16','14',tm,area,'success',r.order_id))
                        db.execute("INSERT OR REPLACE INTO order_legacy_resolved VALUES (?,?,?,?,?)", (self.account,day,tm,area,oid))
                        if state=='unknown':confirmed.append(r)
                    elif (oid and matched and snapshot.complete and not snapshot.history_omitted
                          and all(r.state=='cancelled' for r in matched)
                          and not any(r.date==day and r.time==tm and r.stadium_id in ('','16') and r.venue_id in ('','14') and r.state not in ('cancelled','ended') for r in snapshot.records)
                          and cache.stage(day,tm,area,oid)):
                        db.execute("INSERT OR REPLACE INTO order_legacy_resolved VALUES (?,?,?,?,?)", (self.account,day,tm,area,oid))
                        unlocked.append(day)
            with self._db() as db:
                scopes=set(db.execute("SELECT DISTINCT stadium,venue FROM order_slots WHERE account=?", (self.account,)))
            scopes.update((r.stadium_id,r.venue_id) for r in records if r.state=='active')
            for stadium, venue in sorted(scopes):
                with cancelled_order_cache(self._cache_account,stadium,venue) as cache, self._db() as db:
                    local = {(r[0],r[1]):r[2:] for r in db.execute("SELECT day,slot_time,area_id,state,order_id FROM order_slots WHERE account=? AND stadium=? AND venue=?", (self.account,stadium,venue))}
                    scoped=[r for r in records if r.stadium_id==stadium and r.venue_id==venue]
                    for r in scoped:
                        if r.state!='active' or not r.order_id:continue
                        old=local.get((r.date,r.time))
                        if old:
                            area,state,oid=old
                            # A different court/order must never identify an unknown submit.
                            if area!=r.area_id or (oid and oid!=r.order_id):continue
                            if state=='unknown':confirmed.append(r)
                        db.execute("INSERT OR REPLACE INTO order_slots VALUES (?,?,?,?,?,?,?,?)", (self.account,r.date,stadium,venue,r.time,r.area_id,'success',r.order_id))
                    if not snapshot.complete or snapshot.history_omitted:continue
                    for (day,tm),(area,state,oid) in local.items():
                        if not oid:continue
                        matched=[r for r in scoped if r.date==day and r.time==tm and r.area_id==area and r.order_id==oid]
                        conflicts=[r for r in snapshot.records if r.date==day and r.time==tm and r.stadium_id in ('',stadium) and r.venue_id in ('',venue) and r.state not in ('cancelled','ended')]
                        if matched and all(r.state=='cancelled' for r in matched) and not conflicts and cache.stage(day,tm,area,oid):
                            db.execute("DELETE FROM order_slots WHERE account=? AND day=? AND stadium=? AND venue=? AND slot_time=? AND order_id=?", (self.account,day,stadium,venue,tm,oid))
                            db.execute("INSERT INTO order_events(account,day,old_state,new_state,reason) VALUES (?,?,?,?,?)", (self.account,day,state,None,'官方明确取消场次'))
                            unlocked.append(day)
        return ReconcileResult(snapshot,tuple(confirmed),tuple(dict.fromkeys(unlocked)))

    @staticmethod
    def _cancelled(event):
        if event is not None and event.is_set():
            raise Cancelled("已停止自动预约")

    def auto_book(self, slot, solver, cancel_event=None, submit_gate=None, *, recheck=None, retry_wait=0.12):
        """每轮最多三个全新验证码，未知下单结果永远不重试。"""
        for attempt in range(3):
            self._last_attempt_stage = 'prepare'
            logger.info("自动验证码处理 attempt=%s", attempt+1)
            self._cancelled(cancel_event)
            phase_at = time.perf_counter()
            prepared = self.prepare(slot, recheck=recheck)
            sport = {'2':'乒乓球','3':'羽毛球','8':'健身房','9':'网球'}.get(self.court['category_id'], '其他')
            logger.info('预约阶段耗时 phase=prepare outcome=success sport=%s elapsed_ms=%.1f', sport, (time.perf_counter() - phase_at) * 1000)
            self._cancelled(cancel_event)
            try:
                phase_at = time.perf_counter()
                if isinstance(prepared, dict):
                    solve_behavior = getattr(solver, 'solve_behavior', None)
                    if not callable(solve_behavior):
                        raise CaptchaError('当前验证码模型不支持行为验证')
                    solution = solve_behavior(prepared)
                    logger.info('预约阶段耗时 phase=ocr outcome=success sport=%s elapsed_ms=%.1f behavior=%s',
                                sport, (time.perf_counter() - phase_at) * 1000, prepared.get('captchaType'))
                    self._cancelled(cancel_event)
                    proof = self._behavior_verification(prepared, solution)
                    self._cancelled(cancel_event)
                    self.submit(slot, proof, cancel_event=cancel_event, submit_gate=submit_gate,
                                recheck=recheck, behavior=True)
                    return
                code = solver.solve(prepared)
                logger.info('预约阶段耗时 phase=ocr outcome=success sport=%s elapsed_ms=%.1f', sport, (time.perf_counter() - phase_at) * 1000)
                if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9]{4}", code):
                    raise CaptchaError("验证码未识别出四位有效字符")
                self._cancelled(cancel_event)
                self.submit(slot, code, cancel_event=cancel_event, submit_gate=submit_gate, recheck=recheck)
                return
            except CaptchaError:
                logger.warning("验证码识别或校验未成功 attempt=%s", attempt+1)
                if attempt == 2:
                    raise CaptchaError("本轮验证码三次未成功") from None
                if retry_wait > 0:
                    if cancel_event is not None:
                        if cancel_event.wait(retry_wait):
                            self._cancelled(cancel_event)
                    else:
                        time.sleep(retry_wait)


def validate_hook(url):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc != "open.feishu.cn"
                or parsed.query or parsed.fragment
                or not re.fullmatch(r"/open-apis/bot/v2/hook/[A-Za-z0-9_-]+", parsed.path)):
            raise ValueError()
    except Exception:
        raise SafeError("请填写飞书自定义机器人的 HTTPS Webhook 地址") from None


def notify(url, secret, slot):
    if not slot._confirmed:
        raise SafeError("预约尚未确认成功，不发送成功通知")
    register_secrets(url, secret)
    validate_hook(url)
    started = time.perf_counter()
    payload = {"msg_type": "text", "content": {"text": f"厦大体育预约成功\n{slot.venue} · {slot.area_name}\n{slot.date} {slot.time}"}}
    if secret:
        timestamp = str(int(time.time()))
        signature = base64.b64encode(hmac.new(f"{timestamp}\n{secret}".encode(), b"", hashlib.sha256).digest()).decode()
        payload.update(timestamp=timestamp, sign=signature)
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(url, json=payload, timeout=10, allow_redirects=False)
            response.raise_for_status()
            result = response.json()
        if not isinstance(result, dict) or result.get("code") != 0:
            raise ValueError()
        logger.info("飞书接口确认接收通知 elapsed_ms=%.1f", (time.perf_counter()-started)*1000)
    except Exception:
        logger.exception("飞书通知未确认接收 elapsed_ms=%.1f", (time.perf_counter()-started)*1000)
        raise SafeError("预约已成功，但飞书未确认接收通知，请核对机器人配置与网络") from None
