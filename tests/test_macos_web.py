"""Mac browser signal and HTTP boundaries with synthetic data only."""
from pathlib import Path
import queue
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from macos import web_entry
from macos import runtime


class MacBrowserTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory=Path(self.temp.name)
        self.patch=patch('macos.runtime.data_root',return_value=self.directory)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_source_assets_are_built_frontend(self):
        self.assertEqual(web_entry.ASSETS,Path(__file__).resolve().parents[1]/'desktop'/'web')

    def test_reopen_reuses_server_and_keeps_local_url(self):
        opener=Mock(return_value=True)
        server=Mock(url='http://127.0.0.1:9876/')
        with patch('local_web.LocalWeb',return_value=server) as create:
            entry=web_entry.BrowserEntry('browser-tests',queue.Queue(),opener)
            entry.open()
            self.assertEqual(opener.call_count,1)
            entry.signal.write_text(str(time.time_ns()),encoding='ascii')
            entry.poll()
            entry.poll()
            self.assertEqual(opener.call_count,2)
            self.assertEqual(opener.call_args.args,('http://127.0.0.1:9876/',))
            create.assert_called_once()
            entry.close()
            server.close.assert_called_once()

    def test_opener_failure_is_visible_to_controller(self):
        with patch('local_web.LocalWeb',return_value=Mock(url='http://127.0.0.1:1/')):
            entry=web_entry.BrowserEntry('browser-tests',queue.Queue(),Mock(return_value=False))
            with self.assertRaisesRegex(ValueError,'默认浏览器'):entry.open()
            entry.close()

    def test_browser_cannot_send_native_window_actions(self):
        entry=web_entry.BrowserEntry('browser-tests',queue.Queue(),Mock())
        for action in ('window_close','app_activate','app_exit'):
            with self.assertRaises(ValueError):entry.submit(dict(action=action))

    def test_offline_hook_records_instead_of_launching_browser(self):
        with patch.dict('os.environ',FITNESS_WEB_TEST_DIR=str(self.directory),FITNESS_OFFLINE_STORAGE='1'),patch('local_web.LocalWeb',return_value=Mock(url='http://127.0.0.1:1234/')):
            opener=Mock()
            entry=web_entry.BrowserEntry('browser-tests',queue.Queue(),opener)
            entry.open();entry.open();entry.close()
            opener.assert_not_called()
            self.assertEqual((self.directory/'opens.txt').read_text().splitlines(),['http://127.0.0.1:1234/']*2)

    def test_test_hook_requires_absolute_existing_directory(self):
        with patch.dict('os.environ',FITNESS_WEB_TEST_DIR='relative',FITNESS_OFFLINE_STORAGE='1'):
            with self.assertRaises(ValueError):runtime.web_test_directory()


if __name__=='__main__':unittest.main()
