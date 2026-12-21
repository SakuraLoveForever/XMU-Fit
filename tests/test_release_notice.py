"""Release announcements must follow public, downloadable stable releases."""
import base64
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("release_notice_script", Path(__file__).resolve().parents[1] / ".github/release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseNoticeTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, GITHUB_REPOSITORY="example/fitness")
        self.env.start()
        self.addCleanup(self.env.stop)
        self.notes = patch.object(release, "version_changes", return_value=(
            "### 新增功能\n- **预约二维码**。在预约详情中查看。\n- 修复侧栏关闭。后续说明。", "v1.1.12"))
        self.notes.start()
        self.addCleanup(self.notes.stop)
        self.live = dict(tag_name="v1.1.13", draft=False, prerelease=False, published_at="2026-12-21T00:00:00Z", assets=[
            dict(name="XMU-Fit-v1.1.13-Windows-x64" + ext, state="uploaded", size=10) for ext in (".zip", ".sha256")])

    def remote_file(self, notice=None):
        return dict(sha="notice-sha", content=base64.b64encode(json.dumps(
            notice or dict(version="1.1.9")).encode()).decode())

    def test_summary_uses_version_specific_short_plain_text(self):
        notice = release.update_notice("1.1.13", "example/fitness")
        self.assertEqual(notice["message"], "本次更新\n• 预约二维码\n• 修复侧栏关闭")
        self.assertEqual(notice["id"], "v1.1.13")
        self.assertTrue(notice["url"].endswith("/v1.1.13"))

    def test_long_summary_stays_within_client_limit_without_half_sentence(self):
        changes = "### 改进\n" + "\n".join("- **" + str(i) * 80 + "**。说明" for i in range(8))
        with patch.object(release, "version_changes", return_value=(changes, None)):
            message = release.update_notice("1.1.13", "example/fitness")["message"]
        self.assertLessEqual(len(message), 600)
        self.assertIn("0" * 80, message)
        self.assertNotIn("6" * 80, message)
        with patch.object(release, "version_changes", return_value=("### 改进\n- " + "长句" * 100 + "。", None)):
            message = release.update_notice("1.1.13", "example/fitness")["message"]
        self.assertNotIn("长句", message)
        self.assertIn("更多改进", message)

    def test_only_successful_creation_signals_announcement_step(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "outputs"
            with patch.dict(os.environ, GITHUB_SHA="verified-sha", GITHUB_OUTPUT=str(target)), \
                    patch.object(release, "assets", return_value=[]), \
                    patch.object(release, "output", return_value="newer-sha") as remote, \
                    patch.object(release.subprocess, "run") as run:
                release.publish("1.1.13")
                self.assertFalse(target.exists())
                remote.return_value = "verified-sha"
                run.side_effect = subprocess.CalledProcessError(1, "gh")
                with self.assertRaises(subprocess.CalledProcessError):
                    release.publish("1.1.13")
                self.assertFalse(target.exists())
                run.side_effect = None
                release.publish("1.1.13")
                self.assertEqual(target.read_text(), "published=true\n")

    def test_downloadable_release_then_conditional_commit_then_pages_build(self):
        with patch.object(release, "github_json", side_effect=[self.live, self.remote_file(), {}, {}]) as api:
            release.announce("1.1.13")
        put, build = api.call_args_list[2:]
        self.assertEqual(put.kwargs["method"], "PUT")
        payload = put.kwargs["payload"]
        self.assertEqual(payload["sha"], "notice-sha")
        self.assertEqual(payload["branch"], "main")
        self.assertIn("[skip release]", payload["message"])
        self.assertEqual(json.loads(base64.b64decode(payload["content"])), release.update_notice("1.1.13", "example/fitness"))
        self.assertEqual(build.args[1], "pages/builds")
        self.assertEqual(build.kwargs["method"], "POST")

    def test_unpublished_prerelease_wrong_latest_and_missing_download_never_write(self):
        for extra in (dict(draft=True), dict(prerelease=True), dict(published_at=None),
                      dict(tag_name="v1.1.12"), dict(assets=[])):
            with self.subTest(extra=extra), patch.object(release, "github_json", return_value={**self.live, **extra}) as api:
                with self.assertRaises(ValueError):
                    release.announce("1.1.13")
                self.assertEqual(api.call_count, 1)

    def test_newer_release_or_notice_never_downgraded(self):
        with patch.object(release, "github_json", return_value={**self.live, "tag_name": "v1.1.14"}) as api:
            release.announce("1.1.13")
            self.assertEqual(api.call_count, 1)
        with patch.object(release, "github_json", side_effect=[self.live, self.remote_file(dict(version="1.1.14"))]) as api:
            release.announce("1.1.13")
            self.assertEqual(api.call_count, 2)

    def test_concurrent_file_change_stops_before_pages_build(self):
        with patch.object(release, "github_json", side_effect=[self.live, self.remote_file(), subprocess.CalledProcessError(1, "gh")]) as api:
            with self.assertRaises(subprocess.CalledProcessError):
                release.announce("1.1.13")
            self.assertEqual(api.call_count, 3)

    def test_retry_same_notice_requests_pages_without_extra_commit(self):
        notice = release.update_notice("1.1.13", "example/fitness")
        with patch.object(release, "github_json", side_effect=[self.live, self.remote_file(notice), {}]) as api:
            release.announce("1.1.13")
            self.assertEqual(api.call_count, 3)
            self.assertEqual(api.call_args.args[1], "pages/builds")


if __name__ == "__main__":
    unittest.main()
