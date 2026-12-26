"""非关键后台统计；有界队列，任何存储故障不阻塞预约。"""
import queue
import sqlite3
import threading
import time
import json
import os
from pathlib import Path
from datetime import datetime, timezone, timedelta

BJ=timezone(timedelta(hours=8))

class StatisticsStore:
    def __init__(self,path,retention_days=30,max_gap=60):
        self.path=Path(path);self.retention_days=max(1,min(365,int(retention_days)));self.max_gap=max(1,float(max_gap))
        self.settings_path=self.path.with_suffix('.settings.json')
        try:self.retention_days=max(1,min(365,int(json.loads(self.settings_path.read_text(encoding='utf-8'))['retention_days'])))
        except (OSError,ValueError,KeyError,TypeError):pass
        self.queue=queue.Queue(maxsize=64);self.error='';self.closed=False;self.ready=threading.Event()
        self.started=time.monotonic();self.thread=threading.Thread(target=self._run,daemon=True,name='FitnessStatistics');self.thread.start()

    def _put(self,item):
        if self.closed:return
        try:self.queue.put_nowait(item)
        except queue.Full:self.error='统计队列已满，跳过样本（不影响预约）'

    def record(self,slots,account='',venue='16',at=None):
        self._put(('slots',time.time() if at is None else at,str(account),str(venue),[(s.date,s.time,s.remaining,getattr(s,'occupation','unknown')) for s in slots]))

    def task(self,account,day,state,mode='monitor',wait_seconds=None,at=None,*,submission=''):
        if state not in ('waiting','success','failed','unknown','stopped'):raise ValueError('invalid task state')
        self._put(('task',str(account),str(day),state,mode,wait_seconds,time.time() if at is None else at,str(submission)))

    def telemetry(self,event_id,account,*,captcha_ok=None,response_ms=None,at=None):
        self._put(('telemetry',str(event_id),str(account),None if captcha_ok is None else int(bool(captcha_ok)),response_ms,time.time() if at is None else at))

    def pending(self, account, day, state_path, mode='monitor'):
        """Queue a read-only ledger projection without doing database work on Tk."""
        self._put(('pending', str(account), str(day), str(state_path), str(mode), time.time()))

    @staticmethod
    def _pending_rows(path, account, day):
        # mode=ro cannot create a missing ledger or change booking protection.
        ledger = sqlite3.connect(Path(path).absolute().as_uri() + '?mode=ro', uri=True, timeout=.05)
        try:
            tables = {r[0] for r in ledger.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            rows = []
            if 'order_slots' in tables:
                rows.extend(ledger.execute("SELECT stadium,venue,area_id,slot_time FROM order_slots WHERE account=? AND day=? AND state='unknown'", (account, day)))
            if {'orders', 'order_meta'} <= tables:
                legacy = "SELECT '16','14',m.area_id,m.slot_time FROM orders o JOIN order_meta m ON o.account=m.account AND o.day=m.day WHERE o.account=? AND o.day=? AND o.state='unknown'"
                if 'order_legacy_resolved' in tables:
                    legacy += " AND NOT EXISTS (SELECT 1 FROM order_legacy_resolved r WHERE r.account=o.account AND r.day=o.day AND r.slot_time=m.slot_time AND r.area_id=m.area_id AND COALESCE(r.order_id,'')=COALESCE(m.order_id,''))"
                rows.extend(ledger.execute(legacy, (account, day)))
            return rows
        finally:
            ledger.close()

    def _run(self):
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            db=sqlite3.connect(self.path)
            db.executescript('''CREATE TABLE IF NOT EXISTS availability_v2(account TEXT,venue TEXT,day TEXT,slot TEXT,first_at REAL,last_at REAL,remaining INTEGER,occupation TEXT,samples INTEGER,appearance TEXT);
            CREATE INDEX IF NOT EXISTS availability_lookup ON availability_v2(account,venue,day,slot,last_at);
            CREATE TABLE IF NOT EXISTS tasks_v2(account TEXT,day TEXT,state TEXT,mode TEXT,wait REAL,updated REAL,PRIMARY KEY(account,day));
            CREATE TABLE IF NOT EXISTS task_submissions(account TEXT,day TEXT,identity TEXT,state TEXT,mode TEXT,wait REAL,updated REAL,PRIMARY KEY(account,day,identity));
            CREATE TABLE IF NOT EXISTS telemetry_v2(id TEXT PRIMARY KEY,account TEXT,captcha_ok INTEGER,response_ms REAL,at REAL);''')
            db.commit()
        except (OSError,sqlite3.Error):
            db=None;self.error='统计存储不可用（不影响预约）'
        self.ready.set()
        try:
            while True:
                try:item=self.queue.get(timeout=.25)
                except queue.Empty:
                    if self.closed:return
                    continue
                try:
                    if item is None:return
                    if db is None:continue
                    if item[0]=='slots':
                        _,at,account,venue,rows=item
                        for day,slot,remaining,occupation in rows:
                            previous=db.execute('SELECT rowid,last_at,remaining,occupation FROM availability_v2 WHERE account=? AND venue=? AND day=? AND slot=? ORDER BY last_at DESC LIMIT 1',(account,venue,day,slot)).fetchone()
                            contiguous=previous and 0<=at-previous[1]<=self.max_gap
                            if contiguous and (remaining,occupation)==previous[2:]:
                                db.execute('UPDATE availability_v2 SET last_at=?,samples=samples+1 WHERE rowid=?',(at,previous[0]))
                            else:
                                appearance=('first_observation' if not previous else ('after_gap_unknown' if not contiguous else ('reappeared' if remaining>0 and previous[2]<=0 else 'changed')))
                                db.execute('INSERT INTO availability_v2 VALUES (?,?,?,?,?,?,?,?,?,?)',(account,venue,day,slot,at,at,remaining,occupation,1,appearance))
                        self._purge(db,at)
                    elif item[0]=='pending':
                        _,account,day,path,mode,at=item
                        try:pending_rows=self._pending_rows(path,account,day)
                        except (OSError, ValueError, sqlite3.Error):pending_rows=[]
                        for stadium,venue,area,slot in pending_rows:
                            fields = (stadium,venue,area,slot)
                            if not all(isinstance(v,(str,int)) and str(v) for v in fields):continue
                            identity=json.dumps([str(v) for v in fields],separators=(',',':'))
                            db.execute('INSERT OR REPLACE INTO task_submissions VALUES (?,?,?,?,?,?,?)',(account,day,identity,'unknown',mode,None,at))
                    elif item[0]=='task':
                        _,account,day,state,mode,wait,at,submission=item
                        # Reopening a task cannot resolve a pending submission. Official
                        # confirmation can promote it, and a success is never downgraded.
                        if submission:
                            old=db.execute('SELECT state FROM task_submissions WHERE account=? AND day=? AND identity=?',(account,day,submission)).fetchone()
                            if not old or old[0] not in ('success','unknown') or state in ('success','unknown'):
                                db.execute('INSERT OR REPLACE INTO task_submissions VALUES (?,?,?,?,?,?,?)',(account,day,submission,state,mode,wait,at))
                            # Keep the day's confirmed history when the same slot is
                            # cancelled and a later, separately permitted attempt is unknown.
                            if state=='success':
                                db.execute('INSERT OR REPLACE INTO tasks_v2 VALUES (?,?,?,?,?,?)',(account,day,state,mode,wait,at))
                        else:
                            scoped=db.execute('SELECT 1 FROM task_submissions WHERE account=? AND day=? LIMIT 1',(account,day)).fetchone()
                            old=db.execute('SELECT state FROM tasks_v2 WHERE account=? AND day=?',(account,day)).fetchone()
                            # Broad lock summaries must not create a second, unresolvable
                            # unknown after a precise submission has already been recorded.
                            if not (state=='unknown' and scoped) and (not old or old[0] not in ('success','unknown') or state=='success'):
                                db.execute('INSERT OR REPLACE INTO tasks_v2 VALUES (?,?,?,?,?,?)',(account,day,state,mode,wait,at))
                    elif item[0]=='telemetry':
                        db.execute('INSERT OR IGNORE INTO telemetry_v2 VALUES (?,?,?,?,?)',item[1:])
                    elif item[0]=='clear':
                        for table in ('availability_v2','tasks_v2','task_submissions','telemetry_v2'):db.execute('DELETE FROM '+table)
                    db.commit()
                except (OSError,sqlite3.Error):
                    if db:db.rollback()
                    self.error='统计写入失败（不影响预约）'
                finally:self.queue.task_done()
        finally:
            if db:db.close()

    def _purge(self,db,now):
        cutoff=now-self.retention_days*86400
        db.execute('DELETE FROM availability_v2 WHERE last_at<?',(cutoff,))
        db.execute('DELETE FROM tasks_v2 WHERE updated<?',(cutoff,))
        db.execute('DELETE FROM task_submissions WHERE updated<?',(cutoff,))
        db.execute('DELETE FROM telemetry_v2 WHERE at<?',(cutoff,))

    def _read(self,sql,params=()):
        if not self.ready.is_set() or not self.path.exists():return []
        try:
            db=sqlite3.connect(self.path,timeout=.2)
            try:return db.execute(sql,params).fetchall()
            finally:db.close()
        except sqlite3.Error:
            self.error='统计读取失败（不影响预约）';return []

    def summary(self,days=7,account='',now=None):
        now=time.time() if now is None else now
        return self._read('SELECT day,slot,COUNT(*),MAX(remaining),MAX(last_at) FROM availability_v2 WHERE account=? AND last_at>=? GROUP BY venue,day,slot ORDER BY day DESC,slot',(account,now-days*86400))

    def details(self,days=7,account='',now=None,*,venue=None):
        now=time.time() if now is None else now
        sql='SELECT venue,day,slot,first_at,last_at,remaining,occupation,samples,appearance FROM availability_v2 WHERE account=? AND last_at>=?'
        params=(account,now-days*86400)
        if venue is not None:
            sql+=' AND venue=?'
            params+=(venue,)
        rows=self._read(sql+' ORDER BY first_at',params)
        appearances={};latest=None
        for venue,day,slot,first,last,remaining,occupation,count,appearance in rows:
            if remaining>0:
                latest=max(latest or last,last)
                if first>=now-days*86400 and appearance in ('first_observation','reappeared','after_gap_unknown'):
                    dt=datetime.fromtimestamp(first,BJ);key=(dt.isoweekday(),dt.hour)
                    appearances[key]=appearances.get(key,0)+1
        legacy=self._read('SELECT day,state,mode,wait FROM tasks_v2 WHERE account=? AND updated>=?',(account,now-days*86400))
        scoped=self._read('SELECT day,state,mode,wait FROM task_submissions WHERE account=? AND updated>=?',(account,now-days*86400))
        by_day={}
        for day,state,mode,wait in legacy+scoped:
            by_day.setdefault(day,[]).append((state,mode,wait))
        tasks=[]
        for records in by_day.values():
            successes=[r for r in records if r[0]=='success']
            tasks.append(successes[0] if successes else records[0])
        done=sum(any(r[0]=='success' for r in records) for records in by_day.values())
        # A day may have a confirmed booking and another unresolved submission.
        # Only the matching submission's confirmation replaces its unknown row.
        pending_days={day for day,state,_,_ in scoped if state=='unknown'}
        unknown=sum(state=='unknown' for _,state,_,_ in scoped)+sum(state=='unknown' and day not in pending_days for day,state,_,_ in legacy)
        telemetry=self._read('SELECT captcha_ok,response_ms FROM telemetry_v2 WHERE account=? AND at>=?',(account,now-days*86400))
        captcha=[r[0] for r in telemetry if r[0] is not None];response=[r[1] for r in telemetry if r[1] is not None]
        waits=[r[2] for r in tasks if r[0]=='success' and r[2] is not None]
        return dict(rows=rows,appearances=appearances,latest_available=latest,observed_available_seconds=sum(max(0,r[4]-max(r[3],now-days*86400)) for r in rows if r[5]>0),
            gaps=sum(r[8]=='after_gap_unknown' for r in rows),targets=len(tasks),confirmed=done,unknown=unknown,success_rate=done/len(tasks) if tasks else None,
            scheduled_success=sum(r[0]=='success' and r[1]=='scheduled' for r in tasks),monitor_success=sum(r[0]=='success' and r[1]=='monitor' for r in tasks),
            captcha_rate=sum(captcha)/len(captcha) if captcha else None,captcha_samples=len(captcha),response_ms=sum(response)/len(response) if response else None,
            wait_seconds=sum(waits)/len(waits) if waits else None,uptime_seconds=time.monotonic()-self.started,error=self.error)

    def set_retention(self,days):
        days=int(days)
        if not 1<=days<=365:raise ValueError()
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=self.settings_path.with_suffix('.tmp')
        temp.write_text(json.dumps({'retention_days':days}),encoding='utf-8')
        os.replace(temp,self.settings_path)
        self.retention_days=days

    def clear(self):self._put(('clear',))
    def close(self):
        self.closed=True
        try:self.queue.put_nowait(None)
        except queue.Full:pass
        self.thread.join(timeout=.5)
