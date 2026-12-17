import tempfile
import unittest
import uuid
from unittest.mock import Mock
from test_identity import Memory
from runtime_windows import SingleInstance, WindowsRuntime, WindowsNative

class FakeRoot:
    def __init__(self):self.timers={};self.hidden=False;self.focused=False
    def after(self,ms,fn):key=str(len(self.timers));self.timers[key]=fn;return key
    def after_cancel(self,key):self.timers.pop(key,None)
    def withdraw(self):self.hidden=True
    def deiconify(self):self.hidden=False
    def lift(self):pass
    def focus_force(self):self.focused=True

class FakeTray:
    def __init__(self,emit):self.available=False;self.emit=emit;self.messages=[];self.closed=False
    def start(self):self.available=True;return True
    def is_registered(self):return self.available and not self.closed
    def update(self,text):self.messages.append(text)
    def close(self):self.available=False;self.closed=True

class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root=FakeRoot();self.native=Mock();self.storage=Memory()
        self.runtime=WindowsRuntime(self.root,storage=self.storage,native=self.native,tray_factory=FakeTray)
    def tearDown(self):self.runtime.close()
    def test_default_no_system_mutations(self):
        self.assertEqual({k for k,v in self.runtime.settings.items() if v},{'auto_book_on_launch'});self.native.startup.assert_not_called();self.native.power.assert_not_called()
    def test_close_default_exits(self):self.assertTrue(self.runtime.request_close());self.assertFalse(self.root.hidden)
    def test_close_to_tray_and_restore(self):
        self.runtime.configure(close_to_tray=True)
        self.assertFalse(self.runtime.request_close());self.assertTrue(self.root.hidden)
        self.runtime.events.put('open');self.runtime.tick();self.assertFalse(self.root.hidden)
    def test_failed_tray_keeps_window(self):
        self.runtime.tray_factory=lambda emit:Mock(start=Mock(return_value=False))
        self.runtime.configure(close_to_tray=True)
        self.assertFalse(self.runtime.request_close());self.assertFalse(self.root.hidden)
    def test_actions_dispatch_from_tick(self):
        callback=Mock();self.runtime.actions['pause']=callback
        self.runtime.events.put('pause');callback.assert_not_called();self.runtime.tick();callback.assert_called_once()
    def test_tray_failure_restores_window(self):
        self.root.hidden=True;self.runtime.events.put('tray_failed');self.runtime.tick();self.assertFalse(self.root.hidden)
    def test_opt_in_startup_and_unregister_no_duplicates(self):
        self.runtime.configure(startup=True);self.native.startup.assert_called_once()
        self.assertIn('app.pyw',self.native.startup.call_args.args[1])
        self.runtime.configure(startup=True);self.assertEqual(self.native.startup.call_count,1)
        self.runtime.configure(startup=False);self.assertEqual(self.native.startup.call_count,2)
        self.assertFalse(self.native.startup.call_args.args[0])
    def test_power_only_opt_in_and_active(self):
        self.runtime.set_active(True);self.native.power.assert_called_with(False)
        self.runtime.configure(prevent_sleep=True);self.native.power.assert_called_with(True)
        self.runtime.set_active(False);self.native.power.assert_called_with(False)
        self.runtime.set_active(True);self.runtime.close();self.native.power.assert_called_with(False)
    def test_start_minimized_only_if_tray(self):
        self.runtime.configure(minimized=True);self.runtime.on_launch();self.assertTrue(self.root.hidden)
    def test_close_releases_everything_idempotent(self):
        self.runtime.enable_tray();tray=self.runtime.tray
        self.runtime.close();self.runtime.close();self.assertTrue(tray.closed);self.assertFalse(self.root.timers)
    def test_single_instance_signals_first_and_releases(self):
        name='Local\\Fitness.Test.'+uuid.uuid4().hex
        first=SingleInstance(name);second=SingleInstance(name)
        try:
            self.assertTrue(first.acquire());self.assertFalse(second.acquire());self.assertTrue(first.poll_requested());self.assertFalse(first.poll_requested())
        finally:second.close();first.close()
        third=SingleInstance(name)
        try:self.assertTrue(third.acquire())
        finally:third.close()

if __name__=='__main__':unittest.main()
