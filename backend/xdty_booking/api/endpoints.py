import hashlib
import json
import logging
import random
import time
import threading
from contextlib import contextmanager
from typing import Dict, Any, Optional, List, Tuple
from xdty_booking.api.client import ApiClient
from xdty_booking.api.client import ServerBackoff
from requests import HTTPError, ReadTimeout
from requests.cookies import CookieConflictError
from xdty_booking.core.models import IntervalResponse

from diagnostics import logger


def _read_session_cookie(jar) -> str:
    try:
        return jar.get("PHPSESSID", "") or ""
    except CookieConflictError:
        return next((c.value for c in jar if c.name == "PHPSESSID" and c.value), "")


def _read_json(response):
    status = response.status_code
    if isinstance(status, int) and status >= 400:
        raise HTTPError('学校接口暂不可用')
    return response.json()

# 单进程全局锁；若需要多进程同时下单，改由服务端幂等键协调。
_order_lock = threading.Lock()
_completed_orders = {}
_uncertain_orders = set()
_order_contexts = {}

@contextmanager
def cancelled_order_cache(account, stadium_id, venue_id):
    """Hold the submit lock through SQLite commit, then invalidate only staged exact attempts.

    Callers must already have a complete official cancellation and a strong local order match.
    If any submit is in flight, cancellation cannot unlock a local day yet.
    """
    acquired = _order_lock.acquire(blocking=False)
    staged = set()
    class Cache:
        def stage(self, day, slot_time, area_id, order_id):
            if not acquired or not order_id:return False
            relevant = [key for key in set(_completed_orders) | _uncertain_orders
                        if str(key[0])==str(account) and str(key[1])==str(stadium_id) and str(key[2])==str(venue_id) and key[3]==day]
            matches=[]
            for key in relevant:
                context=_order_contexts.get(key)
                if context is None:return False  # Legacy process state cannot be attributed safely.
                tm,area,oid=context
                if tm == slot_time and str(area) == str(area_id) and oid and oid != str(order_id):return False
                if tm == slot_time and str(area) == str(area_id) and (not oid or oid == str(order_id)):
                    matches.append(key)
            staged.update(matches)
            return True
    try:
        yield Cache()
    except BaseException:
        raise
    else:
        for key in staged:
            _completed_orders.pop(key,None)
            _uncertain_orders.discard(key)
            _order_contexts.pop(key,None)
    finally:
        if acquired:_order_lock.release()


