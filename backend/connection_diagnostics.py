"""用户主动发起的学校DNS/TCP连通性探测；不是微信流量或代理抓包。"""
from collections import deque
from dataclasses import dataclass, asdict
import json
import math
import queue
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog

SCHOOL_HOSTS = ('ids.xmu.edu.cn', 'xdty.xmu.edu.cn')
STATES = {'connected', 'dns_error', 'timeout', 'connection_error', 'unknown'}

@dataclass(frozen=True)
class ConnectionEvent:
    timestamp: float
    host: str
    elapsed_ms: float
    state: str
    attribution: str = '本程序主动探测（非微信流量）'

class ConnectionDiagnostics:
    def __init__(self, *, clock=time.time, probe=None, limit=100, interval=10):
        self.clock, self.interval = clock, max(10, interval)
        self.records = deque(maxlen=max(1, min(limit, 100)))
        self.events = queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        self._proc = None
        self._socket = None
        self._lock = threading.Lock()
        self.probe = probe or self._probe
        self.deadline = None

    @property
    def running(self):
        return bool(self._thread and self._thread.is_alive())

    def add(self, event):
        # 丢弃URL、任意payload、异常文本；仅接受严格枚举和固定学校主机。
        if not isinstance(event, ConnectionEvent) or event.host not in SCHOOL_HOSTS:
            return False
        if event.state not in STATES or not isinstance(event.timestamp, (float, int)):
            return False
        if not math.isfinite(float(event.timestamp)) or not math.isfinite(float(event.elapsed_ms)):
            return False
        clean = ConnectionEvent(float(event.timestamp), event.host,
                                max(0, min(float(event.elapsed_ms), 120000)), event.state)
        self.records.append(clean)
        self.events.put(clean)
        return True

    def _probe(self, host):
        began = time.perf_counter()
        state = 'unknown'
        try:
            # 将可能不可取消的系统DNS解析隔离到有超时、可终止的短命子进程。
            cmd = [sys.executable, '-c', 'import socket,sys,json; print(json.dumps(socket.getaddrinfo(sys.argv[1],443,type=socket.SOCK_STREAM)[0][4][0]))', host]
            with self._lock:
                if self._stop.is_set():
                    return None
                self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                proc = self._proc
            try:
                output, _ = proc.communicate(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.communicate()
                return ConnectionEvent(self.clock(), host, (time.perf_counter()-began)*1000, 'timeout')
            if proc.returncode:
                state = 'dns_error'
            elif not self._stop.is_set():
                ip = json.loads(output)
                family = socket.AF_INET6 if ':' in ip else socket.AF_INET
                sock = socket.socket(family, socket.SOCK_STREAM)
                with self._lock:
                    self._socket = sock
                with sock:
                    sock.settimeout(3)
                    sock.connect((ip, 443))
                state = 'connected'
        except (TimeoutError, socket.timeout):
            state = 'timeout'
        except Exception:
            state = 'connection_error'
        finally:
            with self._lock:
                self._proc = self._socket = None
        return ConnectionEvent(self.clock(), host, (time.perf_counter()-began)*1000, state)

    def start(self, duration=60):
        duration = float(duration)
        if not 1 <= duration <= 120:
            raise ValueError('诊断时长应为1到120秒')
        if self.running:
            return False
        self._stop = threading.Event()
        stop_event = self._stop
        self.deadline = self.clock() + duration
        self._thread = threading.Thread(target=self._run, daemon=True, name='fitness-connection-diagnostic')
        self._thread.start()
        def timeout_stop():
            if not stop_event.wait(duration) and self._stop is stop_event:
                self.stop()
        threading.Thread(target=timeout_stop, daemon=True, name='fitness-diagnostic-timeout').start()
        return True

    def _run(self):
        try:
            while not self._stop.is_set() and self.clock() < self.deadline:
                for host in SCHOOL_HOSTS:
                    if self._stop.is_set() or self.clock() >= self.deadline:
                        break
                    event = self.probe(host)
                    if not self._stop.is_set() and event is not None:
                        self.add(event)
                self._stop.wait(min(self.interval, max(0, self.deadline-self.clock())))
        finally:
            self._stop.set()

    def stop(self):
        self._stop.set()
        with self._lock:
            if self._proc and self._proc.poll() is None:
                self._proc.kill()
            if self._socket:
                self._socket.close()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)

    def clear(self):
        self.records.clear()
        while not self.events.empty():
            self.events.get_nowait()

    def export(self, path):
        with open(path, 'w', encoding='utf-8') as f:
            json.dump([asdict(x) for x in self.records], f, ensure_ascii=False, indent=2, allow_nan=False)

class DiagnosticsWindow(tk.Toplevel):
    def __init__(self, parent, engine=None):
        super().__init__(parent)
        self.engine = engine or ConnectionDiagnostics()
        self.scheduler = parent.winfo_toplevel()
        self.title('学校连接诊断 · 主动探测')
        self.geometry('640x420'); self.minsize(440, 300)
        ttk.Label(self, text='仅探测学校DNS/TCP；不读取或解密微信流量，不导入登录态。', wraplength=420).pack(padx=12,pady=8)
        row = ttk.Frame(self); row.pack(fill='x',padx=12)
        ttk.Button(row, text='开始（60秒）',command=self.start).pack(side='left')
        ttk.Button(row, text='停止',command=self.engine.stop).pack(side='left')
        ttk.Button(row, text='清空',command=self.clear).pack(side='left')
        ttk.Button(row, text='脱敏导出',command=self.export).pack(side='left')
        self.state = ttk.Label(self,text='未启动'); self.state.pack(anchor='w',padx=12,pady=6)
        box=ttk.Frame(self);box.pack(fill='both',expand=True,padx=12,pady=8)
        self.tree=ttk.Treeview(box,columns=('time','host','ms','state'),show='headings')
        for key,label,width in [('time','时间',90),('host','学校域名',180),('ms','耗时毫秒',80),('state','连接状态',110)]:
            self.tree.heading(key,text=label);self.tree.column(key,width=width,minwidth=60)
        scroll=ttk.Scrollbar(box,orient='vertical',command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set);self.tree.pack(side='left',fill='both',expand=True);scroll.pack(side='right',fill='y')
        self.protocol('WM_DELETE_WINDOW',self.close)
        self._timer=self.scheduler.after(200,self.tick)
        self.bind('<Escape>',lambda e:self.close())

    def start(self):
        self.engine.start()
    def clear(self):
        self.engine.clear();self.tree.delete(*self.tree.get_children())
    def export(self):
        path=filedialog.asksaveasfilename(parent=self,defaultextension='.json',filetypes=[('JSON','*.json')])
        if path:
            try:self.engine.export(path);self.state.config(text='已导出主动连接诊断')
            except OSError:self.state.config(text='无法写入所选文件')
    def tick(self):
        while not self.engine.events.empty():
            e=self.engine.events.get_nowait()
            self.tree.insert('','end',values=(time.strftime('%H:%M:%S',time.localtime(e.timestamp)),e.host,f'{e.elapsed_ms:.1f}',e.state))
        rows=self.tree.get_children()
        for row in rows[:-100]:self.tree.delete(row)
        self.state.config(text='正在探测（自动超时）' if self.engine.running else '已停止 / 未启动')
        self._timer=self.scheduler.after(200,self.tick)
    def close(self):
        try:self.scheduler.after_cancel(self._timer)
        except tk.TclError:pass
        self.engine.stop();self.destroy()
