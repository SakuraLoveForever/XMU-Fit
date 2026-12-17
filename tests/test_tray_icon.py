"""Icon loading is native; tray registration and UI interaction stay isolated."""
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import win32api
import win32con
import win32gui

from windows.runtime import NativeTray


class TrayIconTests(unittest.TestCase):
    def test_packaged_icon_loads_at_all_supported_sizes(self):
        self.assertTrue(NativeTray.ICON_PATH.is_file())
        for size in (16,20,24,28,32,40,48,64,128,256):
            with self.subTest(size=size):
                icon=win32gui.LoadImage(0,str(NativeTray.ICON_PATH),win32con.IMAGE_ICON,
                    size,size,win32con.LR_LOADFROMFILE)
                self.assertTrue(icon)
                try:
                    _,_,_,mask,color=win32gui.GetIconInfo(icon)
                    try:
                        bitmap=win32gui.GetObject(color)
                        self.assertEqual((bitmap.bmWidth,bitmap.bmHeight),(size,size))
                    finally:
                        if mask:win32gui.DeleteObject(mask)
                        if color:win32gui.DeleteObject(color)
                finally:win32gui.DestroyIcon(icon)

    def test_current_small_dimensions_select_private_icon(self):
        tray=NativeTray(Mock())
        with patch.object(win32api,'GetSystemMetrics',side_effect=(24,24)),patch.object(win32gui,'LoadImage',return_value=101) as load,patch.object(win32gui,'LoadIcon') as fallback:
            self.assertEqual(tray._load_icon(),(101,True))
            load.assert_called_once_with(0,str(tray.ICON_PATH),win32con.IMAGE_ICON,24,24,win32con.LR_LOADFROMFILE)
            fallback.assert_not_called()

    def test_missing_or_invalid_file_uses_shared_fallback(self):
        for contents in (None,b'invalid icon'):
            with tempfile.TemporaryDirectory() as folder:
                path=Path(folder)/'missing.ico'
                if contents:path.write_bytes(contents)
                tray=NativeTray(Mock())
                with patch.object(tray,'ICON_PATH',path):
                    icon,owned=tray._load_icon()
                self.assertTrue(icon)
                self.assertFalse(owned)
        with patch.object(win32gui,'LoadImage',return_value=0),patch.object(win32gui,'LoadIcon',return_value=102):
            self.assertEqual(NativeTray(Mock())._load_icon(),(102,False))

    def run_tray(self,owned=True,registered=True,add_error=False,stopped=False):
        tray=NativeTray(Mock())
        if stopped:tray._stop.set()
        events=[]
        with ExitStack() as stack:
            for name in ('RegisterClass','DestroyWindow','UnregisterClass','PumpMessages'):
                stack.enter_context(patch.object(win32gui,name))
            stack.enter_context(patch.object(win32gui,'CreateWindow',return_value=123))
            stack.enter_context(patch.object(tray,'_load_icon',return_value=(101,owned)))
            stack.enter_context(patch.object(tray,'is_registered',return_value=registered))
            stack.enter_context(patch.object(tray._stop,'wait',return_value=False))
            def shell(operation,data):
                events.append(('shell',operation,data))
                if add_error and operation==win32gui.NIM_ADD:raise OSError('registration failed')
            stack.enter_context(patch.object(win32gui,'Shell_NotifyIcon',side_effect=shell))
            destroy=stack.enter_context(patch.object(win32gui,'DestroyIcon',side_effect=lambda icon:events.append(('destroy',icon))))
            tray._run()
            if owned:destroy.assert_called_once_with(101)
            else:destroy.assert_not_called()
        self.assertEqual(events[0][2][4],101)
        self.assertEqual(events[1][1],win32gui.NIM_DELETE)
        if owned:self.assertEqual(events[-1],('destroy',101))
        self.assertIsNone(tray.hwnd)
        self.assertFalse(tray.available)

    def test_private_icon_released_after_registration_removed(self):
        self.run_tray()

    def test_cleanup_on_rejected_registration_and_early_stop(self):
        self.run_tray(registered=False)
        self.run_tray(add_error=True)
        self.run_tray(stopped=True)

    def test_shared_fallback_not_destroyed(self):
        self.run_tray(owned=False)


if __name__=='__main__':unittest.main()
