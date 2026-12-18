"""Windows原生单实例、托盘、电源和自愿开机项；无模拟点击和常驻外部服务。"""
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import winreg
import win32api
import win32con
import win32event
import win32gui
import win32process
import auth

RUN_KEY=r'Software\Microsoft\Windows\CurrentVersion\Run'
RUN_NAME='FitnessXiangAn'

# WinDLL releases the GIL while Windows runs the modal menu message loop.
# Keep pointer-sized handles explicit on 64-bit Windows.
_user32=ctypes.WinDLL('user32',use_last_error=True)
_track_popup_menu=_user32.TrackPopupMenuEx
_track_popup_menu.argtypes=[wintypes.HMENU,wintypes.UINT,ctypes.c_int,ctypes.c_int,wintypes.HWND,ctypes.c_void_p]
_track_popup_menu.restype=wintypes.UINT
_end_menu=_user32.EndMenu
_end_menu.argtypes=[]
_end_menu.restype=wintypes.BOOL

class TrayIdentifier(ctypes.Structure):
    _fields_=[('cbSize',wintypes.DWORD),('hWnd',wintypes.HWND),('uID',wintypes.UINT),('guidItem',ctypes.c_ubyte*16)]

class SingleInstance:
    def __init__(self,name=None):
        suffix=hashlib.sha256(str(Path(os.environ.get('LOCALAPPDATA','Fitness'))).encode()).hexdigest()[:16]
        self.name=name or 'Local\\Fitness.XiangAn.'+suffix
        self.mutex=None;self.event=None;self.primary=False
    def acquire(self):
        self.mutex=win32event.CreateMutex(None,False,self.name)
        existed=win32api.GetLastError()==183
        self.event=win32event.CreateEvent(None,False,False,self.name+'.activate')
        self.primary=not existed
        if existed:win32event.SetEvent(self.event)
        return self.primary
    def poll_requested(self):
        return bool(self.primary and self.event and win32event.WaitForSingleObject(self.event,0)==win32con.WAIT_OBJECT_0)
    def close(self):
        for handle in (self.event,self.mutex):
            if handle:win32api.CloseHandle(handle)
        self.mutex=self.event=None;self.primary=False

