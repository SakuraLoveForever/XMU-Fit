"""可选异常飞书提醒：持久防重，独立有界发送，接口接收不等于已读。"""
from platform_support import worker_command
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, date
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time

BJ=timezone(timedelta(hours=8))
KINDS={
    'preflight_failed':'开抢前检查失败，请及时处理',
    'login_expired':'登录失效，请重新扫码认证',
    'result_unknown':'预约结果未知，请到官方记录核对',
    'booking_failed':'预约未成功，请查看程序状态',
    'missed_plan':'已错过预约计划',
    'task_stopped':'预约任务已停止',
    'network_down':'学校服务持续网络异常',
    'network_recovered':'学校服务连接已恢复',
}
MAX_RECORDS=1000

def _process_main():
    """秘密仅经stdin内存管道交接，不使用命令行、日志或临时文件。"""
    try:
        from reminders import send_feishu
        payload=json.loads(sys.stdin.buffer.read())
        deadline=payload.get('expires_at')
        if deadline is not None and (type(deadline) not in (int,float)
                or not math.isfinite(deadline) or time.time()>=deadline):
            sys.stdout.write('expired')
            return
        send_feishu(payload['hook'],payload['secret'],payload['text'])
        sys.stdout.write('accepted')
    except Exception:
        sys.stdout.write('unknown')

