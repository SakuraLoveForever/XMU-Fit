"""macOS menu bar, per-user launch settings and bounded native helpers."""
import hashlib
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import time

import auth
from runtime_common import Runtime
from platform_support import data_root

STARTED_NS = time.time_ns()


def web_test_directory():
    value = os.environ.get('FITNESS_WEB_TEST_DIR', '')
    if not value or os.environ.get('FITNESS_OFFLINE_STORAGE') != '1':
        return None
    path = Path(value)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError('网页验收目录必须是已存在的绝对路径')
    return path


def _instance_path(name):
    # Per-user private directory avoids shared /tmp activation files.
    root = (web_test_directory() or data_root())/'runtime'
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root/hashlib.sha256(name.encode()).hexdigest()


class SingleInstance:
    def __init__(self, name=None):
        self.name=name or 'Fitness.XiangAn'
        self.path=_instance_path(self.name)
        self.handle=None
        self.primary=False
        self.stamp=None

    def acquire(self):
        import fcntl
        self.handle=open(str(self.path)+'.lock','a+b')
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            if os.environ.get('FITNESS_OPEN_BROWSER') == '1':
                self.path.with_suffix('.browser').write_text(str(time.time_ns()), encoding='ascii')
            else:
                self.path.touch()
            return False
        self.primary=True
        self.path.touch()
        self.stamp=self.path.stat().st_mtime_ns
        return True

    def poll_requested(self):
        if not self.primary:return False
        stamp=self.path.stat().st_mtime_ns
        changed=stamp!=self.stamp
        self.stamp=stamp
        return changed

    def close(self):
        if self.handle:self.handle.close()
        self.handle=None
        self.primary=False


_menu_target_class=None


class NativeTray:
    LABELS=[('open','打开窗口'),('web_open','打开网页版'),('orders','我的预约'),('logs','运行日志'),('pause','暂停任务'),('resume','恢复任务'),('exit','退出')]

    def __init__(self,emit):
        self.emit=emit
        self.available=False
        self.item=None
        self.target=None

    def start(self):
        if self.available:return True
        try:
            import AppKit
            import Foundation
            import objc
            global _menu_target_class
            if _menu_target_class is None:
                class FitnessMenuTarget(Foundation.NSObject):
                    @objc.IBAction
                    def activate_(self,sender):
                        self.emit(NativeTray.LABELS[sender.tag()][0])
                _menu_target_class=FitnessMenuTarget
            self.target=_menu_target_class.alloc().init()
            self.target.emit=self.emit
            self.item=AppKit.NSStatusBar.systemStatusBar().statusItemWithLength_(AppKit.NSVariableStatusItemLength)
            self.item.button().setTitle_('FIT')
            self.item.button().setToolTip_('厦大体育预约')
            menu=AppKit.NSMenu.alloc().init()
            for index,(_,label) in enumerate(self.LABELS):
                entry=AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(label,'activate:','')
                entry.setTarget_(self.target)
                entry.setTag_(index)
                menu.addItem_(entry)
            self.item.setMenu_(menu)
            self.available=True
        except Exception:
            self.close()
        return self.available

    def is_registered(self):
        return self.available and self.item is not None and self.item.button() is not None

    def update(self,text):
        if self.item:self.item.button().setToolTip_(str(text))

    def notify(self,title,text,sound=False):
        # User data travels in argv and never becomes AppleScript source.
        script='on run argv\n display notification (item 2 of argv) with title (item 1 of argv)'
        if sound:script+=' sound name "Glass"'
        script+='\nend run'
        try:
            result=subprocess.run(['/usr/bin/osascript','-e',script,str(title),str(text)],capture_output=True,timeout=3)
            return result.returncode==0
        except (OSError,subprocess.TimeoutExpired):return False

    def close(self):
        if self.item:
            import AppKit
            AppKit.NSStatusBar.systemStatusBar().removeStatusItem_(self.item)
        self.item=None
        self.target=None
        self.available=False


class MacNative:
    def __init__(self):self.power_process=None

    def startup(self,enabled,command):
        path=Path.home()/'Library'/'LaunchAgents'/'cn.xmufit.desktop.plist'
        if not enabled:
            path.unlink(missing_ok=True)
            return
        executable=Path(os.environ.get('FITNESS_DESKTOP_EXE',''))
        app=next((p for p in executable.parents if p.suffix=='.app'),None)
        if not executable.is_absolute() or not executable.is_file() or app is None:
            raise ValueError('请从已安装的 Mac 应用保存登录启动选项')
        path.parent.mkdir(parents=True,exist_ok=True)
        content=plistlib.dumps(dict(Label='cn.xmufit.desktop',ProgramArguments=['/usr/bin/open','-a',str(app)],RunAtLoad=True))
        temporary=None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:
                temporary=Path(stream.name)
                stream.write(content)
            temporary.replace(path)
        finally:
            if temporary:temporary.unlink(missing_ok=True)

    def power(self,enabled):
        if enabled:
            if self.power_process is None or self.power_process.poll() is not None:
                self.power_process=subprocess.Popen(['/usr/bin/caffeinate','-i','-w',str(os.getpid())],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        elif self.power_process is not None:
            if self.power_process.poll() is None:
                self.power_process.terminate()
                try:self.power_process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.power_process.kill();self.power_process.wait(timeout=2)
            self.power_process=None


class MacRuntime(Runtime):
    storage_key='macos-runtime'
    system_name='macOS'
    def __init__(self,root,actions=None,storage=auth,native=None,tray_factory=NativeTray,instance=None):
        super().__init__(root,actions,storage,native or MacNative(),tray_factory,instance)
