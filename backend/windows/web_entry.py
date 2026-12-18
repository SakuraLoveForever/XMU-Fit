"""Opt-in browser entry for the existing Windows controller."""
from concurrent.futures import Future, TimeoutError
import os
from pathlib import Path
import queue
import subprocess
import time

import win32api
import win32event

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "desktop" / "web"


def activate(name):
    signal = win32event.CreateEvent(None, False, False, name + ".browser")
    try:
        if win32api.GetLastError() == 183:
            win32event.SetEvent(signal)
            return True
        return False
    finally:
        win32api.CloseHandle(signal)


class BrowserEntry:
    def __init__(self, name, inbox, opener=os.startfile):
        self.signal = win32event.CreateEvent(None, False, False, name + ".browser")
        self.inbox = inbox
        self.opener = opener
        self.server = None

    def submit(self, payload):
        if payload.get('action') == 'window_close':
            raise ValueError("窗口操作仅适用于桌面版")
        reply = Future()
        try:
            self.inbox.put_nowait((payload, reply))
            return reply.result(timeout=120)
        except (TimeoutError, queue.Full):
            reply.cancel()
            raise ValueError("操作超时，请先核对当前状态") from None

    def open(self):
        if self.server is None:
            from local_web import LocalWeb
            self.server = LocalWeb(ASSETS, self.submit)
        self.opener(self.server.url)

    def poll(self):
        if win32event.WaitForSingleObject(self.signal, 0) == 0:
            self.open()

    def close(self):
        if self.signal is not None:
            win32api.CloseHandle(self.signal)
            self.signal = None
        if self.server:
            self.server.close()
            self.server = None


def launch():
    from windows.runtime import SingleInstance
    name = SingleInstance().name
    gate = win32event.CreateMutex(None, False, name + ".browser-launch")
    try:
        if win32api.GetLastError() == 183 or activate(name):
            return
        # Wait for a desktop launch already in progress, without waking its window.
        import win32con
        try:
            existing = win32event.OpenMutex(win32con.SYNCHRONIZE, False, name)
        except win32api.error as exc:
            if exc.winerror != 2:
                raise
            exe = (ROOT.parent if ROOT.name == "runtime" else ROOT / "release" / "Windows") / "Fitness.exe"
            subprocess.Popen([str(exe)], cwd=ROOT, env=dict(os.environ, FITNESS_OPEN_BROWSER="1"))
            return
        win32api.CloseHandle(existing)
        for _ in range(60):
            if activate(name):
                return
            time.sleep(.1)
        win32api.MessageBox(0, "当前后台未响应网页请求，请从托盘退出旧版后再试。", "厦大体育预约", 48)
    finally:
        win32api.CloseHandle(gate)


if __name__ == "__main__":
    try:
        launch()
    except Exception:
        win32api.MessageBox(0, "请检查本地网页版和桌面程序是否完整。", "厦大体育预约", 16)
