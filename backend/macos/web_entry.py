"""Local browser view hosted by the macOS desktop controller."""
from concurrent.futures import Future, TimeoutError
from pathlib import Path
import queue
import webbrowser

ASSETS=Path(__file__).resolve().parents[1]/'desktop'/'web'

class BrowserEntry:
    def __init__(self,name,inbox,opener=webbrowser.open):
        self.inbox=inbox
        self.opener=opener
        self.server=None

    def submit(self,payload):
        if payload.get('action')=='window_close':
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
        self.opener(self.server.url)

    def poll(self):pass

    def close(self):
        if self.server:self.server.close()
        self.server=None
