"""Plan one version for both builds and publish only verified release assets."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "desktop/src-tauri"
CONFIG = TAURI / "tauri.conf.json"
CHANGELOG = Path("CHANGELOG.md")
VERSION = ROOT / "VERSION"
VERSION_PATTERN = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"


def read_version():
    version = VERSION.read_text(encoding="utf-8").strip()
    if not re.fullmatch(VERSION_PATTERN, version):
        raise ValueError("VERSION must contain MAJOR.MINOR.PATCH")
    return version


def output(*args):
    return subprocess.check_output(args, text=True, encoding="utf-8").strip()


def plan(base, tags, current):
    def versions(values):
        return [tuple(map(int, tag[1:].split("."))) for tag in values
                if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag)]

    # A rebuild must never invent a patch version or overwrite an existing tag.
    version = tuple(map(int, base.split(".")))
    latest = max(versions(tags), default=(-1, -1, -1))
    return base, not versions(current) and version > latest


def stamp(version):
    config_text = CONFIG.read_bytes().decode("utf-8")
    old = json.loads(config_text)["version"]
    replacements = {}
    for name, prefix in (("Cargo.toml", "[package]"), ("Cargo.lock", 'name = "fitness"')):
        path = TAURI / name
        text = path.read_bytes().decode("utf-8")
        start = text.index(prefix)
        line = f'version = "{old}"'
        if line not in text[start:].splitlines()[:4]:
            raise ValueError(f"Unexpected package version in {path}")
        replacements[path] = text[:start] + text[start:].replace(line, f'version = "{version}"', 1)
    replacements[CONFIG] = re.sub(r'("version"\s*:\s*)"[^"]*"', rf'\g<1>"{version}"', config_text, count=1)
    if old != version:
        for path, value in replacements.items():
            path.write_bytes(value.encode("utf-8"))


def assets(folder, version, *, require_macos=False):
    paths = []
    platforms = ["Windows-x64.zip"]
    mac_package = folder / f"XMU-Fit-v{version}-macOS-arm64.dmg"
    if require_macos or mac_package.exists():
        platforms.append("macOS-arm64.dmg")
    for platform in platforms:
        name = f"XMU-Fit-v{version}-{platform}"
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


def release_notes(version, repo, *, include_macos=True):
    changes, previous = version_changes(version)
    tag = "v" + version
    comparison = (f"\n\n[查看与 {previous} 的完整差异](https://github.com/{repo}/compare/{previous}...{tag})"
                  if previous else "")
    mac_installation = ("\n- **Apple Silicon · macOS 15+**　退出旧版，将 DMG 中的 **XMU Fit** 拖入「应用程序」。启动后从顶部 FIT 菜单选择「打开网页版」，即可通过默认浏览器使用同一后台。当前使用临时签名，未经 Apple 公证，首次打开可能受系统限制。"
                        if include_macos else "")
    checksum = "两个安装包分别附有 SHA-256 校验文件。" if include_macos else "Windows 安装包附有 SHA-256 校验文件。"
    mac_guide = (f" · [Mac 安装说明](https://github.com/{repo}/blob/{tag}/backend/macos/README.md)"
                 if include_macos else "")
    return f"""## 本次更新

{changes}{comparison}

## 下载与安装

- **Windows 10 / 11 x64**　下载 ZIP 并完整解压。双击 `Fitness.exe` 启动，请保留同目录的运行组件。{mac_installation}

{checksum}自动化测试使用离线数据，未执行真实预约。

