"""Local browser view hosted by the macOS desktop controller."""
from concurrent.futures import Future, TimeoutError
from pathlib import Path
import queue
import sys
import webbrowser
from macos.runtime import _instance_path, STARTED_NS, web_test_directory

ASSETS=(Path(sys._MEIPASS) if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2])/'desktop'/'web'

class BrowserEntry:
    def __init__(self,name,inbox,opener=webbrowser.open):
        self.inbox=inbox
        self.opener=opener
        self.server=None
        self.signal=_instance_path(name).with_suffix('.browser')
        self.stamp=STARTED_NS

    def submit(self,payload):
        if payload.get('action') in ('window_close','app_activate','app_exit'):
            raise ValueError('窗口操作仅适用于桌面版')
        reply=Future()
        try:
            self.inbox.put_nowait((payload,reply))
            return reply.result(timeout=120)
        except (TimeoutError,queue.Full):
            reply.cancel()
            raise ValueError('操作超时，请先核对当前状态') from None

    def open(self):
        if self.server is None:
            from local_web import LocalWeb
            self.server=LocalWeb(ASSETS,self.submit)
        directory=web_test_directory()
        if directory:
            with (directory/'opens.txt').open('a', encoding='utf-8') as stream:
                stream.write(self.server.url+'\n')
        elif self.opener(self.server.url) is False:
            raise ValueError('无法打开默认浏览器')

    def poll(self):
        try:
            stamp=int(self.signal.read_text(encoding='ascii'))
        except (OSError, ValueError):
            return
        if stamp > self.stamp:
            self.stamp=stamp
            self.open()

    def close(self):
        if self.server:self.server.close()
        self.server=None
