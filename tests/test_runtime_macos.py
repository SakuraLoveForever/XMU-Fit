"""Platform-independent Mac runtime contracts plus a real macOS instance lock."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from macos.runtime import MacNative, MacRuntime, NativeTray, SingleInstance


class Memory:
    def __init__(self):self.data={}
    def load(self,key):return self.data.get(key,{})
    def save(self,key,value):self.data[key]=dict(value)


class MacRuntimeTests(unittest.TestCase):
    def test_settings_use_separate_namespace_and_preserve_windows(self):
        storage=Memory()
        storage.save('windows-runtime',dict(startup=True))
        root=Mock()
        native=Mock()
        runtime=MacRuntime(root,storage=storage,native=native)
        try:
            self.assertFalse(runtime.settings['startup'])
            runtime.configure(prevent_sleep=True)
            self.assertTrue(storage.data['macos-runtime']['prevent_sleep'])
            self.assertEqual(storage.data['windows-runtime'],dict(startup=True))
            native.startup.assert_not_called()
        finally:runtime.close()

    def test_startup_uses_app_bundle_and_remove_only_own_plist(self):
        import plistlib
        with tempfile.TemporaryDirectory() as directory:
            home=Path(directory)
            executable=home/'Apps'/'XMU FIT.app'/'Contents'/'MacOS'/'fitness'
            executable.parent.mkdir(parents=True)
            executable.touch()
            with patch('macos.runtime.Path.home',return_value=home),patch.dict(os.environ,FITNESS_DESKTOP_EXE=str(executable)):
                native=MacNative()
                native.startup(True,'unused')
                path=home/'Library'/'LaunchAgents'/'cn.xmufit.desktop.plist'
                data=plistlib.loads(path.read_bytes())
                self.assertEqual(data['ProgramArguments'],['/usr/bin/open','-a',str(home/'Apps'/'XMU FIT.app')])
                self.assertTrue(data['RunAtLoad'])
                native.startup(False,'unused')
                self.assertFalse(path.exists())

    def test_startup_rejects_uninstalled_backend(self):
        with patch.dict(os.environ,FITNESS_DESKTOP_EXE=''):
            with self.assertRaises(ValueError):MacNative().startup(True,'unused')

    def test_power_request_released_and_no_duplicate_helper(self):
        process=Mock()
        process.poll.return_value=None
        with patch('macos.runtime.subprocess.Popen',return_value=process) as launch:
            native=MacNative()
            native.power(True);native.power(True)
            launch.assert_called_once()
            native.power(False)
            process.terminate.assert_called_once()
            process.wait.assert_called_once()
            self.assertIsNone(native.power_process)

    def test_notification_user_text_only_in_argv_and_failure_reported(self):
        text='" & do shell script "malicious"'
        with patch('macos.runtime.subprocess.run',return_value=Mock(returncode=0)) as launch:
            self.assertTrue(NativeTray(lambda key:None).notify(text,text))
            arguments=launch.call_args.args[0]
            self.assertEqual(arguments[-2:],[text,text])
            self.assertNotIn(text,arguments[2])
        with patch('macos.runtime.subprocess.run',side_effect=OSError):
            self.assertFalse(NativeTray(lambda key:None).notify('title','body'))

    @unittest.skipUnless(sys.platform=='darwin','requires macOS flock')
    def test_real_single_instance_activation_and_release(self):
        import uuid
        name='test-'+uuid.uuid4().hex
        first=SingleInstance(name);second=SingleInstance(name)
        try:
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            self.assertTrue(first.poll_requested())
            self.assertFalse(first.poll_requested())
            browser=SingleInstance(name)
            try:
                with patch.dict(os.environ,FITNESS_OPEN_BROWSER='1'):
                    self.assertFalse(browser.acquire())
                self.assertFalse(first.poll_requested())
                self.assertTrue(first.path.with_suffix('.browser').is_file())
            finally:browser.close()
        finally:second.close();first.close()
        third=SingleInstance(name)
        try:self.assertTrue(third.acquire())
        finally:third.close()


if __name__=='__main__':unittest.main()
