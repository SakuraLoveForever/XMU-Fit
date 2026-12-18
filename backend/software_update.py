"""User-initiated release check. Only the system browser downloads packages."""
import re
import sys
import threading
import webbrowser

import requests

REPO = "SakuraLoveForever/XMU-Fit"
PACKAGE = "macOS-arm64.dmg" if sys.platform == "darwin" else "Windows-x64.zip"


def version_tuple(version):
    if not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", version):
        raise ValueError("invalid version")
    return tuple(map(int, version.split(".")))


class UpdateCheck:
    def __init__(self, version):
        self.version = version
        self.state = {}

    def check(self):
        if not self.state.get("checking"):
            self.state = {"checking": True, "message": "正在查询 GitHub Releases…"}
            threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self):
        try:
            response = requests.get(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=(4, 8))
            response.raise_for_status()
            data = response.json()
            latest = data["tag_name"].removeprefix("v")
            if version_tuple(latest) <= version_tuple(self.version):
                self.state = {"message": "已是最新版本。"}
            elif any(a["name"] == f"XMU-Fit-v{latest}-{PACKAGE}" for a in data["assets"]):
                self.state = {"available": latest, "message": "下载后请退出旧版再安装。"}
            else:
                self.state = {"message": "新版本尚未提供此平台的安装包。"}
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            self.state = {"message": "无法查询更新，请检查网络后重试。"}

    def download(self):
        version = self.state.get("available")
        if not version or not webbrowser.open(
                f"https://github.com/{REPO}/releases/download/v{version}/XMU-Fit-v{version}-{PACKAGE}"):
            raise ValueError("无法下载，请重新检查更新或检查默认浏览器。")
