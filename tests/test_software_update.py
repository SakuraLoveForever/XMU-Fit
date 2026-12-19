import hashlib
import io
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import Mock
from software_update import unpack_windows
from update_install import replace_installation
from unittest.mock import patch

from software_update import NoticeCenter, PACKAGE, REPO, UpdateCheck


class UpdateTests(unittest.TestCase):
    @patch("software_update.webbrowser.open")
    @patch("software_update.requests.get")
    def test_only_download_exact_platform_package_on_request(self, get, open_url):
        check = UpdateCheck("1.1.9")
        name = f"XMU-Fit-v1.1.10-{PACKAGE}"
        get.return_value.json.return_value = {"tag_name": "v1.1.10", "assets": [
            {"name": name, "browser_download_url": "https://example.org"}]}
        check._fetch()
        open_url.assert_not_called()
        self.assertEqual(check.state["available"], "1.1.10")
        check.download()
        open_url.assert_called_once_with(f"https://github.com/{REPO}/releases/download/v1.1.10/{name}")

    @patch("software_update.requests.get")
    def test_no_download_for_old_or_malformed_release(self, get):
        check = UpdateCheck("1.2.0")
        for tag in ("v1.1.3", "v1.2.0", "v1/2/4", "v1.2.1"):
            get.return_value.json.return_value = {"tag_name": tag, "assets": []}
            check._fetch()
            self.assertNotIn("available", check.state)
            with self.assertRaises(ValueError):
                check.download()

    @patch("software_update.webbrowser.open", return_value=True)
    def test_latest_without_check(self, browser):
        UpdateCheck("1.0.0").releases()
        browser.assert_called_once_with(f"https://github.com/{REPO}/releases/latest")

    @patch("software_update.requests.get")
    def test_verified_package_and_rollback(self, get):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = io.BytesIO()
            with zipfile.ZipFile(payload, "w") as z:
                for name in ("Fitness.exe", "runtime/python/python.exe", "runtime/desktop_bridge.py", "runtime/VERSION"):
                    z.writestr("XMU-Fit/" + name, "2.0.0")
            data = payload.getvalue()
            check = UpdateCheck("1.1.3")
            get.return_value.text = "0" * 64
            get.return_value.__enter__.return_value.iter_content.return_value = [data]
            check._prepare("2.0.0", root)
            self.assertIn("校验失败", check.state["message"])
            self.assertFalse(list(root.iterdir()))
            get.return_value.text = hashlib.sha256(data).hexdigest()
            with patch("software_update.sys.platform", "win32"), patch("software_update.shutil.copytree"):
                check._prepare("2.0.0", root)
            self.assertEqual(check.state.get("ready"), "2.0.0", check.state)
            exe = root / "Fitness.exe"
            exe.write_text("old")
            (root / "runtime").mkdir()
            with self.assertRaises(OSError):
                replace_installation(check.stage, Mock(side_effect=OSError("failed launch")))
            self.assertEqual(exe.read_text(), "old")
            (check.stage / "previous").rmdir()
            launch = Mock()
            replace_installation(check.stage, launch)
            launch.assert_called_once_with(root)
            self.assertEqual(exe.read_text(), "2.0.0")
            self.assertEqual((check.stage / "previous/Fitness.exe").read_text(), "old")

    def test_reject_escaping_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "update.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("XMU-Fit/runtime/../../bad", "bad")
            with self.assertRaises(ValueError):
                unpack_windows(archive, "2.0.0")
            self.assertFalse((Path(folder) / "bad").exists())

    @patch("software_update.requests.head")
    @patch("software_update.requests.get")
    def test_api_rate_limit_falls_back_to_web_release_redirect(self, get, head):
        import requests
        check = UpdateCheck("1.1.4")
        rate_limited = Mock()
        rate_limited.raise_for_status.side_effect = requests.HTTPError("403 rate limit")
        redirected = Mock(url=f"https://github.com/{REPO}/releases/tag/v1.1.5")
        get.side_effect = [rate_limited, redirected]
        head.return_value = Mock(status_code=200)
        check._fetch()
        self.assertEqual(check.state.get("available"), "1.1.5", check.state)
        check_same = UpdateCheck("1.1.5")
        get.side_effect = [rate_limited, redirected]
        check_same._fetch()
        self.assertNotIn("available", check_same.state)
        self.assertIn("已是最新版本", check_same.state["message"])


class NoticeCenterTests(unittest.TestCase):
    @patch("software_update.requests.get")
    def test_update_notice_version_gating_and_tray_dedup(self, get):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "notice_state.json"
            payload = {
                "id": "v1.1.6",
                "enabled": True,
                "version": "1.1.6",
                "title": "发现新版 v1.1.6",
                "message": "新增更新弹窗。",
                "url": f"https://github.com/{REPO}/releases/tag/v1.1.6",
            }
            get.return_value.json.return_value = payload
            old = NoticeCenter("1.1.5", state_path=state)
            old._fetch()
            self.assertEqual(old.active["id"], "v1.1.6")
            self.assertTrue(old.active["is_update"])
            self.assertEqual(old.take_tray_alert(), ("发现新版 v1.1.6", "新增更新弹窗。"))
            self.assertIsNone(old.take_tray_alert())

            same = NoticeCenter("1.1.6", state_path=state)
            same._fetch()
            self.assertIsNone(same.active)

    @patch("software_update.requests.get")
    def test_standalone_announcement_snooze_dismiss_and_url_filter(self, get):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "notice_state.json"
            get.return_value.json.return_value = {
                "id": "ann-1",
                "enabled": True,
                "version": "",
                "title": "系统维护提醒",
                "message": "明早 07:00 放场时间调整。",
                "url": "javascript:alert(1)",
            }
            center = NoticeCenter("1.1.5", state_path=state)
            center._fetch()
            self.assertFalse(center.active["is_update"])
            self.assertEqual(center.active["url"], "")
            center.snooze("ann-1")
            self.assertIsNone(center.active)
            # Snooze is session-only; restarting sees it again.
            restarted = NoticeCenter("1.1.5", state_path=state)
            restarted._fetch()
            self.assertEqual(restarted.active["id"], "ann-1")
            # Dismiss persists across restarts.
            restarted.dismiss("ann-1")
            self.assertIsNone(restarted.active)
            restarted_again = NoticeCenter("1.1.5", state_path=state)
            restarted_again._fetch()
            self.assertIsNone(restarted_again.active)

    @patch("software_update.requests.get")
    def test_disabled_notice_stays_hidden(self, get):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "notice_state.json"
            get.return_value.json.return_value = {
                "id": "off-1",
                "enabled": False,
                "title": "不应显示",
                "message": "内容",
            }
            center = NoticeCenter("1.1.5", state_path=state)
            center._fetch()
            self.assertIsNone(center.active)
