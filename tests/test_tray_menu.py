"""Tray callback tests use fake HWNDs and menus, with no native input or UI."""
from contextlib import ExitStack
import ctypes
import unittest
from unittest.mock import Mock, patch

import win32con
import win32gui
from windows import runtime


class TrayMenuTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.tray=runtime.NativeTray(Mock());self.tray.hwnd=123
        self.create=self.stack.enter_context(patch.object(win32gui,'CreatePopupMenu',return_value=456))
        self.append=self.stack.enter_context(patch.object(win32gui,'AppendMenu'))
        self.foreground=self.stack.enter_context(patch.object(win32gui,'SetForegroundWindow'))
        self.stack.enter_context(patch.object(win32gui,'GetCursorPos',return_value=(20,30)))
        self.post=self.stack.enter_context(patch.object(win32gui,'PostMessage'))
        self.destroy=self.stack.enter_context(patch.object(win32gui,'DestroyMenu'))
        self.destroy_window=self.stack.enter_context(patch.object(win32gui,'DestroyWindow'))
        self.end=self.stack.enter_context(patch.object(runtime,'_end_menu'))
        self.track=self.stack.enter_context(patch.object(runtime,'_track_popup_menu',return_value=0))

    def command(self, action):
        return [key for key, _ in self.tray.LABELS].index(action) + 1

    def test_native_binding_releases_gil_and_preserves_handles(self):
        self.stack.close()
        function=runtime._track_popup_menu
        self.assertFalse(function._flags_ & ctypes._FUNCFLAG_PYTHONAPI)
        self.assertEqual(function.argtypes[0],runtime.wintypes.HMENU)
        self.assertEqual(function.argtypes[4],runtime.wintypes.HWND)
        self.assertEqual(function.restype,runtime.wintypes.UINT)

    def test_each_action_returns_once_without_command_notification(self):
        for command,(action,_) in enumerate(self.tray.LABELS,1):
            with self.subTest(action=action):
                self.tray.emit.reset_mock();self.track.return_value=command
                self.tray._popup_menu(123)
                self.tray._message(123,win32con.WM_COMMAND,command,0)
                self.tray.emit.assert_called_once_with(action)
                self.track.assert_called_with(456,win32con.TPM_RETURNCMD|win32con.TPM_NONOTIFY,20,30,123,None)
        self.assertEqual(self.destroy.call_count,len(self.tray.LABELS))

    def test_menu_still_works_when_foreground_is_denied(self):
        self.foreground.side_effect=win32gui.error(0,'SetForegroundWindow','denied')
        self.track.return_value=self.command('exit')
        self.tray._popup_menu(123)
        self.tray.emit.assert_called_once_with('exit')
        self.destroy.assert_called_once_with(456)

    def test_cancellation_and_invalid_command_do_not_dispatch(self):
        for command in (0,99):
            self.track.return_value=command;self.tray._popup_menu(123)
        self.tray.emit.assert_not_called()
        self.assertFalse(self.tray._menu_active)

    def test_failure_restores_window_and_cleans_menu(self):
        self.track.side_effect=OSError('menu failed')
        self.tray._popup_menu(123)
        self.tray.emit.assert_called_once_with('tray_failed')
        self.assertFalse(self.tray.available)
        self.destroy.assert_called_once_with(456)
        self.assertFalse(self.tray._menu_active)

    def test_single_click_and_double_click_sequence_opens_once(self):
        with patch.object(runtime.time,'monotonic',side_effect=[10,10.05,10.1,11]),patch.object(win32gui,'GetDoubleClickTime',return_value=500):
            for kind in (win32con.WM_LBUTTONUP,win32con.WM_LBUTTONDBLCLK,win32con.WM_LBUTTONUP):
                self.tray._message(123,self.tray.MESSAGE,0,kind)
            self.tray.emit.assert_called_once_with('open')
            self.tray._message(123,self.tray.MESSAGE,0,win32con.WM_LBUTTONUP)
            self.assertEqual(self.tray.emit.call_count,2)

    def test_stop_while_menu_open_cancels_on_owner_and_suppresses_action(self):
        def track(*args):
            self.tray.close()
            self.tray._message(123,win32con.WM_CANCELMODE,0,0)
            self.tray._message(123,win32con.WM_CLOSE,0,0)
            return self.command('exit')
        self.track.side_effect=track
        self.tray._popup_menu(123)
        self.end.assert_called()
        self.destroy_window.assert_not_called()
        self.post.assert_any_call(123,win32con.WM_CANCELMODE,0,0)
        self.post.assert_any_call(123,win32con.WM_CLOSE,0,0)
        self.tray.emit.assert_not_called()
        self.assertFalse(self.tray._menu_active)
        self.tray._message(123,win32con.WM_CLOSE,0,0)
        self.destroy_window.assert_called_once_with(123)
        self.tray._popup_menu(123)
        self.create.assert_called_once()

    def test_nested_open_is_ignored(self):
        self.track.side_effect=lambda *args:self.tray._popup_menu(123) or self.command('logs')
        self.tray._popup_menu(123)
        self.create.assert_called_once()
        self.tray.emit.assert_called_once_with('logs')


if __name__=='__main__':unittest.main()
