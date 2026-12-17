import gc
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import Mock,patch
import auth
import test_gui as fixtures


class LoginLifecycleTests(unittest.TestCase):
    def test_actual_exit_reaps_only_owned_hidden_pythonw(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{'LOCALAPPDATA':temp}),patch.object(auth,'ROOT',Path(temp)/'private'),patch.object(fixtures.gui,'load',return_value={}),patch.object(fixtures.gui,'save'),patch('requests.sessions.Session.request',side_effect=AssertionError('No network')):
            app=fixtures.gui.App();app.withdraw()
            child=subprocess.Popen([str(Path(sys.executable).with_name('pythonw.exe')),'-c','import time;time.sleep(20)'],creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                with patch.object(fixtures.gui.subprocess,'Popen',return_value=child):app.login()
                app.exit_app()
                self.assertIsNotNone(child.poll(),'Owned QR process survived real exit')
                self.assertIsNone(app.login_process)
                app.check_login()  # A stale callback after destroy cannot update credentials or tasks.
            finally:
                if child.poll() is None:child.terminate();child.wait(timeout=3)
                try:
                    if app.winfo_exists():fixtures.destroy_window(app)
                except tk.TclError:pass
                app=None;gc.collect()

    def test_helper_escalates_bounded_and_leaves_completed_child_alone(self):
        from process_lifecycle import stop_owned_process
        completed=Mock();completed.poll.return_value=0
        self.assertTrue(stop_owned_process(completed));completed.terminate.assert_not_called()
        stuck=Mock();stuck.poll.return_value=None
        stuck.wait.side_effect=[subprocess.TimeoutExpired('owned',.5),0]
        self.assertTrue(stop_owned_process(stuck))
        stuck.terminate.assert_called_once();stuck.kill.assert_called_once()
        self.assertEqual([call.kwargs['timeout'] for call in stuck.wait.call_args_list],[.5,.5])

    def test_tray_close_and_inflight_order_preserve_owned_child(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{'LOCALAPPDATA':temp}),patch.object(auth,'ROOT',Path(temp)/'private'),patch.object(fixtures.gui,'load',return_value={}),patch.object(fixtures.gui,'save'):
            app=fixtures.gui.App();app.withdraw()
            child=Mock();child.poll.return_value=None;app.login_process=child
            app.runtime=Mock();app.runtime.request_close.return_value=False
            app.runtime.settings={'close_to_tray':True}
            try:
                app.close();child.terminate.assert_not_called();self.assertFalse(app._closing)
                app.submitting=True
                with patch.object(fixtures.gui.messagebox,'showinfo'):app.exit_app()
                child.terminate.assert_not_called();self.assertFalse(app._closing)
            finally:
                app.runtime=None;app.submitting=False;app.login_process=None
                fixtures.destroy_window(app);app=None;gc.collect()


if __name__=='__main__':unittest.main()