class NativeTray:
    MESSAGE=win32con.WM_USER+20
    ICON_PATH=Path(__file__).resolve().with_name('tray.ico')
    LABELS=[('open','打开窗口'),('web_open','打开网页版'),('orders','我的预约'),('logs','运行日志'),('pause','暂停任务'),('resume','恢复任务'),('exit','退出')]
    def __init__(self,emit):
        self.emit=emit;self.hwnd=None;self.thread=None;self.ready=threading.Event();self.available=False;self._stop=threading.Event()
        self._menu_active=False;self._last_open=float('-inf')
    def start(self):
        if self.available:return True
        self.thread=threading.Thread(target=self._run,name='fitness-native-tray',daemon=True)
        self.thread.start();self.ready.wait(2)
        if not self.available:self.close()
        return self.available
    def is_registered(self):
        """Verify this exact HWND/uID in Explorer, not merely IsWindow(hwnd)."""
        if not self.hwnd:return False
        identity=TrayIdentifier();identity.cbSize=ctypes.sizeof(identity);identity.hWnd=self.hwnd;identity.uID=0
        rect=wintypes.RECT()
        try:
            function=ctypes.windll.shell32.Shell_NotifyIconGetRect
            function.argtypes=[ctypes.POINTER(TrayIdentifier),ctypes.POINTER(wintypes.RECT)]
            function.restype=ctypes.c_long
            result=function(ctypes.byref(identity),ctypes.byref(rect))
            return result==0 and rect.right>rect.left and rect.bottom>rect.top
        except (AttributeError,OSError,ValueError):return False

    def _load_icon(self):
        """File icons are private handles; LoadIcon's system fallback is shared."""
        try:
            width=max(1,win32api.GetSystemMetrics(win32con.SM_CXSMICON))
            height=max(1,win32api.GetSystemMetrics(win32con.SM_CYSMICON))
            icon=win32gui.LoadImage(0,str(self.ICON_PATH),win32con.IMAGE_ICON,
                width,height,win32con.LR_LOADFROMFILE)
            if icon:return icon,True
        except (OSError,win32gui.error,ValueError):
            pass
        return win32gui.LoadIcon(0,win32con.IDI_APPLICATION),False

    def _run(self):
        name='FitnessTray.'+str(os.getpid())+'.'+str(id(self))
        instance=win32api.GetModuleHandle(None)
        icon=0;owned_icon=False
        try:
            wc=win32gui.WNDCLASS();wc.hInstance=instance;wc.lpszClassName=name;wc.lpfnWndProc=self._message
            win32gui.RegisterClass(wc)
            self.hwnd=win32gui.CreateWindow(name,'Fitness tray host',0,0,0,0,0,0,0,instance,None)
            flags=win32gui.NIF_ICON|win32gui.NIF_MESSAGE|win32gui.NIF_TIP
            icon,owned_icon=self._load_icon()
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD,(self.hwnd,0,flags,self.MESSAGE,icon,'翔安健身房 · 暂无活动任务'))
            if self._stop.is_set():return
            registered=False
            for _ in range(6):
                if self.is_registered():registered=True;break
                if self._stop.wait(.05):return
            if not registered:raise OSError('Explorer未确认托盘注册')
            if self._stop.is_set():return
            self.available=True;self.ready.set();win32gui.PumpMessages()
        except Exception:
            self.available=False;self.ready.set();self.emit('tray_failed')
        finally:
            if self.hwnd:
                try:win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE,(self.hwnd,0))
                except Exception:pass
                try:win32gui.DestroyWindow(self.hwnd)
                except Exception:pass
            if icon and owned_icon:
                try:win32gui.DestroyIcon(icon)
                except Exception:pass
            try:win32gui.UnregisterClass(name,instance)
            except Exception:pass
            self.available=False;self.hwnd=None
    def _popup_menu(self,hwnd):
        if self._menu_active or self._stop.is_set():return
        menu=None;command=0;self._menu_active=True
        try:
            menu=win32gui.CreatePopupMenu()
            for i,(_,label) in enumerate(self.LABELS,1):
                win32gui.AppendMenu(menu,win32con.MF_STRING,i,label)
            try:win32gui.SetForegroundWindow(hwnd)
            except (OSError,win32gui.error):pass
            x,y=win32gui.GetCursorPos()
            if not self._stop.is_set():
                command=_track_popup_menu(menu,win32con.TPM_LEFTALIGN|win32con.TPM_RETURNCMD|win32con.TPM_NONOTIFY,x,y,hwnd,None)
        except Exception:
            self.available=False;self.emit('tray_failed')
        finally:
            if menu:
                try:win32gui.DestroyMenu(menu)
                except (OSError,win32gui.error):pass
            self._menu_active=False
            try:win32gui.PostMessage(hwnd,win32con.WM_CLOSE if self._stop.is_set() else win32con.WM_NULL,0,0)
            except (OSError,win32gui.error):pass
        if not self._stop.is_set() and 1<=command<=len(self.LABELS):
            self.emit(self.LABELS[command-1][0])

    def _message(self,hwnd,msg,wparam,lparam):
        if msg==self.MESSAGE:
            if self._stop.is_set():return 0
            if lparam in (win32con.WM_LBUTTONUP,win32con.WM_LBUTTONDBLCLK):
                clock=time.monotonic()
                if clock-self._last_open>win32gui.GetDoubleClickTime()/1000:
                    self._last_open=clock;self.emit('open')
            elif lparam==win32con.WM_RBUTTONUP:self._popup_menu(hwnd)
            return 0
        if msg==win32con.WM_COMMAND:
            # TPM_RETURNCMD is the sole dispatch path, avoiding duplicate actions.
            return 0
        if msg==win32con.WM_CANCELMODE and self._menu_active:_end_menu();return 0
        if msg==win32con.WM_CLOSE:
            if self._menu_active:self._stop.set();_end_menu()
            else:win32gui.DestroyWindow(hwnd)
            return 0
        if msg==win32con.WM_DESTROY:win32gui.PostQuitMessage(0);return 0
        return win32gui.DefWindowProc(hwnd,msg,wparam,lparam)
    def notify(self,title,text,sound=False):
        """Submit a Windows notification-area balloon; no guarantee of display/receipt."""
        if not self.available or not self.hwnd or self._stop.is_set():return False
        if not self.is_registered():
            self.available=False;self.emit('tray_failed');return False
        def bounded(value,units):
            # NOTIFYICONDATA limits count UTF-16 code units, including astral characters.
            return str(value).replace('\x00',' ').encode('utf-16-le')[:units*2].decode('utf-16-le',errors='ignore')
        info_flags=win32gui.NIIF_INFO | (0 if sound else win32gui.NIIF_NOSOUND)
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY,(self.hwnd,0,win32gui.NIF_INFO,0,0,'',bounded(text,255),10000,bounded(title,63),info_flags))
            return True
        except Exception:
            self.available=False;self.emit('tray_failed');return False

    def update(self,text):
        if self.available:
            try:win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY,(self.hwnd,0,win32gui.NIF_TIP,0,0,str(text)[:127]))
            except Exception:self.available=False;self.emit('tray_failed')
    def close(self):
        self._stop.set()
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd,win32con.WM_CANCELMODE,0,0)
                win32gui.PostMessage(self.hwnd,win32con.WM_CLOSE,0,0)
            except Exception:pass
        if self.thread and self.thread is not threading.current_thread():self.thread.join(timeout=3)
        self.available=False

class WindowsNative:
    def __init__(self):self.power_held=False
    def startup(self,enabled,command):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,RUN_KEY) as key:
            if enabled:winreg.SetValueEx(key,RUN_NAME,0,winreg.REG_SZ,command)
            else:
                try:winreg.DeleteValue(key,RUN_NAME)
                except FileNotFoundError:pass
    def power(self,enabled):
        # ES_SYSTEM_REQUIRED允许显示器关闭；同一主线程申请与释放。
        if bool(enabled)==self.power_held:return
        result=ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (1 if enabled else 0))
        if not result:raise OSError('无法设置系统电源请求')
        self.power_held=bool(enabled)

from runtime_common import Runtime

class WindowsRuntime(Runtime):
    def __init__(self,root,actions=None,storage=auth,native=None,tray_factory=NativeTray,instance=None):
        super().__init__(root,actions,storage,native or WindowsNative(),tray_factory,instance)
