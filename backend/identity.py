"""当前用户认证状态；不实现未经公开支持的密码协议或跨应用会话提取。"""
from dataclasses import dataclass, asdict
import threading
import time
import webbrowser
from urllib.parse import quote
import auth
from diagnostics import register_secrets

OFFICIAL_LOGIN = ('https://ids.xmu.edu.cn/authserver/login?service=' + quote(
    'https://xdty.xmu.edu.cn/bdlp_h5_fitness_test/public/index.php/index/login/xmLogin', safe=''))
LABELS = {'local': '本地有凭据，尚未验证', 'checking': '正在验证', 'valid': '登录有效',
          'network': '网络故障，已保留凭据', 'expired': '需重新认证', 'invalid': '认证响应异常',
          'missing': '尚未登录', 'changed': '账号变化，原任务不可自动恢复'}

@dataclass(frozen=True)
class LoginStatus:
    state: str
    label: str
    checked_at: float | None = None
    uid_changed: bool = False

class IdentityManager:
    def __init__(self, storage=auth, clock=time.time, min_interval=300):
        self.storage, self.clock, self.min_interval = storage, clock, min_interval
        self._lock = threading.Lock()
        self.session = storage.load('session') or {}
        self.preferences = storage.load('identity-preferences') or {}
        self._status = LoginStatus('local' if self.session.get('sid') and self.session.get('uid') else 'missing',
                                   LABELS['local' if self.session.get('sid') and self.session.get('uid') else 'missing'])
        self._last_attempt = None
        self._first_page = None
        self._epoch = 0
        self._last_renewal = (storage.load('identity-status') or {}).get('renewal_attempt')
        self._register()

    def _register(self):
        # 登录选项中的 0、1 等常量不能作为凭据在整行日志中替换。
        options = {'course_id', 'term_id', 'school_id', 'login_type', 'type', 'user_type'}
        params = self.session.get('auth_params') or {}
        register_secrets(self.session.get('sid', ''), self.session.get('uid', ''),
                         *(str(v) for k, v in params.items() if k not in options and v is not None))

    def snapshot(self):
        return self._status

    def _set(self, state, checked=False, changed=False):
        self._status = LoginStatus(state, LABELS[state], self.clock() if checked else self._status.checked_at, changed)
        return self._status

    def set_preferences(self, *, account='', remember_account=False, auto_login=False):
        # 密码只交给官方浏览器密码管理器，本程序没有密码输入/储存路径。
        self.preferences = dict(account=account if remember_account else '',
                                remember_account=bool(remember_account), auto_login=bool(auto_login))
        self.storage.save('identity-preferences', self.preferences)

    def accept_session(self, session):
        """只接收已经由官方认证客户端验证成功的结果；调用方仍须核对订单。"""
        if not isinstance(session, dict) or not session.get('sid') or not session.get('uid'):
            raise ValueError('登录结果不完整')
        self._epoch += 1
        self._first_page = None
        old_uid = self.session.get('uid')
        self.session = dict(session)
        self._register()
        self.storage.save('session', self.session)
        self._last_attempt = None
        changed = bool(old_uid and str(old_uid) != str(session['uid']))
        return self._set('changed' if changed else 'local', changed=changed)

    def clear(self):
        self._epoch += 1
        self._first_page = None
        self.storage.clear('session')
        self.storage.clear('identity-preferences')
        self.storage.clear('identity-status')
        self._last_renewal = None
        self.session, self.preferences = {}, {}
        self._last_attempt = None
        return self._set('missing')

    def open_official(self):
        return webbrowser.open(OFFICIAL_LOGIN)

    def validate(self, booking, force=False):
        if not self._lock.acquire(False):
            return self.snapshot()
        try:
            now = self.clock()
            if not force and self._last_attempt is not None and now - self._last_attempt < self.min_interval:
                return self.snapshot()
            if not self.session.get('sid') or not self.session.get('uid'):
                return self._set('missing')
            api_uid = getattr(booking.api, '_uid', None)
            if isinstance(api_uid, (str, int)) and str(api_uid) != str(self.session['uid']):
                self._first_page = None
                return self._set('changed', changed=True)
            epoch = self._epoch
            self._first_page = None
            self._last_attempt = now
            self._set('checking')
            try:
                # 与预约请求共用锁，不能在提交期间修改HTTP会话。
                lock = getattr(booking, '_lock', threading.RLock())
                with lock:
                    api, http = booking.api, booking.client
                    session_generation = getattr(http, 'session_generation', None)
                    result = api.my_subscribe(page=1)
                if epoch != self._epoch:
                    return self.snapshot()
                if (booking.api is not api or booking.client is not http
                        or getattr(http, 'session_generation', None) != session_generation):
                    return self._set('invalid')
                if not isinstance(result, dict):
                    return self._set('invalid')
                if result.get('status') == 1:
                    rows = result.get('data', [])
                    if isinstance(rows, dict):
                        rows = rows.get('list', rows.get('data', []))
                    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
                        return self._set('invalid')
                    if isinstance(rows, list):
                        uids = {str(r['uid']) for r in rows if isinstance(r, dict) and r.get('uid')}
                        if uids and uids != {str(self.session['uid'])}:
                            return self._set('changed', changed=True)
                    if str(getattr(booking.api, '_uid', '')) == str(self.session['uid']):
                        from orders import ValidatedFirstPage
                        evidence = ValidatedFirstPage(api, dict(result, data=rows), self.session['uid'])
                        evidence.generation = session_generation
                        self._first_page = evidence
                    return self._set('valid', checked=True)
                info = str(result.get('info', result.get('msg', '')))
                if any(x in info.lower() for x in ('登录', '登陆', '认证', 'login', 'expired', 'session')):
                    return self._set('expired')
                return self._set('invalid')
            except Exception:
                # 不将异常文本或请求内容传给UI，不删除任何已有凭据。
                return self.snapshot() if epoch != self._epoch else self._set('network')
        finally:
            self._lock.release()

    def take_first_page(self, booking):
        evidence, self._first_page = self._first_page, None
        return evidence if self._status.state == 'valid' and evidence is not None and evidence.api is booking.api else None

    def renew(self, booking, client_factory=None):
        """仅重放本程序官方扫码交接的原签名参数；失败交还用户，不改时间戳/签名。"""
        self._first_page = None
        if not self.preferences.get('auto_login') or not self.session.get('auth_params'):
            return self._set('expired')
        if self._last_renewal is not None and self.clock() - self._last_renewal < self.min_interval:
            return self.snapshot()
        if not self._lock.acquire(False):
            return self.snapshot()
        epoch = self._epoch
        try:
            self._last_renewal = self.clock()
            self.storage.save('identity-status', {'renewal_attempt': self._last_renewal})
            from cas_client import CasQrLoginClient
            epoch = self._epoch
            client = (client_factory or CasQrLoginClient)()
            original = dict(self.session['auth_params'])
            if str(original.get('uid', '')) != str(self.session['uid']):
                return self._set('changed', changed=True)
            with getattr(booking, '_lock', threading.RLock()):
                sid = client._do_check_login(original)
                if not sid:
                    return self._set('expired')
                client.phpsessid = sid
                profile = client._fetch_user_profile()
                if profile.get('status') != '有效 (Alive)':
                    return self._set('expired')
                if epoch != self._epoch:
                    return self._set('missing')
                new = dict(self.session, sid=sid)
                self.storage.save('session', new)
                self.session = new
                self._register()
                booking.client.set_session_token(sid)
            self._last_attempt = None
            return self._set('local')
        except Exception:
            return self.snapshot() if epoch != self._epoch else self._set('network')
        finally:
            self._lock.release()
