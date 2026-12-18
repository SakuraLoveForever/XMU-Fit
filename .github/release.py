"""Plan one version for both builds and publish only verified release assets."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


TAURI = Path("desktop/src-tauri")
CONFIG = TAURI / "tauri.conf.json"
CHANGELOG = Path("CHANGELOG.md")
PACKAGES = ("XMU-Fit-Windows-x64.zip", "XMU-Fit-macOS-arm64.dmg")


def output(*args):
    return subprocess.check_output(args, text=True, encoding="utf-8").strip()


def plan(base, tags, current):
    def versions(values):
        return [tuple(map(int, tag[1:].split("."))) for tag in values
                if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag)]

    existing = versions(current)
    version = tuple(map(int, base.split(".")))
    latest = max(versions(tags), default=(0, 0, 0))
    if existing:
        version = max(existing)
    elif latest >= version:
        version = (*latest[:2], latest[2] + 1)
    return ".".join(map(str, version)), not existing


def stamp(version):
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    old = config["version"]
    for name, prefix in (("Cargo.toml", "[package]"), ("Cargo.lock", 'name = "fitness"')):
        path = TAURI / name
        text = path.read_text(encoding="utf-8")
        start = text.index(prefix)
        line = f'version = "{old}"'
        if line not in text[start:].splitlines()[:4]:
            raise ValueError(f"Unexpected package version in {path}")
        path.write_text(text[:start] + text[start:].replace(line, f'version = "{version}"', 1),
                        encoding="utf-8", newline="\n")
    config["version"] = version
    CONFIG.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")


def assets(folder):
    paths = []
    for name in PACKAGES:
        package = folder / name
        checksum = package.with_suffix(".sha256")
        with package.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if not package.stat().st_size or checksum.read_text().split() != [digest, name]:
            raise ValueError(f"Invalid checksum for {name}")
        paths.extend((package, checksum))
    return paths


def version_changes(version):
    """Read the exact authored version, without borrowing another release's notes."""
    text = CHANGELOG.read_text(encoding="utf-8-sig")
    sections = list(re.finditer(r"^## (v[0-9]+\.[0-9]+\.[0-9]+)\s*$", text, re.M))
    tags = [section[1] for section in sections]
    if len(set(tags)) != len(tags):
        raise ValueError("CHANGELOG.md contains duplicate versions")
    tag = "v" + version
    if tag not in tags:
        raise ValueError(f"Missing release notes for {tag} in CHANGELOG.md")
    index = tags.index(tag)
    start = sections[index].end()
    # Any second-level heading terminates this release, including Unreleased.
    end = re.search(r"^## ", text[start:], re.M)
    changes = text[start:start + end.start() if end else len(text)].strip()
    if (not re.search(r"^### (?:新增功能|改进|修复)\s*$", changes, re.M)
            or not re.search(r"^- \S.+", changes, re.M)
            or re.search(r"\b(?:TODO|TBD|FIXME)\b|待补充|待填写|占位|^\s*-\s*(?:\.{3}|…)\s*$", changes, re.I | re.M)):
        raise ValueError(f"Empty or placeholder release notes for {tag}")
    previous = tags[index + 1] if index + 1 < len(tags) else None
    return changes, previous


def release_notes(version, repo):
    changes, previous = version_changes(version)
    tag = "v" + version
    comparison = (f"\n\n[查看与 {previous} 的完整差异](https://github.com/{repo}/compare/{previous}...{tag})"
                  if previous else "")
    return f"""## 本次更新

{changes}{comparison}

## 下载与安装

- **Windows 10 / 11 x64**　下载 ZIP 并完整解压。首次使用安装 Python 3.14 x64，运行 `setup.ps1`，再双击启动脚本。
- **Apple Silicon · macOS 15+**　退出旧版，将 DMG 中的 **XMU Fit** 和 **XMU Fit 网页版** 一起拖入「应用程序」。双击网页版或从顶部 FIT 菜单选择「打开网页版」，即可通过默认浏览器使用同一后台。当前使用临时签名，未经 Apple 公证，首次打开可能受系统限制。

两个安装包分别附有 SHA-256 校验文件。自动化测试使用离线数据，未执行真实预约。

[使用说明](https://github.com/{repo}/blob/{tag}/README.md) · [Mac 安装说明](https://github.com/{repo}/blob/{tag}/backend/macos/README.md)"""


def publish(version):
    files = assets(Path("packages"))
    sha = os.environ["GITHUB_SHA"]
    repo = os.environ["GITHUB_REPOSITORY"]
    if output("gh", "api", f"repos/{repo}/git/ref/heads/main", "--jq", ".object.sha") != sha:
        print("A newer commit is on main. Skipping this release.")
        return
    tag = "v" + version
    notes = release_notes(version, repo)
    subprocess.run(["gh", "release", "create", tag, *files, "--repo", repo,
                    "--target", sha, "--latest", "--title", f"XMU Fit {tag} · Windows 与 macOS",
                    "--notes", notes], check=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["plan"]:
        version, release = plan(json.loads(CONFIG.read_text(encoding="utf-8"))["version"],
                                output("git", "tag", "--list").splitlines(),
                                output("git", "tag", "--points-at", "HEAD").splitlines())
        print("version=" + version)
        print("publish=" + str(release).lower())
    elif len(sys.argv) == 3 and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", sys.argv[2]):
        if sys.argv[1] == "notes":
            print(release_notes(sys.argv[2], os.environ.get("GITHUB_REPOSITORY", "SakuraLoveForever/XMU-Fit")))
        else:
            {"stamp": stamp, "publish": publish}[sys.argv[1]](sys.argv[2])
    else:
        raise SystemExit("Expected plan, stamp VERSION, publish VERSION or notes VERSION")
