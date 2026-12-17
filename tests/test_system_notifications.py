import threading
import unittest
from unittest.mock import Mock,patch
import win32gui
from windows.runtime import NativeTray,WindowsRuntime
from test_runtime_windows import FakeRoot,FakeTray
from test_identity import Memory

class SystemNotificationTests(unittest.TestCase):
    def tray(self):
        tray=NativeTray(Mock());tray.available=True;tray.hwnd=123;tray.is_registered=Mock(return_value=True)
        return tray
    def test_default_silent_reuses_existing_icon_and_bounds_utf16(self):
        tray=self.tray()
        with patch.object(win32gui,'Shell_NotifyIcon') as shell:
            self.assertTrue(tray.notify('title'+chr(0)+'😀'*80,'text'+chr(0)+'😀'*300))
            operation,data=shell.call_args.args
            self.assertEqual(operation,win32gui.NIM_MODIFY);self.assertEqual(data[0:3],(123,0,win32gui.NIF_INFO))
            self.assertTrue(data[9]&win32gui.NIIF_NOSOUND)
            self.assertLessEqual(len(data[6].encode('utf-16-le'))//2,255)
            self.assertLessEqual(len(data[8].encode('utf-16-le'))//2,63)
            self.assertNotIn(chr(0),data[6]+data[8])
    def test_sound_optin_and_failure_returns_false(self):
        tray=self.tray()
        with patch.object(win32gui,'Shell_NotifyIcon') as shell:
            self.assertTrue(tray.notify('title','text',sound=True))
            self.assertFalse(shell.call_args.args[1][9]&win32gui.NIIF_NOSOUND)
        with patch.object(win32gui,'Shell_NotifyIcon',side_effect=OSError()):
            self.assertFalse(tray.notify('title','text'));self.assertFalse(tray.available)
            tray.emit.assert_called_once_with('tray_failed')
    def test_existing_hwnd_without_explorer_registration_never_claims_success(self):
        tray=self.tray();tray.is_registered.return_value=False
        with patch.object(win32gui,'Shell_NotifyIcon') as shell:
            self.assertFalse(tray.notify('title','text'));shell.assert_not_called()
        tray.emit.assert_called_once_with('tray_failed')

    def test_stopped_or_unavailable_no_api(self):
        tray=self.tray();tray._stop.set()
        with patch.object(win32gui,'Shell_NotifyIcon') as shell:
            self.assertFalse(tray.notify('title','text'));shell.assert_not_called()
    def test_unregistered_and_late_add_are_deleted_without_pumping(self):
        for stopped in (False,True):
            tray=NativeTray(Mock())
            if stopped:tray._stop.set()
            with patch.object(win32gui,'RegisterClass'),patch.object(win32gui,'CreateWindow',return_value=123),patch.object(win32gui,'LoadIcon',return_value=0),patch.object(win32gui,'Shell_NotifyIcon') as shell,patch.object(win32gui,'DestroyWindow'),patch.object(win32gui,'UnregisterClass'),patch.object(win32gui,'PumpMessages') as pump,patch.object(tray,'is_registered',return_value=False),patch.object(tray._stop,'wait',return_value=False):
                tray._run()
                self.assertEqual([c.args[0] for c in shell.call_args_list],[win32gui.NIM_ADD,win32gui.NIM_DELETE])
                pump.assert_not_called();self.assertIsNone(tray.hwnd);self.assertFalse(tray.available)

    def test_lost_registration_restores_before_close_update_and_periodic_tick(self):
        for action in ('request_close','set_active','tick'):
            runtime=WindowsRuntime(FakeRoot(),storage=Memory(),native=Mock(),tray_factory=FakeTray)
            try:
                runtime.configure(close_to_tray=True);self.assertTrue(runtime.enable_tray())
                old=runtime.tray;old.is_registered=Mock(return_value=False);runtime.root.withdraw()
                if action=='request_close':self.assertFalse(runtime.request_close())
                elif action=='set_active':runtime.set_active(True)
                else:runtime.tick()
                self.assertFalse(runtime.root.hidden,action);self.assertTrue(old.closed,action)
                self.assertIsNone(runtime.tray,action);old.is_registered.assert_called()
                self.assertTrue(runtime.enable_tray());self.assertIsNot(runtime.tray,old)
            finally:runtime.close()

    def test_real_app_close_keeps_window_alive_if_tray_creation_fails(self):
        import os,tempfile
        import auth
        from test_gui import gui,destroy_window
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'LOCALAPPDATA':tmp}),patch.object(auth,'ROOT',Path(tmp)/'private'),patch.object(gui,'load',return_value={}),patch.object(gui,'save'),patch('requests.sessions.Session.request',side_effect=AssertionError('offline only')):
            app=gui.App();app.withdraw()
            runtime=WindowsRuntime(app,storage=Memory(),native=Mock(),tray_factory=lambda emit:Mock(start=Mock(return_value=False)))
            app.runtime=runtime;runtime.configure(close_to_tray=True)
            try:
                app.close();app.update_idletasks()
                self.assertTrue(app.winfo_exists());self.assertEqual(app.state(),'normal')
                # Explicit exit disables close-to-tray and still performs the real destroy.
                app.exit_app()
                import tkinter as tk
                self.assertTrue(runtime.closed)
                with self.assertRaises(tk.TclError):app.winfo_exists()
            finally:
                if not runtime.closed:
                    runtime.close();destroy_window(app)
                app=None;runtime=None
                import gc
                gc.collect()  # Destroyed Tk variable cycles belong to this main thread.

    def test_runtime_reuses_one_tray_main_thread_and_closes(self):
        class Tray(FakeTray):
            def notify(self,title,text,sound=False):self.messages.append((title,text,sound));return True
        factory=Mock(side_effect=Tray)
        runtime=WindowsRuntime(FakeRoot(),storage=Memory(),native=Mock(),tray_factory=factory)
        try:
            self.assertTrue(runtime.notify('one','body'));self.assertTrue(runtime.notify('two','body',True))
            self.assertEqual(factory.call_count,1)
            results=[];thread=threading.Thread(target=lambda:results.append(runtime.notify('thread','body')))
            thread.start();thread.join();self.assertEqual(results,[False])
            self.assertEqual(len(runtime.tray.messages),2)
        finally:runtime.close()
        self.assertTrue(runtime.tray.closed);self.assertFalse(runtime.notify('closed','body'))