[使用说明](https://github.com/{repo}/blob/{tag}/README.md){mac_guide}"""


def publish(version):
    files = assets(Path("packages"), version)
    sha = os.environ["GITHUB_SHA"]
    repo = os.environ["GITHUB_REPOSITORY"]
    if output("gh", "api", f"repos/{repo}/git/ref/heads/main", "--jq", ".object.sha") != sha:
        print("A newer commit is on main. Skipping this release.")
        return
    tag = "v" + version
    has_macos = any(path.name.endswith("-macOS-arm64.dmg") for path in files)
    notes = release_notes(version, repo, include_macos=has_macos)
    title = f"XMU Fit {tag} · Windows 与 macOS" if has_macos else f"XMU Fit {tag} · Windows"
    subprocess.run(["gh", "release", "create", tag, *files, "--repo", repo,
                    "--target", sha, "--latest", "--title", title,
                    "--notes", notes], check=True)
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
            stream.write("published=true\n")


def update_notice(version, repo):
    """Build the plain-text summary accepted by existing NoticeCenter clients."""
    changes, _ = version_changes(version)
    points = []
    for line in changes.splitlines():
        if not line.startswith("- "):
            continue
        text = line[2:].strip()
        bold = re.match(r"\*\*(.+?)\*\*", text)
        text = bold[1] if bold else re.split(r"[。！？]", text, maxsplit=1)[0]
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
        text = text.replace("`", "").strip("。 ")
        if text:
            points.append(text)
    # Use complete short titles or sentences. Long entries stay in the full
    # release notes rather than getting cut in the middle of a sentence.
    brief = [point for point in points if len(point) <= 80][:6]
    message = "本次更新\n" + "\n".join(f"• {point}" for point in brief)
    if len(brief) < len(points):
        message += "\n更多改进请查看更新详情。"
    return dict(id="v" + version, enabled=True, version=version,
                title=f"发现新版本 v{version}", message=message,
                url=f"https://github.com/{repo}/releases/tag/v{version}")


def github_json(repo, path, *, method="GET", payload=None):
    args = ["gh", "api", "--method", method, f"repos/{repo}/{path}"]
    kwargs = dict(check=True, text=True, encoding="utf-8", capture_output=True)
    if payload is not None:
        args += ["--input", "-"]
        kwargs["input"] = json.dumps(payload, ensure_ascii=False)
    result = subprocess.run(args, **kwargs)
    return json.loads(result.stdout) if result.stdout.strip() else None


def announce(version):
    """Publish an announcement only after the downloadable release is public."""
    repo = os.environ["GITHUB_REPOSITORY"]
    notice = update_notice(version, repo)
    latest = github_json(repo, "releases/latest")
    if latest.get("draft") or latest.get("prerelease") or not latest.get("published_at"):
        raise ValueError("Update announcements require a public stable release")
    tag = latest.get("tag_name", "")
    if tag != "v" + version:
        if re.fullmatch("v" + VERSION_PATTERN, tag) and tuple(map(int, tag[1:].split("."))) > tuple(map(int, version.split("."))):
            print("A newer release is available. Skipping this announcement.")
            return
        raise ValueError("The requested version is not the latest public release")
    required = {f"XMU-Fit-v{version}-Windows-x64{suffix}" for suffix in (".zip", ".sha256")}
    available = {asset.get("name") for asset in latest.get("assets", [])
                 if asset.get("state") == "uploaded" and asset.get("size", 0) > 0}
    if not required <= available:
        raise ValueError("The release download and checksum must exist before announcing")
    path = "contents/docs/update-notice.json"
    current = github_json(repo, path + "?ref=main")
    previous = json.loads(base64.b64decode(current["content"]).decode("utf-8"))
    old_version = str(previous.get("version") or "").removeprefix("v")
    if old_version and not re.fullmatch(VERSION_PATTERN, old_version):
        raise ValueError("Cannot safely compare the existing announcement version")
    if old_version and tuple(map(int, old_version.split("."))) > tuple(map(int, version.split("."))):
        print("A newer announcement is available. Skipping this announcement.")
        return
    if previous != notice:
        content = json.dumps(notice, ensure_ascii=False, indent=2) + "\n"
        # The file SHA makes a concurrent update fail instead of overwriting it.
        github_json(repo, path, method="PUT", payload=dict(
            branch="main", sha=current["sha"],
            message=f"docs: 发布 v{version} 客户端更新公告 [skip release]",
            content=base64.b64encode(content.encode("utf-8")).decode("ascii")))
    # GITHUB_TOKEN commits do not start Pages automatically. Explicitly build
    # the existing legacy main/docs site, including on an idempotent retry.
    github_json(repo, "pages/builds", method="POST")
    print(f"Update announcement v{version} saved; GitHub Pages build requested.")


if __name__ == "__main__":
    args = sys.argv[1:]
    version = read_version()
    if args == ["plan"]:
        version, release = plan(version, output("git", "tag", "--list").splitlines(),
                                output("git", "tag", "--points-at", "HEAD").splitlines())
        print("version=" + version)
        print("publish=" + str(release).lower())
    elif args == ["version"]:
        if json.loads(CONFIG.read_text(encoding="utf-8"))["version"] != version:
            raise SystemExit("Run python .github/release.py stamp before building")
        print(version)
    elif args in (["stamp"], ["stamp", version]):
        stamp(version)
    elif args == ["publish", version]:
        publish(version)
    elif args == ["announce", version]:
        announce(version)
    elif args and args[0] == "notes":
        include_macos = args[-1] == "--include-macos"
        preview = args[:-1] if include_macos else args
        if not (preview == ["notes"] or (len(preview) == 2 and re.fullmatch(VERSION_PATTERN, preview[1]))):
            raise SystemExit("Expected notes [VERSION] [--include-macos]")
        print(release_notes(preview[1] if len(preview) == 2 else version,
                            os.environ.get("GITHUB_REPOSITORY", "SakuraLoveForever/XMU-Fit"),
                            include_macos=include_macos))
    else:
        raise SystemExit("Expected plan, version, stamp [VERSION], publish VERSION, announce VERSION or notes [VERSION] [--include-macos]; stamp/publish/announce must match VERSION")
