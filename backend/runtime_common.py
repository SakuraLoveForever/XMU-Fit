"""Shared lifecycle for the platform desktop runtimes."""
import queue
import subprocess
import sys
import threading
from pathlib import Path
import auth

class Runtime:
    storage_key='windows-runtime'
    system_name='Windows'
    def __init__(self,root,actions=None,storage=auth,native=None,tray_factory=None,instance=None):
        self.owner_thread=threading.get_ident()
        self.root=root;self.actions=actions or {};self.storage=storage
        self.native=native;self.tray_factory=tray_factory;self.tray=None
        self.instance=instance;self.events=queue.Queue();self.active=False;self.closed=False
        self.settings=dict(auto_book_on_launch=True,close_to_tray=False,startup=False,minimized=False,prevent_sleep=False)
        self.settings.update({k:bool(v) for k,v in (storage.load(self.storage_key) or {}).items() if k in self.settings})
        self.status='后台设置已加载';self.timer=root.after(250,self.tick)
    def configure(self,**changes):
        settings=dict(self.settings);settings.update({k:bool(v) for k,v in changes.items() if k in settings})
        if settings['startup']!=self.settings['startup']:
            executable=Path(sys.executable)
            if executable.name.lower()=='python.exe' and executable.with_name('pythonw.exe').exists():executable=executable.with_name('pythonw.exe')
            command=subprocess.list2cmdline([str(executable),str(Path(__file__).with_name('app.pyw'))])
            self.native.startup(settings['startup'],command)
        self.storage.save(self.storage_key,settings);self.settings=settings
        self.set_active(self.active)
    def _tray_healthy(self):
        if not self.tray or not self.tray.available:return False
        try:return bool(self.tray.is_registered())
        except Exception:return False

    def _lose_tray(self):
        old=self.tray;self.tray=None
        if old:old.close()
        self.status='托盘失效，已恢复窗口'
        self.show()

    def enable_tray(self):
        if self.tray:
            if self._tray_healthy():return True
            self._lose_tray()
            return False  # Keep this close attempt visible; a later explicit attempt may recreate.
        self.tray=self.tray_factory(self.events.put)
        if not self.tray.start() or not self._tray_healthy():
            self._lose_tray()
            self.status='托盘创建失败，窗口保持可见';return False
        return True
    def notify(self,title,text,sound=False):
        """Explicit provider call only; callers own their user-selected channel switch."""
        if self.closed:return False
        if threading.get_ident()!=self.owner_thread:
            self.status='系统通知需交给主线程处理';return False
        if not self.enable_tray():return False
        try:accepted=bool(self.tray.notify(title,text,sound=sound))
        except Exception:accepted=False
        self.status=f'已提交 {self.system_name} 系统通知；是否显示由系统设置决定' if accepted else f'{self.system_name} 系统通知提交失败'
        return accepted

    def request_close(self):
        if self.settings['close_to_tray']:
            if self.enable_tray():self.root.withdraw();self.status='已收至托盘'
            return False  # Failure must preserve the actual App, not let App.close destroy it.
        return True
    def show(self):
        self.root.deiconify();self.root.lift()
        try:self.root.focus_force()
        except Exception:pass
    def set_active(self,active,summary=None):
        self.active=bool(active)
        try:self.native.power(self.active and self.settings['prevent_sleep'])
        except OSError:self.status='防休眠请求失败，请检查电源设置'
        if self.tray:
            if self._tray_healthy():self.tray.update(summary or ('翔安健身房 · 任务运行中' if active else '翔安健身房 · 暂无活动任务'))
            else:self._lose_tray()
    def on_launch(self):
        if self.settings['minimized'] and self.enable_tray():self.root.withdraw()
    def tick(self):
        if self.closed:return
        if self.tray and not self._tray_healthy():self._lose_tray()
        if self.instance and self.instance.poll_requested():self.show()
        while not self.events.empty():
            key=self.events.get_nowait()
            if key in ('open','tray_failed'):
                self.show()
                if key=='tray_failed':self.status='托盘失效，已恢复窗口'
            elif key in self.actions:self.actions[key]()
        if not self.closed:self.timer=self.root.after(250,self.tick)
    def close(self):
        if self.closed:return
        self.closed=True
        try:self.root.after_cancel(self.timer)
        except Exception:pass
        try:self.native.power(False)
        finally:
            if self.tray:self.tray.close()
            if self.instance:self.instance.close()