class XdtyApi:
    """
    厦大体育馆 H5 核心业务接口封装
    """
    def __init__(self, client: ApiClient, uid: Optional[str] = None):
        self.client = client
        self._uid = str(uid) if uid else None
        self._warmed_stadium = None
        self._interval_confirmed = None

    def check_login(self, auth_params: Optional[Dict[str, Any]] = None) -> Tuple[bool, str, Dict[str, Any]]:
        """
        方案 A：纯 HTTP 调用 Index/checkLogin 自动续登获取最新 PHPSESSID。
        
        :param auth_params: 包含 token, sign, uid, card_id, student_num 等认证上下文的字典
        :return: (is_success, new_phpsessid, response_data)
        """
        if not auth_params:
            return False, "", {"status": 0, "info": "未提供 auth_params 认证参数"}

        token = auth_params.get("token")
        if not token:
            return False, "", {"status": 0, "info": "auth_params 中缺少 token"}

        uid = str(auth_params.get("uid") or self._uid or "")
        card_id = str(auth_params.get("card_id") or "")
        student_num = str(auth_params.get("student_num") or card_id)
        school_id = str(auth_params.get("school_id") or "788")
        login_type = str(auth_params.get("login_type") or "4")
        user_type = str(auth_params.get("user_type") or "2")
        type_val = str(auth_params.get("type") or "1")
        course_id = str(auth_params.get("course_id") or "0")
        sign = str(auth_params.get("sign") or "")

        now_ts = int(time.time())
        nonce = str(auth_params.get("nonce") or random.randint(100000, 999999))

        payload = {
            "timestamp": now_ts,
            "nonce": nonce,
            "course_id": course_id,
            "uid": uid,
            "card_id": card_id,
            "login_type": login_type,
            "type": type_val,
            "school_id": school_id,
            "student_num": student_num,
            "user_type": user_type,
            "token": token,
            "sign": sign,
            "term_id": "",
            "id": "",
        }

        referer = (
            f"https://xdty.xmu.edu.cn/bdlp_h5_fitness_test/view/stadium/home.html?"
            f"timestamp={now_ts}&nonce={nonce}&course_id={course_id}&uid={uid}&card_id={card_id}&"
            f"login_type={login_type}&type={type_val}&school_id={school_id}&student_num={student_num}&"
            f"user_type={user_type}&token={token}&sign={sign}"
        )

        # 清理旧的/失效的 PHPSESSID，确保服务端以全新合法会话重新下发 Set-Cookie
        jar = self.client.session.cookies
        try:
            if "PHPSESSID" in jar:
                del jar["PHPSESSID"]
        except CookieConflictError:
            for cookie in [c for c in jar if c.name == "PHPSESSID"]:
                jar.clear(cookie.domain, cookie.path, cookie.name)

        try:
            resp = self.client.post("public/index.php/index/Index/checkLogin", data=payload, referer=referer)
            res_json = resp.json()
        except Exception as e:
            logger.error(f"调用 checkLogin 异常: {e}")
            return False, "", {"status": -1, "info": str(e)}

        if isinstance(res_json, dict) and res_json.get("status") == 1:
            # 从响应 Cookie 或 Set-Cookie header 中提取新的 PHPSESSID
            new_phpsessid = resp.cookies.get("PHPSESSID")
            if not new_phpsessid:
                set_cookie_header = resp.headers.get("Set-Cookie", "")
                import re
                match = re.search(r"PHPSESSID=([a-zA-Z0-9_\-]+)", set_cookie_header)
                if match:
                    new_phpsessid = match.group(1)

            if new_phpsessid:
                self.client.set_session_token(new_phpsessid)
                self._warmed_stadium = None
                self._interval_confirmed = None
                if uid:
                    self._uid = uid
                logger.info("checkLogin 自动续登成功")
                return True, new_phpsessid, res_json
            else:
                existing_phpsessid = _read_session_cookie(self.client.session.cookies)
                if existing_phpsessid:
                    return True, existing_phpsessid, res_json
                return False, "", {"status": 0, "info": "checkLogin 成功但未下发 PHPSESSID"}
        else:
            info = res_json.get("info", "未知错误") if isinstance(res_json, dict) else str(res_json)
            logger.warning("checkLogin 续登失败")
            return False, "", res_json


    def set_uid(self, uid: str):
        """设置当前用户的 UID"""
        if uid:
            self._uid = str(uid)

    def get_uid(self) -> str:
        """
        获取当前会话用户的 UID。
        若未显式指定，则尝试通过 my_subscribe 接口自动查询历史记录提取。
        """
        if self._uid:
            return self._uid
        try:
            res = self.my_subscribe(page=1)
            if isinstance(res, dict) and res.get("data") and len(res["data"]) > 0:
                uid = res["data"][0].get("uid")
                if uid:
                    self._uid = str(uid)
                    logger.info("已确认当前账号上下文")
                    return self._uid
        except Exception as e:
            logger.warning(f"自动获取用户 UID 异常: {e}")
        return self._uid or ""

    @staticmethod
    def generate_captcha_sign(r: float, t: int, uid: str) -> str:
        """
        根据前端 SignMD5 规则计算验证码拉取签名：
        1. 包含 r, t, uid 字段
        2. 按 key 字典序升序排序
        3. 拼接 key 和 value，并追加秘钥 'Lptiyu_123!%$'
        4. 计算 32 位小写 MD5
        """
        data = {"r": r, "t": t, "uid": uid}
        keys = sorted(data.keys())
        raw_str = "".join(f"{k}{data[k]}" for k in keys) + "Lptiyu_123!%$"
        return hashlib.md5(raw_str.encode("utf-8")).hexdigest()

    def get_category_stadium(self, category_id: int = 8) -> Dict[str, Any]:
        """查询分类下的体育场馆列表 (例如健身房: category_id=8)"""
        resp = self.client.post("public/index.php/index/Stadium/getCategoryStadium", data={"category_id": category_id})
        return resp.json()

    def get_stadium_details(self, stadium_id: int, *, timeout=(3, 6)) -> Dict[str, Any]:
        """获取场馆详细信息并初始化服务端 Session 的场馆上下文"""
        self._warmed_stadium = None
        self._warmed_generation = None
        self._interval_confirmed = None
        generation = self.client.session_generation
        key = (stadium_id, generation)
        try:
            resp = self.client.post("public/index.php/index/Stadium/getStadiumDetails", data={"id": stadium_id}, timeout=timeout)
        except ReadTimeout:
            if generation == self.client.session_generation and key in getattr(self, '_known_contexts', ()):
                stamp = time.monotonic()
                self._query_warm_retry_after = {k: v for k, v in getattr(self, '_query_warm_retry_after', {}).items()
                                                if k[1] == generation and v > stamp}
                self._query_warm_retry_after[key] = stamp + 30
                if self.context_probe_rejected(stadium_id):
                    logger.info('场馆详情读取超时，已拒绝的余量探测暂缓，等待重新激活场馆 stadium=%s', stadium_id)
                else:
                    logger.info('场馆详情读取超时，已初始化场馆的余量查询将在30秒内先行，提交仍需激活场馆')
            raise
        data = _read_json(resp)
        if generation != self.client.session_generation:
            raise HTTPError('学校登录状态已变化，请重新准备场馆会话')
        getattr(self, '_query_warm_retry_after', {}).pop(key, None)
        self._warmed_stadium = stadium_id if isinstance(data, dict) and data.get("status") == 1 else None
        self._warmed_generation = self.client.session_generation
        if self._warmed_stadium is not None:
            getattr(self, '_rejected_contexts', {}).pop(key, None)
            if not hasattr(self, '_known_contexts'):
                self._known_contexts = set()
            self._known_contexts.add((stadium_id, self.client.session_generation))
        return data

    def has_active_context(self, stadium_id) -> bool:
        """Whether this session already has stadium_id proven active on the server."""
        generation = self.client.session_generation
        if self._warmed_stadium == stadium_id and getattr(self, '_warmed_generation', None) == generation:
            return True
        confirmed = getattr(self, '_interval_confirmed', None)
        return isinstance(confirmed, tuple) and confirmed == (stadium_id, generation)

    def can_query_without_warm(self, stadium_id):
        key = (stadium_id, self.client.session_generation)
        if (key in getattr(self, '_known_contexts', ())
                and not self.context_probe_rejected(stadium_id)
                and getattr(self, '_query_warm_retry_after', {}).get(key, 0) > time.monotonic()):
            return True
        if getattr(self, '_requires_context_generation', None) == self.client.session_generation:
            return self._warmed_stadium == stadium_id and self._warmed_generation == self.client.session_generation
        return (stadium_id, self.client.session_generation) in getattr(self, '_known_contexts', ())

    def context_probe_rejected(self, stadium_id):
        key = (stadium_id, self.client.session_generation)
        return getattr(self, '_rejected_contexts', {}).get(key, 0) > time.monotonic()

    def prepare_candidate_context(self, stadium_id, check, *, force=False):
        """Ensure active stadium context; skip redundant call when just proven by getInterval."""
        check()
        if not force and self.has_active_context(stadium_id) is True:
            return
        if force:
            self._warmed_stadium = None
            self._warmed_generation = None
            self._interval_confirmed = None
        generation = self.client.session_generation
        try:
            self.warm_context(stadium_id)
        except ReadTimeout:
            check()
            if generation != self.client.session_generation:
                raise HTTPError('学校登录状态已变化，请重新准备场馆会话')
            logger.info('已选场次会话准备优先重试 stadium=%s attempt=2 read_timeout_seconds=8', stadium_id)
            details = self.get_stadium_details(stadium_id, timeout=(3, 8))
            if not isinstance(details, dict) or details.get('status') != 1:
                raise HTTPError('学校场馆会话准备暂未完成')
        check()

    def warm_context(self, stadium_id: int) -> None:
        """Pre-cache UID and stadium session context while warming TLS keep-alive."""
        self.get_uid()
        if self._warmed_stadium != stadium_id or getattr(self, '_warmed_generation', None) != self.client.session_generation:
            details = self.get_stadium_details(stadium_id)
            if not isinstance(details, dict) or details.get('status') != 1:
                raise HTTPError('学校场馆会话准备暂未完成')

    def get_intervals(self, venue_id: int, stadium_id: int, category_id: int = 8, user_range: str = "[67]") -> IntervalResponse:
        """查询场馆各日期和时段空余场次与 interval_id"""
        generation = self.client.session_generation
        resp = self.client.post(
            "public/index.php/stadium/interval/getInterval",
            data={
                "venue_id": venue_id,
                "stadium_id": stadium_id,
                "user_range": user_range,
                "category_id": category_id
            },
            timeout=(3, 8),
        )
        res_json = _read_json(resp)
        # 若服务端 Session 尚未初始化该场馆上下文导致“参数错误”，自动补调 getStadiumDetails 激活上下文并重试
        if isinstance(res_json, dict) and res_json.get("status") == 0 and "参数错误" in str(res_json.get("info", "")):
            key = (stadium_id, self.client.session_generation)
            stamp = time.monotonic()
            self._rejected_contexts = {k: v for k, v in getattr(self, '_rejected_contexts', {}).items()
                                       if k[1] == self.client.session_generation and v > stamp}
            self._rejected_contexts[key] = stamp + 30
            getattr(self, '_query_warm_retry_after', {}).pop(key, None)
            self._requires_context_generation = self.client.session_generation
            logger.info(f"getInterval 提示参数错误，自动调用 getStadiumDetails({stadium_id}) 激活服务端会话上下文并重试...")
            self._warmed_stadium = None
            self._interval_confirmed = None
            try:
                details = self.get_stadium_details(stadium_id)
                if not isinstance(details, dict) or details.get('status') != 1:
                    raise HTTPError('学校场馆会话准备暂未完成')
                data = details.get("data") if isinstance(details, dict) else None
                ur = data.get("user_range") if isinstance(data, dict) else None
                actual_user_range = ur if ur else user_range
                retry_resp = self.client.post(
                    "public/index.php/stadium/interval/getInterval",
                    data={
                        "venue_id": venue_id,
                        "stadium_id": stadium_id,
                        "user_range": actual_user_range,
                        "category_id": category_id
                    },
                    timeout=(3, 8),
                )
                retry_json = _read_json(retry_resp)
                if (isinstance(retry_json, dict) and retry_json.get("status") == 1
                        and generation == self.client.session_generation):
                    self._interval_confirmed = (stadium_id, generation)
                return IntervalResponse.from_dict(retry_json)
            except Exception:
                # A rejected probe must restore strict activation even if its repair times out.
                getattr(self, '_query_warm_retry_after', {}).pop(key, None)
                logger.warning('自动激活场馆上下文暂未完成')
                raise

        if (isinstance(res_json, dict) and res_json.get("status") == 1
                and generation == self.client.session_generation):
            key = (stadium_id, generation)
            self._interval_confirmed = key
            getattr(self, '_rejected_contexts', {}).pop(key, None)

        return IntervalResponse.from_dict(res_json)

    def choose_verify(self, stadium_id: int, venue_id: int, selected_slots: List[Dict[str, Any]], is_academy: int = 1, ids: Optional[str] = None) -> Dict[str, Any]:
        """选择场次预校验接口 (chooseVerify)"""
        # 与选场页的表单字段顺序和 JSON 编码保持一致。
        data = {
            "stadium_id": stadium_id,
            "selected": json.dumps(selected_slots, ensure_ascii=False, separators=(",", ":")),
            "venue_id": venue_id,
            "is_academy": is_academy,
        }
        if ids:
            data["ids"] = ids
        return _read_json(self.client.post(
            "public/index.php/index/stadium/chooseVerify",
            data=data,
            timeout=(3, 15),
        ))

    def get_venue_config(self, stadium_id: int, venue_id: int, category_id: int = 8, *, timeout=(3, 6)) -> Dict[str, Any]:
        """获取场馆预约配置 (needRemark, isCanAppoint, verify_phone 等)"""
        return _read_json(self.client.post(
            "public/index.php/index/Stadium/getVenueConfig",
            data={
                "stadium_id": stadium_id,
                "venue_id": venue_id,
                "category_id": category_id
            }, timeout=timeout
        ))

    def get_captcha(self, uid: Optional[str] = None) -> bytes:
        """
        获取下单图形验证码二进制流 (带 SignMD5 防刷校验)
        接口真实地址: /public/index.php/index/index/captcha
        """
        user_uid = uid or self.get_uid()
        r = random.random()
        t = int(time.time())
        sign = self.generate_captcha_sign(r=r, t=t, uid=user_uid)
        params = {
            "r": r,
            "t": t,
            "sign": sign
        }
        resp = self.client.get("public/index.php/index/index/captcha", params=params, timeout=(3, 8))

        content_type = resp.headers.get("content-type", "")
        if "application/json" in content_type or resp.content.startswith(b"{"):
            logger.error("获取验证码服务端返回非图片数据")
            raise ValueError("验证码响应不是图片")

        return resp.content

    def get_behavior_captcha(self) -> Dict[str, Any]:
        """获取 AJ-Captcha 行为验证挑战（点选文字或滑块拼图）。"""
        referer = f"{self.client.base_url}/view/stadium/confirm.html"
        resp = self.client.post("public/index.php/index/Captcha/get", data={},
                                referer=referer, timeout=(3, 15))
        return _read_json(resp)

    def verify_behavior_captcha(self, captcha_type: str, challenge_token: str, point_json: str) -> Dict[str, Any]:
        """提交加密后的点击/滑块位置，换取 addOrder 所需的 captchaVerification。"""
        referer = f"{self.client.base_url}/view/stadium/confirm.html"
        return _read_json(self.client.post(
            "public/index.php/index/Captcha/check",
            data={"captchaType": captcha_type, "challengeToken": challenge_token, "pointJson": point_json},
            referer=referer, timeout=(3, 15),
        ))

    def add_order(
        self,
        stadium_id: int,
        venue_id: int,
        stadium_name: str,
        project_name: str,
        area_name: str,
        date: str,
        week: str,
        week_msg: str,
        interval_time: str,
        interval_id: str,
        area_id: str,
        captcha: str,
        category_id: int = 8,
        price: float = 0,
        is_academy: int = 1,
        is_vip: int = 0,
        pay_type: int = 1,
        captcha_verification: str = ""
    ) -> Dict[str, Any]:
        """
        提交最终预约订单 (addOrder)
        """
        data = {
            "stadium_id": stadium_id,
            "venue_id": venue_id,
            "stadium_name": stadium_name,
            "project_name": project_name,
            "is_academy": is_academy,
            "academy_name": "",
            "mark": "",
            "details[0][date]": date,
            "details[0][week]": week,
            "details[0][week_msg]": week_msg,
            "details[0][area_name]": area_name,
            "details[0][interval_time]": interval_time,
            "details[0][interval_id]": interval_id,
            "details[0][area_id]": area_id,
            "details[0][price]": price,
            "uids": "",
            "category_id": category_id,
            "is_vip": is_vip,
            "pay_type": pay_type
        }
        if captcha_verification:
            # 行为验证路径按官方前端只提交 captchaVerification，不再附带旧 captcha。
            data["captchaVerification"] = captcha_verification
        else:
            data["captcha"] = captcha
        account = self._uid or _read_session_cookie(self.client.session.cookies)
        key = (str(account), stadium_id, venue_id, date, interval_id) if account else None
        if not _order_lock.acquire(blocking=False):
            return {"status": 0, "info": "已有预约请求处理中，请等待结果", "in_progress": True}
        try:
            if key in _completed_orders:
                return {**_completed_orders[key], "duplicate": True}
            if key in _uncertain_orders:
                return {"status": 0, "info": "此前提交结果未知，请先在官方预约记录中核对", "outcome_unknown": True}
            if key:
                _order_contexts[key]=(interval_time,str(area_id),'')
            try:
                resp = self.client.post("public/index.php/index/Stadium/addOrder", data=data, timeout=(3, 15))
                result = resp.json()
                if resp.status_code >= 400 or not isinstance(result, dict):
                    raise ValueError("无法确认服务端是否已处理预约")
            except ServerBackoff:
                return {'status': 0, 'info': '学校服务繁忙，请稍后重试'}
            except Exception as e:
                logger.error("预约提交结果无法确认: %s", type(e).__name__)
                if key:
                    _uncertain_orders.add(key)
                return {"status": 0, "info": "提交结果未知，请先在官方预约记录中核对", "outcome_unknown": True}
            if key and result.get("status") == 1:
                _completed_orders[key] = result
                payload=result.get('data',{})
                oid=str(payload.get('order_id','')) if isinstance(payload,dict) else ''
                _order_contexts[key]=(interval_time,str(area_id),oid)
            return result
        finally:
            _order_lock.release()

    def my_subscribe(self, page: int = 1) -> Dict[str, Any]:
        """查询我的预约记录 (同时作为轻量级心跳探针)"""
        resp = self.client.post("public/index.php/index/stadium/mySubscribe", data={"p": page})
        return resp.json()

    def order_details(self, order_id: int, order_num: str = "") -> Dict[str, Any]:
        """查询预约订单详情 (获取预约场地、日期、时段等详细数据)"""
        data = {"order_id": order_id, "order_num": order_num}
        referer = f"https://xdty.xmu.edu.cn/bdlp_h5_fitness_test/view/stadium/order.html?id={order_id}"
        resp = self.client.post("public/index.php/index/stadium/orderDetails", data=data, referer=referer)
        return resp.json()
