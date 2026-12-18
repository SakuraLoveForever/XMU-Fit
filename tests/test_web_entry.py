import os
import queue
import tempfile
import unittest
from unittest.mock import patch
from windows import web_entry
from windows.runtime import SingleInstance


class WebEntryTests(unittest.TestCase):
    def test_launch_new_then_reopen_shared_controller(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp), \
                patch.object(web_entry.subprocess,'Popen') as spawn, \
                patch.object(web_entry.win32api,'MessageBox') as dialog:
            instance = SingleInstance()
            web_entry.launch()
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.kwargs['env']['FITNESS_OPEN_BROWSER'],'1')
            self.assertEqual(spawn.call_args.args[0],[str(web_entry.ROOT/'release'/'Windows'/'Fitness.exe')])
            self.assertTrue(instance.acquire())
            opened=[]
            browser=web_entry.BrowserEntry(instance.name,queue.Queue(),opened.append)
            try:
                self.assertIsNone(browser.server)
                for _ in range(2):
                    web_entry.launch()
                    browser.poll()
                self.assertEqual(opened,[browser.server.url]*2)
                self.assertFalse(instance.poll_requested())
                spawn.assert_called_once()
                dialog.assert_not_called()
            finally:
                browser.close()
                instance.close()
            self.assertFalse(web_entry.activate(instance.name))
