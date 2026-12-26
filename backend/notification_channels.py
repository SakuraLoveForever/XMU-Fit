"""Independent PushPlus/Windows durable outbox. Feishu remains owned by the legacy app."""
from contextlib import contextmanager
from platform_support import worker_command
from datetime import date,datetime,timedelta,timezone
import hashlib
import json
import queue
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
import math
from copy import deepcopy
from notification_delivery import smtp_config, validate_smtp, email_send, serverchan_send, serverchan_url
import auth
from diagnostics import register_secrets,redact
import requests

def _mapping(value):
    return value if isinstance(value,dict) else {}

def _register_credentials(*values):
    # Draft one-character credentials must never corrupt every timestamp in logs.
    register_secrets(*(value for value in values if isinstance(value,str) and len(value)>=8))

PUSH_URL='https://www.pushplus.plus/send'
CHANNELS=('pushplus','windows','email','serverchan')
STATES={'suppressed':'提醒订单已取消、过期或未获授权，已终止','guard_wait':'提醒暂不可核对或已关闭，保留待核对','token_invalid':'Token无效（903），请在设置中修正','verification_required':'平台要求本人完成实名（905），请到PushPlus官方页面处理','pending':'类别已关闭，保留待发','accepted':'平台/系统已接收；投递与已读未核实','unknown':'送达未知，已停止自动重发','retry':'已确认可重试失败','rejected':'配置/请求被拒绝，请修正','restricted':'账号受限，已暂停该渠道'}

def pushplus_send(token,title,text):
    try:
        with requests.Session() as session:
            session.trust_env=False
            response=session.post(PUSH_URL,json=dict(token=token,title=title,content=text,channel='wechat',template='txt'),timeout=10,allow_redirects=False)
            if response.status_code!=200:return 'unknown'
            data=response.json()
        if not isinstance(data,dict):return 'unknown'
        code=data.get('code')
        if code==200:return 'accepted'
        if code==500:return 'retry'
        if code==900:return 'restricted'
        if code==903:return 'token_invalid'
        if code==905:return 'verification_required'
        if code in (302,401,403,404,600,805,888,905,903,999):return 'rejected'
        return 'unknown'
    except Exception:return 'unknown'

def _push_process():
    try:
        payload=json.loads(sys.stdin.buffer.read())
        channel=payload.get('channel','pushplus')
        expiry=payload.get('expires_at')
        if expiry is not None and time.time()>=expiry:
            sys.stdout.write('suppressed');return
        result=(email_send(payload['credentials'],payload['title'],payload['text'],expiry) if channel=='email' else serverchan_send(payload['credentials'],payload['title'],payload['text'],expiry) if channel=='serverchan' else pushplus_send(payload['token'],payload['title'],payload['text']))
        sys.stdout.write(result)
    except Exception:sys.stdout.write('unknown')

