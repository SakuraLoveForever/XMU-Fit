"""可关闭的健身前提醒；程序退出后无调度。未知送达不自动重发。"""
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import queue
import re
import sqlite3
import threading
import time
import base64
import hmac
import requests

BJ=timezone(timedelta(hours=8))


def send_feishu(url,secret,text):
    from booking import validate_hook,SafeError
    validate_hook(url)
    payload={'msg_type':'text','content':{'text':text}}
    if secret:
        stamp=str(int(time.time()))
        sign=base64.b64encode(hmac.new(f'{stamp}\n{secret}'.encode(),b'',hashlib.sha256).digest()).decode()
        payload.update(timestamp=stamp,sign=sign)
    try:
        with requests.Session() as session:
            session.trust_env=False
            response=session.post(url,json=payload,timeout=10,allow_redirects=False)
            response.raise_for_status()
            result=response.json()
        if not isinstance(result,dict) or result.get('code')!=0:raise ValueError()
    except Exception:raise SafeError('飞书未确认接收提醒；请人工核对，未知送达不重发') from None

class ReminderService:
    def __init__(self,path,feishu_sender=send_feishu,extra_sender=None,channel_enabled=None,booking_factory=None,account_provider=None,clock=None):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.lock=threading.Lock();self.closed=threading.Event();self.thread=None
        self.booking_factory=booking_factory;self.account_provider=account_provider
        self.clock=clock or (lambda:datetime.now(BJ));self._source_booking=None;self._source_account=''
        self._desktop_valid = frozenset()

        self.events=queue.Queue(maxsize=100);self.status='提醒关闭；退出程序后不会提醒';self.sender=feishu_sender;self.extra_sender=extra_sender;self.channel_enabled=channel_enabled
        self.enabled=False;self.minutes=30;self.desktop=True;self.feishu=False;self.wechat=False;self.system=False;self.email=False;self.serverchan=False
        with self._db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS reminders (account TEXT,identity TEXT,channel TEXT,state TEXT,created REAL,PRIMARY KEY(account,identity,channel))')
            db.execute('CREATE TABLE IF NOT EXISTS reminder_settings (id INTEGER PRIMARY KEY,enabled INTEGER,minutes INTEGER,desktop INTEGER,feishu INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS reminder_extra_settings (id INTEGER PRIMARY KEY,wechat INTEGER,system INTEGER)')
            columns={r[1] for r in db.execute('PRAGMA table_info(reminder_extra_settings)')}
            for name in ('email','serverchan'):
                if name not in columns:db.execute('ALTER TABLE reminder_extra_settings ADD COLUMN '+name+' INTEGER NOT NULL DEFAULT 0')
            extra=db.execute('SELECT wechat,system,email,serverchan FROM reminder_extra_settings WHERE id=1').fetchone()
            if extra:self.wechat,self.system,self.email,self.serverchan=map(bool,extra)
            row=db.execute('SELECT enabled,minutes,desktop,feishu FROM reminder_settings WHERE id=1').fetchone()
            if row:self.enabled,self.minutes,self.desktop,self.feishu=bool(row[0]),row[1],bool(row[2]),bool(row[3])
        if self.enabled:self.status='提醒已启用；仅在本程序运行时检查'

    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.path,timeout=.5)
        try:
            with db:yield db
        finally:db.close()

    def configure(self,enabled,minutes=30,desktop=True,feishu=False,*,wechat=False,system=False,email=False,serverchan=False):
        minutes=int(minutes)
        if not 1<=minutes<=1440:raise ValueError('提醒提前量需为1–1440分钟')
        if enabled and not (desktop or feishu or wechat or system or email or serverchan):raise ValueError('请选择至少一个提醒渠道')
        with self.lock:
            self.enabled,self.minutes,self.desktop,self.feishu=bool(enabled),minutes,bool(desktop),bool(feishu)
            self.wechat,self.system,self.email,self.serverchan=map(bool,(wechat,system,email,serverchan))
            with self._db() as db:
                db.execute('INSERT OR REPLACE INTO reminder_settings VALUES (1,?,?,?,?)',(int(enabled),minutes,int(desktop),int(feishu)))
                db.execute('INSERT OR REPLACE INTO reminder_extra_settings (id,wechat,system,email,serverchan) VALUES (1,?,?,?,?)',tuple(map(int,(wechat,system,email,serverchan))))
        self.status='提醒已启用；仅在本程序运行时检查' if enabled else '提醒已关闭；不再发出新请求，已发在途请求无法撤回'

    def _channel_allowed(self,channel):
        try:return self.channel_enabled is None or bool(self.channel_enabled(channel))
        except Exception:return False

    @staticmethod
    def metadata_for(order,account):
        return dict(account=account,order_identity=hashlib.sha256((order.order_id+'|'+order.date+'|'+order.time).encode()).hexdigest(),date=order.date,time=order.time)

    def _moment(self,now=None):
        value=self.clock() if now is None else now
        if isinstance(value,(float,int)):return datetime.fromtimestamp(value,BJ)
        return value.replace(tzinfo=BJ) if value.tzinfo is None else value.astimezone(BJ)

    def local_delivery_guard(self,metadata,channel,now=None):
        """No I/O or Tk: final dispatch check against live plain config/account snapshots."""
        channel={'pushplus':'wechat','windows':'system'}.get(channel,channel)
        if not isinstance(metadata,dict):return 'terminal'
        try:
            if not all(re.fullmatch(r'[0-9a-f]{64}',str(metadata.get(k,''))) for k in ('account','order_identity')):return 'terminal'
            if not re.fullmatch(r'\d{2}:\d{2}-\d{2}:\d{2}',metadata['time']):return 'terminal'
            start=datetime.fromisoformat(metadata['date']+'T'+metadata['time'].split('-')[0]).replace(tzinfo=BJ)
            moment=self._moment(now)
        except (TypeError,ValueError,KeyError,AttributeError):return 'terminal'
        if start<=moment:return 'terminal'
        if self.closed.is_set() or not self.enabled or not getattr(self,channel,False) or not self._channel_allowed(channel):return 'disabled'
        if (start-moment).total_seconds()>self.minutes*60:return 'wait'
        try:account=self.account_provider() if self.account_provider else self._source_account
        except Exception:return 'wait'
        if not account:return 'disabled'
        return 'allow' if account==metadata['account'] else 'terminal'

    def delivery_guard(self,metadata,channel,now=None):
        """Called in a separate notification worker before EVERY real send/retry/restart.

        allow = current official matching order; wait = unavailable/incomplete evidence;
        disabled = user switch/auth missing; terminal = cancelled, started or changed account.
        """
        channel={'pushplus':'wechat','windows':'system'}.get(channel,channel)
        local=self.local_delivery_guard(metadata,channel,now)
        if local!='allow':return local
        anchor=self._moment(now);began=time.monotonic()
        try:
            # Persisted switches also protect a restarted outbox from old service preferences.
            with self._db() as db:
                row=db.execute('SELECT enabled,minutes,desktop,feishu FROM reminder_settings WHERE id=1').fetchone()
                extra=db.execute('SELECT wechat,system,email,serverchan FROM reminder_extra_settings WHERE id=1').fetchone()
            if not row or not row[0]:return 'disabled'
            flags=dict(desktop=bool(row[2]),feishu=bool(row[3]),wechat=bool(extra and extra[0]),system=bool(extra and extra[1]),email=bool(extra and extra[2]),serverchan=bool(extra and extra[3]))
            if not flags.get(channel,False):return 'disabled'
            book=self.booking_factory() if self.booking_factory else self._source_booking
            if book is None:return 'disabled'
            if book.account!=metadata['account']:return 'terminal'
            snapshot=self._official_snapshot(book)
            if not snapshot.complete:return 'wait'
            # A slow official check or an earlier channel can cross the entry-time boundary.
            current=max(anchor+timedelta(seconds=time.monotonic()-began),self._moment())
            local=self.local_delivery_guard(metadata,channel,current)
            if local!='allow':return local
            for order in snapshot.records:
                if self.metadata_for(order,book.account)!=metadata:continue
                if order.state in ('cancelled','ended') or not order.is_gym:return 'terminal'
                return 'allow' if order.state=='active' else 'wait'
            return 'terminal'
        except Exception:return 'wait'

    @staticmethod
    def _official_snapshot(booking):
        # Reminder delivery never needs terminal history and never unlocks bookings.
        from booking import Booking
        if isinstance(booking, Booking):
            return booking.fetch_orders(active_only=True)
        return booking.fetch_orders()

    def check_async(self,booking,*,now=None,hook='',secret=''):
        if self.closed.is_set() or not self.enabled or booking is None:return False
        if self.thread is not None and self.thread.is_alive():return False
        # Isolate HTTP from the booking worker and its Session/RLock.
        try:
            from booking import Booking
            if isinstance(booking,Booking):
                from reminder_context import ReadonlyOrders, ReminderSession
                sid=booking.client.session.cookies.get('PHPSESSID')
                if not sid:raise ValueError('No session')
                booking=ReadonlyOrders(ReminderSession(str(sid),str(booking.api._uid),booking.account))
        except Exception:
            self.status='提醒暂不可用：无法建立独立只读会话';return False
        self.thread=threading.Thread(target=self.check,args=(booking,),kwargs=dict(now=now,hook=hook,secret=secret),daemon=True,name='FitnessReminders')
        try:
            self.thread.start()
        except (RuntimeError,OSError):
            self.thread=None
            self.status='提醒检查暂未启动，将于下一轮重试'
            return False
        return True

    def check(self,booking,*,now=None,hook='',secret=''):
        if self.closed.is_set() or not self.enabled:return
        current=self._moment(now);check_began=time.monotonic()
        self._source_booking=booking;self._source_account=booking.account
        try:
            snapshot=self._official_snapshot(booking)
            if not snapshot.complete:
                self._desktop_valid = frozenset()
                self.status='官方分页或详情不全；本轮不提醒';return
            self._desktop_valid = frozenset((booking.account, self.metadata_for(order, booking.account)['order_identity'])
                                            for order in snapshot.records if order.state == 'active' and order.is_gym)
            for order in snapshot.records:
                if self.closed.is_set() or not self.enabled:return
                if order.state!='active' or not order.is_gym or not order.order_id:continue
                try:start=datetime.fromisoformat(order.date+'T'+order.time.split('-')[0]).replace(tzinfo=BJ)
                except (ValueError,IndexError):continue
                delta=(start-current).total_seconds()
                if not 0<delta<=self.minutes*60:continue
                identity=hashlib.sha256((order.order_id+'|'+order.date+'|'+order.time).encode()).hexdigest()
                text=f'厦大体育健身提醒\n{order.date} {order.time}\n翔安校区健身房\n请以官方记录为准。'
                for channel,enabled in (('desktop',self.desktop),('feishu',self.feishu),('wechat',self.wechat),('system',self.system),('email',self.email),('serverchan',self.serverchan)):
                    if not enabled or self.closed.is_set() or not self.enabled or not self._channel_allowed(channel):continue
                    metadata=self.metadata_for(order,booking.account)
                    with self._db() as db:
                        row=db.execute('SELECT state FROM reminders WHERE account=? AND identity=? AND channel=?',(booking.account,identity,channel)).fetchone()
                    if row:continue
                    if self.delivery_guard(metadata,channel,current+timedelta(seconds=time.monotonic()-check_began))!='allow':continue
                    if channel in ('wechat','system','email','serverchan') and self.extra_sender is None:
                        self.status='新提醒渠道尚未连接，请检查通知设置';continue
                    with self._db() as db:
                        row=db.execute('SELECT state FROM reminders WHERE account=? AND identity=? AND channel=?',(booking.account,identity,channel)).fetchone()
                        if row:continue
                        # Reserve durably before any side effect; crash/timeout remains protected.
                        db.execute('INSERT INTO reminders VALUES (?,?,?,?,?)',(booking.account,identity,channel,'reserved',current.timestamp()))
                    if self.closed.is_set() or not self.enabled or not self._channel_allowed(channel):
                        # Definitely unsent: disabling a master switch must not consume dedup.
                        with self._db() as db:db.execute('DELETE FROM reminders WHERE account=? AND identity=? AND channel=? AND state=?',(booking.account,identity,channel,'reserved'))
                        continue
                    if self.local_delivery_guard(metadata,channel,current+timedelta(seconds=time.monotonic()-check_began))!='allow':
                        with self._db() as db:db.execute('DELETE FROM reminders WHERE account=? AND identity=? AND channel=? AND state=?',(booking.account,identity,channel,'reserved'))
                        continue
                    state='accepted'
                    try:
                        if channel=='desktop':self.events.put_nowait((booking.account,text,metadata))
                        elif channel=='feishu':self.sender(hook,secret,text)
                        else:
                            event_id='fitness-reminder-'+hashlib.sha256((booking.account+'|'+identity+'|'+channel).encode()).hexdigest()
                            if self.extra_sender(channel,text,event_id,booking.account,metadata) is False:raise RuntimeError('channel not accepted')
                    except Exception:
                        state='unknown';self.status='提醒未确认接收；为防重复不会自动重发，请人工核对'
                    with self._db() as db:db.execute('UPDATE reminders SET state=? WHERE account=? AND identity=? AND channel=?',(state,booking.account,identity,channel))
                    if state=='accepted':self.status='提醒已提交；接口接收不代表用户已看到'
        except Exception:
            self._desktop_valid = frozenset()
            self.status='官方核对或提醒存储异常；未解除预约防重'

    def desktop_notice_allowed(self,metadata):
        return ((metadata.get('account'), metadata.get('order_identity')) in self._desktop_valid
                and self.local_delivery_guard(metadata, 'desktop') == 'allow')

    def desktop_events(self,account,*,structured=False):
        result=[]
        while True:
            try:owner,text,metadata=self.events.get_nowait()
            except queue.Empty:break
            if owner==account and self.desktop_notice_allowed(metadata):
                notice_id=hashlib.sha256((owner+'|'+metadata['order_identity']).encode()).hexdigest()
                result.append(dict(id=notice_id,text=text,metadata=metadata) if structured else text)
        return result

    def close(self):
        self.closed.set()
        if self.thread:self.thread.join(timeout=.2)
