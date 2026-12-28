"""Release publishing requires authored, version-specific changes before creation."""
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_script", ROOT / ".github" / "release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

NOTES = """# 版本更新

## v1.1.2

### 新增功能

- 增加定时预约预检，可提前检查登录与订单。

### 修复

- 修复历史记录重复读取的问题。

## v1.1.1

### 新增功能

- 增加 Mac 网页版启动器。
"""


class ReleaseNotesTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.changelog = Path(self.folder.name) / "CHANGELOG.md"
        self.changelog.write_text(NOTES, encoding="utf-8")
        self.patch = patch.object(release, "CHANGELOG", self.changelog)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_exact_release_contains_changes_installation_and_comparison(self):
        body = release.release_notes("1.1.2", "example/fitness")
        self.assertIn("增加定时预约预检", body)
        self.assertIn("修复历史记录重复读取", body)
        self.assertNotIn("增加 Mac 网页版启动器", body)
        self.assertIn("compare/v1.1.1...v1.1.2", body)
        self.assertIn("## 下载与安装", body)
        self.assertIn("Fitness.exe", body)
        self.assertIn("blob/v1.1.2/backend/macos/README.md", body)
        self.assertIn("未执行真实预约", body)

    def test_first_release_has_no_comparison_and_accepts_bom(self):
        self.changelog.write_text(NOTES, encoding="utf-8-sig")
        body = release.release_notes("1.1.1", "example/fitness")
        self.assertIn("增加 Mac 网页版启动器", body)
        self.assertNotIn("compare/", body)

    def test_windows_only_notes_describe_only_the_available_package(self):
        body = release.release_notes("1.1.2", "example/fitness", include_macos=False)
        self.assertIn("增加定时预约预检", body)
        self.assertIn("Fitness.exe", body)
        self.assertIn("Windows 安装包附有 SHA-256 校验文件", body)
        self.assertIn("blob/v1.1.2/README.md", body)
        self.assertNotIn("macOS", body)
        self.assertNotIn("Mac 安装说明", body)
        self.assertNotIn("两个安装包", body)

    def test_missing_empty_duplicate_and_placeholder_notes_rejected(self):
        values = (
            NOTES.replace("## v1.1.2", "## v1.1.3"),
            "# 版本更新\n\n## v1.1.2\n\n## v1.1.1\n### 修复\n- 修复历史读取。\n",
            NOTES + "\n## v1.1.2\n### 修复\n- 重复版本说明。\n",
            "## v1.1.2\n### 新增功能\n- 待补充\n",
            "## v1.1.2\n### 修复\n- TODO\n",
            "## v1.1.2\n### 改进\n- ...\n",
        )
        for text in values:
            with self.subTest(text=text):
                self.changelog.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    release.release_notes("1.1.2", "example/fitness")

    def test_unreleased_heading_cannot_supply_missing_content(self):
        self.changelog.write_text("## v1.1.2\n\n## 未发布\n### 修复\n- 修复其他问题。\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            release.release_notes("1.1.2", "example/fitness")

    def test_publish_sends_authored_body_with_verified_files_and_target(self):
        files = [Path("XMU-Fit-v1.1.2-" + suffix) for suffix in
                 ("Windows-x64.zip", "Windows-x64.sha256", "macOS-arm64.dmg", "macOS-arm64.sha256")]
        with patch.dict(os.environ, GITHUB_SHA="verified-sha", GITHUB_REPOSITORY="example/fitness"), \
                patch.object(release, "assets", return_value=files) as assets, \
                patch.object(release, "output", return_value="verified-sha"), \
                patch.object(release.subprocess, "run") as run:
            release.publish("1.1.2")
        assets.assert_called_once_with(Path("packages"), "1.1.2")
        args = run.call_args.args[0]
        self.assertEqual(args[:4], ["gh", "release", "create", "v1.1.2"])
        self.assertEqual(args[4:8], files)
        self.assertEqual(args[args.index("--target") + 1], "verified-sha")
        self.assertIn("增加定时预约预检", args[args.index("--notes") + 1])
        self.assertIn("两个安装包", args[args.index("--notes") + 1])
        self.assertIn("Mac 安装说明", args[args.index("--notes") + 1])
        self.assertEqual(args[args.index("--title") + 1], "XMU Fit v1.1.2 · Windows 与 macOS")
        self.assertTrue(run.call_args.kwargs["check"])

    def test_publish_windows_only_matches_notes_and_title_to_assets(self):
        files = [Path("XMU-Fit-v1.1.2-Windows-x64" + suffix) for suffix in (".zip", ".sha256")]
        with patch.dict(os.environ, GITHUB_SHA="verified-sha", GITHUB_REPOSITORY="example/fitness"), \
                patch.object(release, "assets", return_value=files), \
                patch.object(release, "output", return_value="verified-sha"), \
                patch.object(release.subprocess, "run") as run:
            release.publish("1.1.2")
        args = run.call_args.args[0]
        self.assertEqual(args[4:6], files)
        self.assertEqual(args[args.index("--title") + 1], "XMU Fit v1.1.2 · Windows")
        body = args[args.index("--notes") + 1]
        self.assertIn("Windows 安装包附有 SHA-256 校验文件", body)
        self.assertIn("blob/v1.1.2/README.md", body)
        self.assertNotIn("macOS", body)
        self.assertNotIn("Mac 安装说明", body)

    def test_bad_notes_never_create_release_and_stale_commit_still_skips(self):
        self.changelog.write_text("## v1.1.2\n### 修复\n- 待填写\n", encoding="utf-8")
        with patch.dict(os.environ, GITHUB_SHA="verified-sha", GITHUB_REPOSITORY="example/fitness"), \
                patch.object(release, "assets", return_value=[]), \
                patch.object(release, "output", return_value="verified-sha") as output, \
                patch.object(release.subprocess, "run") as run:
            with self.assertRaises(ValueError):
                release.publish("1.1.2")
            run.assert_not_called()
            output.return_value = "newer-sha"
            release.publish("1.1.2")
            run.assert_not_called()

    def test_version_planning_does_not_require_next_release_notes(self):
        self.changelog.unlink()
        self.assertEqual(release.plan("1.1.3", ["v1.1.2"], []), ("1.1.3", True))
        self.assertEqual(release.plan("1.1.2", ["v1.1.2"], []), ("1.1.2", False))
        self.assertEqual(release.plan("1.1.0", ["v1.1.2"], ["v1.1.2"]), ("1.1.0", False))

    def test_stamp_uses_version_file_and_preserves_native_format(self):
        root = Path(self.folder.name)
        version = root / "VERSION"
        config = root / "tauri.conf.json"
        manifest = root / "Cargo.toml"
        lock = root / "Cargo.lock"
        config.write_bytes(b'{"version": "1.0.0"}\r\n')
        manifest.write_bytes(b'[package]\r\nversion = "1.0.0"\r\n')
        lock.write_bytes(b'name = "fitness"\nversion = "1.0.0"\n')
        with patch.multiple(release, TAURI=root, CONFIG=config, VERSION=version):
            for invalid in ("v2.3.4", "2.3.4-beta", "2.03.4", "2.3.4\n2.3.5"):
                version.write_text(invalid, encoding="utf-8")
                with self.assertRaises(ValueError):
                    release.read_version()
            version.write_text("2.3.4\n", encoding="utf-8")
            for _ in range(2):
                release.stamp(release.read_version())
        self.assertEqual(config.read_bytes(), b'{"version": "2.3.4"}\r\n')
        self.assertEqual(manifest.read_bytes(), b'[package]\r\nversion = "2.3.4"\r\n')
        self.assertEqual(lock.read_bytes(), b'name = "fitness"\nversion = "2.3.4"\n')

    def test_assets_require_both_checked_versioned_packages(self):
        folder = Path(self.folder.name)
        expected = []
        for platform in ("Windows-x64.zip", "macOS-arm64.dmg"):
            package = folder / ("XMU-Fit-v1.1.2-" + platform)
            data = platform.encode("ascii")
            package.write_bytes(data)
            check = package.with_suffix(".sha256")
            check.write_text(hashlib.sha256(data).hexdigest() + "  " + package.name + "\n")
            expected.extend((package, check))
        self.assertEqual(release.assets(folder, "1.1.2"), expected)
        with self.assertRaises(FileNotFoundError):
            release.assets(folder, "1.1.3")
        expected[-2].write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            release.assets(folder, "1.1.2")
        # Windows-only releases succeed when macOS artifact is absent.
        expected[-2].unlink()
        expected[-1].unlink()
        self.assertEqual(release.assets(folder, "1.1.2"), expected[:2])
        with self.assertRaises(FileNotFoundError):
            release.assets(folder, "1.1.2", require_macos=True)

    def test_notes_preview_uses_no_packages_or_network(self):
        for extra, macos in (([], False), (["--include-macos"], True)):
            with self.subTest(extra=extra):
                result = subprocess.run([sys.executable, str(ROOT / ".github" / "release.py"), "notes", "1.1.2", *extra],
                                        cwd=self.folder.name, text=True, encoding="utf-8", capture_output=True,
                                        env=dict(os.environ, PYTHONIOENCODING="utf-8", GITHUB_REPOSITORY="example/fitness"))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("增加定时预约预检", result.stdout)
                self.assertIn("example/fitness/compare/", result.stdout)
                self.assertEqual("Mac 安装说明" in result.stdout, macos)
                self.assertEqual("两个安装包" in result.stdout, macos)


if __name__ == "__main__":
    unittest.main()