class NotificationHub:
    def __init__(self,path,storage=auth,windows_provider=None,pushplus_sender=None,clock=time.time,reminder_guard=None,reminder_local_guard=None,email_sender=None,serverchan_sender=None):
        self.path=Path(path);self.storage=storage;self.clock=clock;self.windows_provider=windows_provider;self.sender=pushplus_sender
        self.provider_senders={'email':email_sender,'serverchan':serverchan_sender}
        self._staged_expiry={}
        self.reminder_guard=reminder_guard;self.reminder_local_guard=reminder_local_guard;self._staged_reminder_meta={}
        config=_mapping(storage.load('notification-channels'))
        self.settings={k:bool(config.get(k,False)) for k in (*CHANNELS,'sound')}
        self.categories={k:{c:bool(_mapping(_mapping(config.get('categories')).get(k)).get(c,k not in ('events','preflight_failed'))) for c in CHANNELS} for k in ('booking_success','events','fitness_reminder','preflight_failed')}
        from event_notifications import KINDS
        self.event_filters={k:{c:bool(_mapping(_mapping(config.get('events')).get(k)).get(c,True)) for c in CHANNELS} for k in KINDS}
        self._generations={c:0 for c in CHANNELS};self._stage_generation={}
        self.token=config.get('token','') if isinstance(config.get('token',''),str) else '';_register_credentials(self.token)
        if not self.token:self.settings['pushplus']=False
        try:self.smtp=smtp_config(_mapping(config.get('smtp')))
        except ValueError:self.smtp=smtp_config({})
        self.sendkey=config.get('sendkey','') if isinstance(config.get('sendkey',''),str) else ''
        _register_credentials(self.smtp.get('password',''),self.sendkey)
        try:validate_smtp(self.smtp)
        except ValueError:self.settings['email']=False
        try:serverchan_url(self.sendkey)
        except ValueError:self.settings['serverchan']=False
        self.status={c:('已启用，正在读取通知队列' if self.settings[c] else '渠道关闭') for c in CHANNELS};self._last_status=dict(self.status);self._closed=threading.Event();self._lock=threading.RLock();self._enqueue_lock=threading.Lock()
        self._db_lock=threading.Lock()
        self._intake=queue.Queue(maxsize=100);self._seen=set();self._outbox_busy=False
        self._workers={};self._processes={};self._windows_requests=queue.Queue(maxsize=8);self._cancelled=set();self._available=False
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with self._write_db() as db:
                db.execute('CREATE TABLE IF NOT EXISTS channel_reminder_meta(identity TEXT PRIMARY KEY,metadata TEXT NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS channel_expiry(identity TEXT PRIMARY KEY,expires REAL NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS channel_retry_audit(identity TEXT,at REAL,previous_attempts INTEGER)')
                db.execute('CREATE TABLE IF NOT EXISTS channel_outbox(identity TEXT PRIMARY KEY,channel TEXT,account TEXT,day TEXT,kind TEXT,title TEXT,body TEXT,state TEXT,attempts INTEGER,due REAL,created REAL)')
                db.execute("UPDATE channel_outbox SET state='unknown' WHERE state='sending'")
                self._seen.update(r[0] for r in db.execute('SELECT identity FROM channel_outbox'))
            self._available=True
        except (OSError,sqlite3.Error):self.status={c:'通知存储不可用，未发送' for c in CHANNELS}
        self._outbox=threading.Thread(target=self._outbox_loop,daemon=True,name='FitnessChannelOutbox');self._outbox.start()
    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.path,timeout=2.0)
        try:
            with db:yield db
        finally:db.close()
    @contextmanager
    def _write_db(self):
        # Intake, reservation and delivery completion share one database. Keep
        # writes from exhausting SQLite's external-lock timeout. Reads and
        # provider calls stay outside this transaction lock.
        with self._db_lock:
            with self._db() as db:yield db
    def _config(self):
        return dict(self.settings, token=self.token, smtp=self.smtp, sendkey=self.sendkey,
                    categories=self.categories, events=self.event_filters)
    def public_settings(self):
        return dict(self.settings, token_configured=bool(self.token),
                        smtp={k:v for k,v in self.smtp.items() if k!='password'},
                        smtp_password_configured=bool(self.smtp.get('password')),
                        sendkey_configured=bool(self.sendkey), categories=deepcopy(self.categories),
                        events=deepcopy(self.event_filters), status=dict(self.status))
    def configure(self,*,pushplus=False,windows=False,sound=False,email=None,serverchan=None,
                  token=None,smtp=None,sendkey=None,categories=None,events=None):
        with self._lock:
            selected=self.token if token is None else str(token).strip()
            mail=self.smtp if smtp is None else smtp_config(smtp,self.smtp)
            if sendkey is not None and not isinstance(sendkey,str):raise ValueError('Server 酱 SendKey 格式错误')
            key=self.sendkey if not sendkey else sendkey.strip()
            if pushplus and not selected:raise ValueError('请在本程序填写PushPlus Token后启用微信通知')
            settings=dict(pushplus=bool(pushplus),windows=bool(windows),sound=bool(sound),
                          email=self.settings['email'] if email is None else bool(email),
                          serverchan=self.settings['serverchan'] if serverchan is None else bool(serverchan))
            if settings['email']:validate_smtp(mail)
            if settings['serverchan']:serverchan_url(key)
            def merged(raw,old):
                if raw is None:return deepcopy(old)
                if not isinstance(raw,dict):raise ValueError('通知类别格式错误')
                return {k:{c:bool(_mapping(raw.get(k)).get(c,old[k][c])) for c in CHANNELS} for k in old}
            selected_categories=merged(categories,self.categories)
            selected_events=merged(events,self.event_filters)
            changed={'pushplus':selected!=self.token,'email':mail!=self.smtp,'serverchan':key!=self.sendkey}
            for channel in CHANNELS:
                if changed.get(channel):
                    self.clear(channel)
                for identity,proc in list(self._processes.items()):
                    worker=self._workers.get(identity)
                    if worker and worker[0]==channel and not settings[channel] and proc.poll() is None:proc.kill()
            self.storage.save('notification-channels',dict(settings,token=selected,smtp=mail,sendkey=key,categories=selected_categories,events=selected_events))
            self.event_filters=selected_events;self.categories=selected_categories
            self.token=selected;self.smtp=dict(mail);self.sendkey=key;self.settings=settings
            _register_credentials(selected,mail.get('password',''),key)
            for channel in CHANNELS:
                self.status[channel]='已启用；等待通知' if settings[channel] else '渠道关闭'
                self._last_status[channel]=self.status[channel]
    def clear_token(self):
        self.configure(**dict(self.settings,pushplus=False),token='')
    def clear_credentials(self,channel):
        if channel not in ('email','serverchan'):raise ValueError('未知渠道')
        with self._lock:
            self.clear(channel)
            self.settings[channel]=False
            if channel=='email':self.smtp=dict(self.smtp,password='')
            else:self.sendkey=''
            self.storage.save('notification-channels',self._config())
            self.status[channel]=self._last_status[channel]='凭据已清除，渠道关闭'
    def _expired(self,identity):
        with self._db() as db:
            row=db.execute('SELECT expires FROM channel_expiry WHERE identity=?',(identity,)).fetchone()
        return row is not None and self.clock()>=row[0]
    def _outbox_loop(self):
        while not self._closed.is_set() or not self._intake.empty():
            try:
                task=self._intake.get(timeout=.1)
            except queue.Empty:task=None
            if task is not None:
                self._outbox_busy=True
                try:
                    with self._write_db() as db:
                        for row in task:
                            generation=self._stage_generation.pop(row[0],self._generations[row[1]])
                            if generation!=self._generations[row[1]]:row=tuple((*row[:7],'cleared',*row[8:]))
                            db.execute('INSERT OR IGNORE INTO channel_outbox VALUES (?,?,?,?,?,?,?,?,?,?,?)',row)
                            expires=self._staged_expiry.pop(row[0],None)
                            if expires is not None:db.execute('INSERT OR IGNORE INTO channel_expiry VALUES (?,?)',(row[0],expires))
                            metadata=self._staged_reminder_meta.pop(row[0],None)
                            if metadata is not None:db.execute('INSERT OR IGNORE INTO channel_reminder_meta VALUES (?,?)',(row[0],json.dumps(metadata)))
                except (OSError,sqlite3.Error):
                    for c in CHANNELS:self.status[c]='通知队列保存失败，未发送；保留本次防重'
                finally:self._outbox_busy=False;self._intake.task_done()
            self._schedule()
            self._refresh_status()
    def _refresh_status(self):
        try:
            with self._db() as db:
                rows=db.execute('SELECT channel,state,attempts,count(*) FROM channel_outbox GROUP BY channel,state,attempts').fetchall()
            for channel in CHANNELS:
                pending=sum(n for c,s,a,n in rows if c==channel and s in ('pending','retry','guard_wait') and a<5)
                unknown=sum(n for c,s,a,n in rows if c==channel and s=='unknown')
                exhausted=sum(n for c,s,a,n in rows if c==channel and s=='retry' and a>=5)
                prefix=self._last_status.get(channel,'已启用' if self.settings[channel] else '渠道关闭')
                if not self.settings[channel] and not any(x in prefix for x in ('903','905','受限','拒绝')):prefix='渠道关闭'
                self.status[channel]=prefix+f'；待发{pending} / 送达未知{unknown} / 本轮耗尽{exhausted}'
        except (OSError,sqlite3.Error):pass
    def set_reminder_guards(self,worker_guard,local_guard):
        self.reminder_guard=worker_guard;self.reminder_local_guard=local_guard
    @staticmethod
    def _clean_reminder_metadata(metadata):
        if not isinstance(metadata,dict):return None
        clean={k:metadata.get(k) for k in ('account','order_identity','date','time')}
        if any(not isinstance(clean[k],str) or not re.fullmatch(r'[a-f0-9]{64}',clean[k]) for k in ('account','order_identity')):return None
        try:
            date.fromisoformat(clean['date'])
            if not re.fullmatch(r'\d{2}:\d{2}-\d{2}:\d{2}',clean['time']):return None
            datetime.fromisoformat(clean['date']+'T'+clean['time'].split('-')[0])
        except (ValueError,TypeError):return None
        return clean
    def _reminder_check(self,metadata,channel,*,official=False):
        metadata=self._clean_reminder_metadata(metadata)
        if metadata is None:return 'suppressed'
        start=datetime.fromisoformat(metadata['date']+'T'+metadata['time'].split('-')[0]).replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
        if self.clock()>=start:return 'suppressed'
        callback=self.reminder_guard if official else self.reminder_local_guard
        if callback is None:return 'guard_wait'
        try:verdict=callback(dict(metadata),channel)
        except Exception:return 'guard_wait'
        if verdict is True or verdict=='allow':return 'allow'
        if verdict is False or verdict=='terminal':return 'suppressed'
        return 'guard_wait'
    def _allowed(self,channel,kind):
        if kind=='channel_test':return self.settings[channel]
        category=kind if kind in ('booking_success','fitness_reminder','preflight_failed') else 'events'
        return self.settings[channel] and self.categories[category][channel] and (category!='events' or self.event_filters.get(kind,{}).get(channel,False))
    def emit(self,kind,account,day,title='',text='',channels=None,event_id='',reminder_metadata=None,expires_at=None):
        # No SQLite, HTTP, DPAPI or Tk operations in this booking-thread call.
        if self._closed.is_set() or not self._available or not account:return 0
        try:day=date.fromisoformat(str(day)).isoformat()
        except (ValueError,TypeError):return 0
        category=kind if kind in ('booking_success','fitness_reminder','preflight_failed') else 'events'
        if kind=='preflight_failed':
            if type(expires_at) not in (int,float) or not math.isfinite(expires_at) or expires_at<=self.clock():return 0
        allowed=set(CHANNELS if channels is None else ({'wechat':'pushplus','system':'windows'}.get(c,c) for c in channels))
        owner=hashlib.sha256(str(account).encode()).hexdigest();rows=[];claimed=[]
        with self._enqueue_lock:
            for channel in CHANNELS:
                if channel not in allowed or not self._allowed(channel,kind):continue
                identity=hashlib.sha256((owner+'|'+day+'|'+str(kind)+'|'+channel+'|'+str(event_id)).encode()).hexdigest()
                if identity in self._seen:continue
                if len(self._seen)>=1000:
                    self.status[channel]='通知历史已达1000条上限，未新增通知；防重记录保留';self._last_status[channel]=self.status[channel]
                    continue
                self._seen.add(identity);claimed.append(identity);self._stage_generation[identity]=self._generations[channel]
                if kind=='preflight_failed':self._staged_expiry[identity]=expires_at
                if kind=='fitness_reminder':
                    metadata=self._clean_reminder_metadata(reminder_metadata)
                    if metadata is not None and metadata['date']==day:self._staged_reminder_meta[identity]=metadata
                rows.append((identity,channel,owner,day,str(kind)[:60],redact(title)[:120],redact(text)[:1500],'pending',0,self.clock(),self.clock()))
            if not rows:return 0
            try:self._intake.put_nowait(rows)
            except queue.Full:
                for c in allowed:
                    if c in self.status:self.status[c]='通知暂存队列已满，本次未入队';self._last_status[c]=self.status[c]
                self._seen.difference_update(claimed)
                for identity in claimed:
                    self._stage_generation.pop(identity,None);self._staged_reminder_meta.pop(identity,None);self._staged_expiry.pop(identity,None)
                return 0
        return len(rows)
    def test(self,channel):
        if channel not in CHANNELS or not self.settings[channel]:return False
        return bool(self.emit('channel_test','local-channel-test',date.today().isoformat(),'厦大体育通知测试','这是一条渠道测试消息，不代表预约成功。',channels=(channel,),event_id='test-'+uuid.uuid4().hex))
    def dispatch_windows(self):
        if threading.current_thread() is not threading.main_thread():return
        while True:
            try:request=self._windows_requests.get_nowait()
            except queue.Empty:break
            identity,kind,title,body,sound,done,result,deadline,metadata=request
            if kind=='preflight_failed' and self._expired(identity):
                result.append('suppressed');done.set();continue
            if self._closed.is_set() or identity in self._cancelled or not self.settings['windows'] or time.monotonic()>deadline:
                result.append('unknown');done.set();continue
            if not self._allowed('windows',kind):
                result.append('pending');done.set();continue
            if kind=='fitness_reminder':
                verdict=self._reminder_check(metadata,'windows')
                if verdict!='allow':
                    result.append(verdict);done.set();continue
            try:
                value=self.windows_provider(title,body,sound) if self.windows_provider else 'rejected'
                result.append('accepted' if value is True else 'retry' if value is False else value)
            except Exception:result.append('unknown')
            done.set()
    def tick(self):
        self.dispatch_windows()
    def _schedule(self):
        if self._closed.is_set() or not self._available:return
        try:
            with self._lock,self._write_db() as db:
                if self._closed.is_set():return
                for channel in CHANNELS:
                    if not self.settings[channel]:continue
                    active=sum(1 for c,_ in self._workers.values() if c==channel)
                    if active>=2:continue
                    # Apply the category/event gates before consuming a worker slot.
                    # Paused rows stay pending without blocking another enabled kind.
                    eligible=tuple(kind for kind in ('booking_success','fitness_reminder','preflight_failed','channel_test',*self.event_filters) if self._allowed(channel,kind) and (kind!='fitness_reminder' or (self.reminder_guard is not None and self.reminder_local_guard is not None)))
                    if not eligible:continue
                    placeholders=','.join('?' for _ in eligible)
                    rows=db.execute("SELECT identity,title,body,attempts,kind FROM channel_outbox WHERE channel=? AND state IN ('pending','retry','guard_wait') AND due<=? AND attempts<5 AND kind IN ("+placeholders+") ORDER BY created LIMIT ?",(channel,self.clock(),*eligible,2-active)).fetchall()
                    for identity,title,body,attempts,kind in rows:
                        if not self._allowed(channel,kind):continue
                        expiry=db.execute('SELECT expires FROM channel_expiry WHERE identity=?',(identity,)).fetchone()
                        if kind=='preflight_failed' and (expiry is None or self.clock()>=expiry[0]):
                            db.execute("UPDATE channel_outbox SET state='suppressed' WHERE identity=?",(identity,));continue
                        db.execute("UPDATE channel_outbox SET state='sending',attempts=attempts+1 WHERE identity=?",(identity,))
                        thread=threading.Thread(target=self._deliver,args=(identity,channel,kind,title,body,attempts+1,self.token if channel=='pushplus' else '',self.settings['sound'],self._generations[channel],deepcopy(self.smtp) if channel=='email' else self.sendkey if channel=='serverchan' else None),daemon=True,name='FitnessChannelNotice')
                        self._workers[identity]=(channel,thread)
                        # Commit reservation before any provider side effect.
                        db.commit();thread.start()
        except (OSError,sqlite3.Error,RuntimeError):pass
    def _deliver(self,identity,channel,kind,title,body,attempt,token,sound,generation=None,credentials=None):
        result='unknown';proc=None;metadata=None
        try:
            if self._closed.is_set():return
            if generation is not None and generation!=self._generations[channel]:return
            if kind=='preflight_failed' and self._expired(identity):
                result='suppressed';return
            if kind=='fitness_reminder':
                with self._db() as db:row=db.execute('SELECT m.metadata,o.account FROM channel_reminder_meta m JOIN channel_outbox o ON o.identity=m.identity WHERE m.identity=?',(identity,)).fetchone()
                metadata=json.loads(row[0]) if row else None
                if metadata and hashlib.sha256(str(metadata.get('account','')).encode()).hexdigest()!=row[1]:
                    result='suppressed';return
                verdict=self._reminder_check(metadata,channel,official=True)
                if verdict!='allow':
                    result=verdict;return
                verdict=self._reminder_check(metadata,channel)
                if verdict!='allow':
                    result=verdict;return
            if self._closed.is_set():return
            if not self._allowed(channel,kind):
                result='pending';return
            if channel=='windows':
                done=threading.Event();values=[]
                self._windows_requests.put_nowait((identity,kind,title,body,sound,done,values,time.monotonic()+5,metadata))
                if done.wait(5):result=values[0]
            elif channel in self.provider_senders and self.provider_senders[channel] is not None:
                if generation!=self._generations[channel]:
                    result='suppressed';return
                result=self.provider_senders[channel](credentials,title,body)
            elif channel=='pushplus' and self.sender is not None:
                if self._closed.is_set():return
                result=self.sender(token,title,body)
            else:
                with self._lock:
                    if self._closed.is_set():return
                    if generation is not None and generation!=self._generations[channel]:
                        result='suppressed';return
                    if not self._allowed(channel,kind):
                        result='pending';return
                    if kind=='preflight_failed' and self._expired(identity):
                        result='suppressed';return
                    if kind=='fitness_reminder':
                        verdict=self._reminder_check(metadata,channel)
                        if verdict!='allow':
                            result=verdict;return
                    proc=subprocess.Popen(worker_command('push'),cwd=str(Path(__file__).parent),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    self._processes[identity]=proc
                try:
                    with self._db() as db:expiry=db.execute('SELECT expires FROM channel_expiry WHERE identity=?',(identity,)).fetchone()
                    out,_=proc.communicate(json.dumps(dict(channel=channel,credentials=credentials,token=token,title=title,text=body,expires_at=expiry[0] if expiry else None)).encode(),timeout=24 if channel=='email' else 12)
                    result=out.decode() if proc.returncode==0 else 'unknown'
                except subprocess.TimeoutExpired:proc.kill();proc.communicate()
            if result not in STATES:result='unknown'
        except Exception:result='unknown'
        finally:
            if self._closed.is_set():result='unknown'
            if identity in self._cancelled:result='cleared'
            try:
                due=self.clock() if result=='pending' else self.clock()+60 if result=='guard_wait' else self.clock()+min(1800,60*2**(attempt-1))
                spent=attempt-1 if result in ('pending','guard_wait','suppressed') else attempt
                with self._write_db() as db:db.execute('UPDATE channel_outbox SET state=?,due=?,attempts=? WHERE identity=?',(result,due,spent,identity))
                self.status[channel]=STATES.get(result,STATES['unknown'])+('；自动次数已用尽' if result=='retry' and attempt>=5 else '')
                self._last_status[channel]=self.status[channel]
                if result in ('restricted','rejected','token_invalid','verification_required') and channel=='pushplus':
                    with self._lock:
                        self.settings[channel]=False
                        self.storage.save('notification-channels',self._config())
            except (OSError,sqlite3.Error):self.status[channel]='发送状态保存失败；保留在途防重'
            with self._lock:self._workers.pop(identity,None);self._processes.pop(identity,None)
    def retry(self,channel,allow_unknown=False):
        if channel not in CHANNELS or not self.settings[channel] or self._closed.is_set():return 0
        states=('retry','rejected','token_invalid','verification_required','unknown') if allow_unknown else ('retry','rejected','token_invalid','verification_required')
        try:
            with self._lock,self._write_db() as db:
                rows=db.execute('SELECT identity,attempts FROM channel_outbox WHERE channel=? AND state IN ('+','.join('?'*len(states))+')',(channel,*states)).fetchall()
                for identity,attempts in rows:
                    db.execute('INSERT INTO channel_retry_audit VALUES (?,?,?)',(identity,self.clock(),attempts))
                    db.execute("UPDATE channel_outbox SET state='pending',due=?,attempts=0 WHERE identity=?",(self.clock(),identity))
                count=len(rows)
            return count
        except sqlite3.Error:return 0
    def clear(self,channel):
        # Cancellation keeps identities as tombstones so an app restart cannot recreate sends.
        if channel not in CHANNELS:return
        with self._lock,self._write_db() as db:
            self._generations[channel]+=1
            rows=db.execute("SELECT identity FROM channel_outbox WHERE channel=? AND state!='accepted'",(channel,)).fetchall()
            self._cancelled.update(row[0] for row in rows)
            for (identity,) in rows:
                proc=self._processes.get(identity)
                if proc and proc.poll() is None:proc.kill()
            db.execute("UPDATE channel_outbox SET state='cleared' WHERE channel=? AND state!='accepted'",(channel,))
    def history(self,channel=None):
        try:
            with self._db() as db:
                if channel:return db.execute('SELECT channel,kind,day,state,attempts FROM channel_outbox WHERE channel=? ORDER BY created DESC LIMIT 100',(channel,)).fetchall()
                return db.execute('SELECT channel,kind,day,state,attempts FROM channel_outbox ORDER BY created DESC LIMIT 100').fetchall()
        except sqlite3.Error:return []
    def close(self):
        self._closed.set()
        while not self._windows_requests.empty():
            try:
                _,_,_,_,_,done,values,_,_=self._windows_requests.get_nowait();values.append('unknown');done.set()
            except queue.Empty:break
        with self._lock:
            workers=[thread for _,thread in self._workers.values()]
            for proc in self._processes.values():
                if proc.poll() is None:
                    try:proc.kill()
                    except OSError:pass
        if self._outbox is not threading.current_thread():self._outbox.join(timeout=1)
        for thread in workers:
            if thread is not threading.current_thread():thread.join(timeout=2)
