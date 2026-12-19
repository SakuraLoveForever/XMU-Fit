"""User-initiated GitHub Releases check and verified portable updates."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlparse
import zipfile
import sys
import threading
import webbrowser

import requests

from platform_support import data_root

REPO = "SakuraLoveForever/XMU-Fit"
NOTICE_URL = "https://sakuraloveforever.github.io/XMU-Fit/update-notice.json"
NOTICE_HOSTS = ("github.com", "sakuraloveforever.github.io")
PACKAGE = "macOS-arm64.dmg" if sys.platform == "darwin" else "Windows-x64.zip"


def version_tuple(version):
    if not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", version):
        raise ValueError("invalid version")
    return tuple(map(int, version.split(".")))


class UpdateCheck:
    def __init__(self, version):
        self.version = version
        self.state = {}
        self.stage = None

    def check(self):
        if not self.state.get("checking") and not self.stage:
            self.state = {"checking": True, "message": "正在查询 GitHub Releases…"}
            threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch_via_redirect(self, headers):
        response = requests.get(f"https://github.com/{REPO}/releases/latest", timeout=(5, 10),
                                allow_redirects=True, headers=headers)
        response.raise_for_status()
        match = re.search(r"/releases/tag/v([0-9]+[.][0-9]+[.][0-9]+)(?:[/?#]|$)", response.url or "")
        if not match:
            raise ValueError("无法解析最新版本标签")
        latest = match.group(1)
        if version_tuple(latest) <= version_tuple(self.version):
            self.state = {"message": f"已是最新版本（v{self.version}）。"}
            return
        asset_url = f"https://github.com/{REPO}/releases/download/v{latest}/XMU-Fit-v{latest}-{PACKAGE}"
        probe = requests.head(asset_url, timeout=(5, 10), allow_redirects=True, headers=headers)
        if probe.status_code < 400:
            self.state = {"available": latest, "message": f"发现新版 v{latest}，可点击在线更新或前往发布页下载。"}
        else:
            self.state = {"message": "新版本尚未提供此平台的安装包。"}

    def _fetch(self):
        headers = {"User-Agent": f"XMU-Fit/{self.version or '1.0.0'}", "Accept": "application/vnd.github+json"}
        try:
            response = requests.get(f"https://api.github.com/repos/{REPO}/releases/latest",
                                    timeout=(4, 8), headers=headers)
            response.raise_for_status()
            data = response.json()
            latest = data["tag_name"].removeprefix("v")
            if version_tuple(latest) <= version_tuple(self.version):
                self.state = {"message": f"已是最新版本（v{self.version}）。"}
            elif any(a["name"] == f"XMU-Fit-v{latest}-{PACKAGE}" for a in data["assets"]):
                self.state = {"available": latest, "message": f"发现新版 v{latest}，可点击在线更新或前往发布页下载。"}
            else:
                self.state = {"message": "新版本尚未提供此平台的安装包。"}
        except requests.RequestException:
            try:
                self._fetch_via_redirect({"User-Agent": headers["User-Agent"]})
            except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
                self.state = {"message": "无法查询更新，请检查网络或点击「GitHub 发布页」手动查看。"}
        except (ValueError, KeyError, TypeError, AttributeError):
            self.state = {"message": "无法查询更新，请检查网络或点击「GitHub 发布页」手动查看。"}

    def download(self):
        version = self.state.get("available")
        if not version or not webbrowser.open(
                f"https://github.com/{REPO}/releases/download/v{version}/XMU-Fit-v{version}-{PACKAGE}"):
            raise ValueError("无法下载，请重新检查更新或检查默认浏览器。")

    def releases(self):
        if not webbrowser.open(f"https://github.com/{REPO}/releases/latest"):
            raise ValueError("无法打开默认浏览器。")

    def online(self):
        version = self.state.get("available")
        if self.stage or not version or self.state.get("checking"):
            raise ValueError("请先检查更新。")
        version_tuple(version)
        folder = Path.home() / "Downloads"
        if sys.platform != "darwin":
            exe = Path(os.environ.get("FITNESS_DESKTOP_EXE", ""))
            folder = exe.parent
            if (sys.platform != "win32" or not exe.is_absolute() or exe.name.lower() != "fitness.exe"
                    or not exe.is_file() or not (folder / "runtime/VERSION").is_file()
                    or (folder / "runtime/python/python.exe").resolve() != Path(sys.executable).resolve()):
                raise ValueError("请使用完整的 Windows 发布版，或前往 GitHub 下载。")
        self.state = {"checking": True, "message": "正在获取 SHA-256 校验文件…"}
        threading.Thread(target=self._prepare, args=(version, folder), daemon=True).start()

    def _prepare(self, version, folder):
        name = f"XMU-Fit-v{version}-{PACKAGE}"
        base = f"https://github.com/{REPO}/releases/download/v{version}/"
        stage = None
        try:
            checksum = requests.get(base + Path(name).stem + ".sha256", timeout=(5, 20))
            checksum.raise_for_status()
            fields = checksum.text.strip().split()
            if (not fields or not re.fullmatch("[a-fA-F0-9]{64}", fields[0]) or
                    (len(fields) > 1 and fields[1:] not in ([name], ["*" + name]))):
                raise ValueError("校验文件格式不正确。")
            stage = Path(tempfile.mkdtemp(prefix="XMU-update-", dir=folder))
            archive = stage / name
            digest = hashlib.sha256()
            with requests.get(base + name, stream=True, timeout=(5, 30)) as response, archive.open("xb") as out:
                response.raise_for_status()
                for block in response.iter_content(512 * 1024):
                    if out.tell() + len(block) > 1024**3:
                        raise ValueError("更新包过大。")
                    digest.update(block)
                    out.write(block)
                    self.state = {"checking": True, "message": f"正在下载 v{version} · {out.tell()/1048576:.1f} MB"}
            if digest.hexdigest() != fields[0].lower():
                raise ValueError("SHA-256 校验失败，已停止安装。")
            if sys.platform != "darwin":
                self.state = {"checking": True, "message": "校验通过，正在准备安装…"}
                unpack_windows(archive, version)
                archive.unlink()
                # The helper must not lock files in either runtime during the swap.
                shutil.copytree(Path(sys.executable).parent, stage / "helper",
                                ignore=shutil.ignore_patterns("site-packages", "__pycache__", "tcl"))
                shutil.copyfile(Path(__file__).with_name("update_install.py"), stage / "install.py")
            self.stage = stage
            self.state = {"ready": version, "message": f"v{version} 已通过 SHA-256 校验。"}
        except Exception as exc:
            if stage:
                shutil.rmtree(stage, ignore_errors=True)
            if isinstance(exc, requests.RequestException):
                reason = "无法下载更新包或校验文件，请重试或前往 GitHub。"
            elif type(exc) is ValueError:
                reason = str(exc)
            else:
                reason = "无法准备安装，请检查目录权限、磁盘空间和安装包。"
            self.state = {"available": version, "message": reason}

    def install(self, exit_app):
        version = self.state.get("ready")
        if not version or not self.stage:
            raise ValueError("请先下载并校验更新。")
        if sys.platform == "darwin":
            subprocess.Popen(["/usr/bin/open", str(self.stage / f"XMU-Fit-v{version}-{PACKAGE}")])
            return
        proc = subprocess.Popen([str(self.stage / "helper/python.exe"), "-I", "-S", "-B", "install.py",
                                 str(os.getpid()), str(os.getppid())], cwd=self.stage,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        committed = False
        try:
            if proc.stdout.readline().strip() != b"ready":
                raise ValueError("无法启动更新助手，旧版未更改。")
            if exit_app():
                proc.stdin.write(b"install\n")
                committed = True
        finally:
            proc.stdin.close()
            proc.stdout.close()
            if not committed:
                proc.wait(timeout=5)


def unpack_windows(archive, version):
    with zipfile.ZipFile(archive) as package:
        if sum(info.file_size for info in package.infolist()) > 3 * 1024**3:
            raise ValueError("解压大小超出限制。")
        for info in package.infolist():
            name = info.filename
            if (not (name == "XMU-Fit/Fitness.exe" or name.startswith("XMU-Fit/runtime/"))
                    or "\\" in name or ":" in name or ".." in name.split("/")
                    or (info.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError("更新包目录异常。")
        package.extractall(archive.parent)
    root = archive.parent / "XMU-Fit"
    if (not all((root / path).is_file() for path in ("Fitness.exe", "runtime/python/python.exe",
                                                     "runtime/desktop_bridge.py", "runtime/VERSION"))
            or (root / "runtime/VERSION").read_text(encoding="utf-8").strip() != version):
        raise ValueError("更新包不完整或版本不匹配。")


def _safe_notice_url(raw):
    if not isinstance(raw, str):
        return ""
    value = raw.strip()
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in NOTICE_HOSTS:
        return ""
    return value


class NoticeCenter:
    """Fetches optional author-controlled update notices and standalone announcements."""

    def __init__(self, version, state_path=None):
        self.version = version or "0.0.0"
        self.state_path = Path(state_path) if state_path else data_root() / "notice_state.json"
        self._lock = threading.Lock()
        self._checking = False
        self._dismissed = self._load_dismissed()
        self._snoozed = set()
        self._notified = set()
        self._current = None

    def _load_dismissed(self):
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            items = data.get("dismissed", [])
            return [x for x in items if isinstance(x, str) and x][-50:]
        except (OSError, ValueError, TypeError, AttributeError):
            return []

    def _save_dismissed(self):
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps({"dismissed": self._dismissed[-50:]}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    @staticmethod
    def _parse(payload, current_version):
        if not isinstance(payload, dict) or not payload.get("enabled"):
            return None
        notice_id = str(payload.get("id") or "").strip()
        title = str(payload.get("title") or "").strip()
        message = str(payload.get("message") or "").strip()
        if not notice_id or not (title or message):
            return None
        raw_version = str(payload.get("version") or "").strip().removeprefix("v")
        is_update = False
        if raw_version:
            try:
                if version_tuple(raw_version) <= version_tuple(current_version):
                    return None
                is_update = True
            except ValueError:
                return None
        if not title:
            title = f"发现新版本 v{raw_version}" if is_update else "软件公告"
        return {
            "id": notice_id[:80],
            "version": raw_version if is_update else "",
            "is_update": is_update,
            "title": title[:80],
            "message": message[:600],
            "url": _safe_notice_url(payload.get("url", "")),
        }

    def check(self, url=NOTICE_URL):
        with self._lock:
            if self._checking:
                return
            self._checking = True
        threading.Thread(target=self._fetch, args=(url,), daemon=True).start()

    def _fetch(self, url=NOTICE_URL):
        headers = {"User-Agent": f"XMU-Fit/{self.version}", "Cache-Control": "no-cache"}
        try:
            response = requests.get(url, timeout=(4, 8), headers=headers)
            response.raise_for_status()
            parsed = self._parse(response.json(), self.version)
            with self._lock:
                if parsed and parsed["id"] not in self._dismissed and parsed["id"] not in self._snoozed:
                    self._current = parsed
                else:
                    self._current = None
        except (requests.RequestException, ValueError, TypeError, AttributeError):
            pass
        finally:
            with self._lock:
                self._checking = False

    @property
    def active(self):
        with self._lock:
            return dict(self._current) if self._current else None

    def take_tray_alert(self):
        with self._lock:
            if not self._current:
                return None
            nid = self._current["id"]
            if nid in self._notified:
                return None
            self._notified.add(nid)
            return self._current["title"], self._current["message"] or self._current["title"]

    def snooze(self, notice_id=None):
        with self._lock:
            if not self._current:
                return
            if notice_id and self._current["id"] != notice_id:
                return
            self._snoozed.add(self._current["id"])
            self._current = None

    def dismiss(self, notice_id=None):
        with self._lock:
            target = notice_id or (self._current["id"] if self._current else "")
            if not target:
                return
            if target not in self._dismissed:
                self._dismissed.append(target)
                self._dismissed = self._dismissed[-50:]
                self._save_dismissed()
            if self._current and self._current["id"] == target:
                self._current = None

    def open_link(self, notice_id=None):
        with self._lock:
            current = dict(self._current) if self._current else None
        if not current or (notice_id and current["id"] != notice_id):
            raise ValueError("当前公告已失效。")
        url = _safe_notice_url(current.get("url", ""))
        if not url or not webbrowser.open(url):
            raise ValueError("无法打开公告链接。")