class EventNotifier:
    def __init__(self,path,sender=None,clock=time.time,max_workers=7):
        self.path=Path(path);self.sender=sender;self.clock=clock
        self.settings={kind:False for kind in KINDS};self.status='异常事件通知默认关闭'
        self._lock=threading.RLock();self._closed=threading.Event()
        self._capacity=threading.BoundedSemaphore(max(2,min(7,int(max_workers))))
        self._workers={};self._processes={};self._worker_kinds={};self._available=False;self.enabled=True
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with self._db() as db:
                db.execute('CREATE TABLE IF NOT EXISTS event_settings(kind TEXT PRIMARY KEY,enabled INTEGER NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS event_notifications(identity TEXT PRIMARY KEY,kind TEXT,account TEXT,day TEXT,created REAL,state TEXT)')
                for kind,enabled in db.execute('SELECT kind,enabled FROM event_settings'):
                    if kind in self.settings:self.settings[kind]=bool(enabled)
                db.execute("UPDATE event_notifications SET state='unknown' WHERE state='reserved'")
            self._available=True
            if any(self.settings.values()):self.status='已启用选定异常事件；未确认送达不自动重发'
        except (OSError,sqlite3.Error):self.status='异常通知存储不可用，未发送；预约流程不受影响'

    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.path,timeout=.1)
        try:
            with db:yield db
        finally:db.close()

    def configure(self,**settings):
        if not self._available:raise OSError('异常通知存储不可用')
        with self._lock:
            new=dict(self.settings);new.update({key:bool(value) for key,value in settings.items() if key in KINDS})
            with self._db() as db:
                for kind,enabled in new.items():db.execute('INSERT OR REPLACE INTO event_settings VALUES (?,?)',(kind,int(enabled)))
            # Commit before exposing the new switches or waking a killed
            # worker, whose final state uses a separate database connection.
            self.settings=new
            for identity,proc in self._processes.items():
                if not new.get(self._worker_kinds.get(identity,''),False) and proc.poll() is None:
                    try:proc.kill()
                    except OSError:pass
        self.status='选定异常通知已启用；每账号/目标日/事件最多一条' if any(new.values()) else '异常事件通知已关闭'

    def set_enabled(self,enabled):
        self.enabled=bool(enabled)
        if not self.enabled:
            with self._lock:
                for proc in self._processes.values():
                    if proc.poll() is None:
                        try:proc.kill()
                        except OSError:pass
    def emit(self,kind,account,day='',hook='',secret='',*,event_id='',text=None,expires_at=None):
        if not self.enabled or kind not in KINDS or not self._available or self._closed.is_set() or not self.settings[kind]:return False
        if not account:return False
        if expires_at is not None and (not isinstance(expires_at,(int,float)) or not self.clock()<expires_at):return False
        try:
            target=date.fromisoformat(str(day)).isoformat() if day else datetime.fromtimestamp(self.clock(),BJ).date().isoformat()
        except (ValueError,TypeError,OverflowError):
            self.status='异常事件日期无效，未发送';return False
        owner=hashlib.sha256(str(account).encode()).hexdigest()
        identity=hashlib.sha256((kind+'|'+owner+'|'+target+('|' + str(event_id) if event_id else '')).encode()).hexdigest()
        if not self._capacity.acquire(False):
            self.status='异常通知发送数量已达上限，未新增发送';return False
        handed=False;created=False
        try:
            with self._lock:
                if not self.enabled or self._closed.is_set() or not self.settings[kind]:return False
                with self._db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if db.execute('SELECT 1 FROM event_notifications WHERE identity=?',(identity,)).fetchone():return False
                    if db.execute('SELECT count(*) FROM event_notifications').fetchone()[0]>=MAX_RECORDS:
                        self.status='异常事件历史已达上限，停止新增提醒以保持防重';return False
                    db.execute('INSERT INTO event_notifications VALUES (?,?,?,?,?,?)',(identity,kind,owner,target,self.clock(),'reserved'))
                text=text if kind=='preflight_failed' and isinstance(text,str) else '厦大体育预约状态提醒\n'+KINDS[kind]+'\n目标日期：'+target+'\n请以学校官方记录为准。'
                thread=threading.Thread(target=self._deliver,args=(identity,kind,hook,secret,text,expires_at),daemon=True,name='FitnessEventNotice')
                created=True
                self._workers[identity]=thread
                self._worker_kinds[identity]=kind
                self.status='异常通知待接口确认；用户是否已看到未知'
                thread.start()
                handed=True
                # worker now owns the capacity slot
                return True
        except (OSError,sqlite3.Error,RuntimeError):
            self.status='异常通知未确认提交，已保留防重记录（如已写入）';return False
        finally:
            if not handed:
                if created:
                    with self._lock:
                        self._workers.pop(identity,None);self._worker_kinds.pop(identity,None)
                self._capacity.release()

    def _deliver(self,identity,kind,hook,secret,text,expires_at=None):
        state='unknown';proc=None
        try:
            with self._lock:
                if not self.enabled or self._closed.is_set() or not self.settings[kind]:return
            if expires_at is not None and self.clock()>=expires_at:
                state='expired';return
            if self.sender is not None:
                self.sender(hook,secret,text)
                state='accepted'
            else:
                command=worker_command('event')
                with self._lock:
                    if not self.enabled or self._closed.is_set() or not self.settings[kind]:return
                    if expires_at is not None and self.clock()>=expires_at:
                        state='expired';return
                    proc=subprocess.Popen(command,cwd=str(Path(__file__).parent),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                          creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    self._processes[identity]=proc
                payload=json.dumps(dict(hook=hook,secret=secret,text=text,expires_at=expires_at)).encode('utf-8')
                try:
                    out,_=proc.communicate(payload,timeout=12)
                    if proc.returncode==0 and out in (b'accepted',b'expired'):
                        state=out.decode('ascii')
                except subprocess.TimeoutExpired:
                    proc.kill();proc.communicate()
        except Exception:
            state='unknown'
        finally:
            if self._closed.is_set():state='unknown'
            try:
                with self._db() as db:db.execute('UPDATE event_notifications SET state=? WHERE identity=?',(state,identity))
                self.status=('预检提醒已过期，未发送' if state=='expired' else '接口已确认接收异常提醒；不代表用户已看到' if state=='accepted' else '异常提醒送达未知；不会自动重发，请人工核对')
            except (OSError,sqlite3.Error):self.status='异常提醒状态保存失败，仍保留已提交防重记录'
            with self._lock:
                self._workers.pop(identity,None);self._processes.pop(identity,None);self._worker_kinds.pop(identity,None)
            self._capacity.release()

    def history(self):
        if not self._available:return []
        try:
            with self._db() as db:return db.execute('SELECT kind,day,state FROM event_notifications ORDER BY created DESC LIMIT 100').fetchall()
        except sqlite3.Error:return []

    def close(self):
        self._closed.set()
        with self._lock:
            workers=list(self._workers.values())
            for proc in self._processes.values():
                if proc.poll() is None:
                    try:proc.kill()
                    except OSError:pass
        for worker in workers:
            if worker is not threading.current_thread():worker.join(timeout=2)
