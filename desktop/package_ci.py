"""Collect redistribution notices and assemble the existing Windows layout."""
import hashlib
import shutil
import tempfile
import time
from pathlib import Path
import subprocess
import sys
import tomllib
import zipfile


def notices():
    texts = {}

    def collect(folder, name):
        for file in sorted(folder.iterdir()):
            if file.is_file() and file.name.lower().startswith(('license', 'notice', 'copying', 'licence')):
                try:
                    body = file.read_text(encoding='utf-8').strip()
                except UnicodeDecodeError:
                    continue
                if body:
                    texts.setdefault(body, set()).add(name)

    for name in ('react', 'react-dom', 'scheduler', 'lucide-react', 'qrcode.react', '@tauri-apps/api'):
        collect(Path('desktop/node_modules') / name, name)
    registry = Path.home() / '.cargo/registry/src'
    for package in tomllib.loads(Path('desktop/src-tauri/Cargo.lock').read_text(encoding='utf-8'))['package']:
        name = package['name'] + '-' + package['version']
        for folder in registry.glob('*/' + name):
            collect(folder, name)
    import importlib.metadata
    if sys.platform == 'darwin':
        for dist in importlib.metadata.distributions():
            for item in dist.files or ():
                if '.dist-info/' in str(item) and item.name.lower().startswith(('license', 'notice', 'copying')):
                    body = Path(dist.locate_file(item)).read_text(encoding='utf-8', errors='replace').strip()
                    if body:
                        texts.setdefault(body, set()).add(dist.name)
    return '\n\n'.join(' / '.join(sorted(names)) + '\n' + '-' * 70 + '\n' + body
                       for body, names in texts.items())


def copy_python(target):
    """Use the base interpreter, never the non-relocatable venv redirector."""
    base = Path(sys.base_prefix)
    site = Path(sys.prefix) / "Lib/site-packages"
    if base == Path(sys.prefix) or sys.maxsize <= 2**32:
        raise RuntimeError("Build with the project x64 virtual environment")
    target.mkdir()
    for path in [base / "python.exe", base / "LICENSE.txt", *base.glob("python*.dll"),
                 *base.glob("vcruntime*.dll")]:
        shutil.copy2(path, target)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pdb", "test", "tests",
                                    "site-packages", "ensurepip", "idlelib", "turtledemo")
    for folder in ("Lib", "DLLs", "tcl"):
        shutil.copytree(base / folder, target / folder, ignore=ignore)
    # Never include unrelated tools or credentials from the build environment.
    modules = set("certifi charset_normalizer cv2 ddddocr flatbuffers google idna numpy numpy.libs "
                  "onnxruntime packaging PIL pythoncom.py pywin32.pth pywin32_system32 requests "
                  "urllib3 win32 win32com win32comext cryptography cffi pycparser".split())
    dest = target / "Lib/site-packages"
    dest.mkdir()
    for name in sorted(modules):
        path = site / name
        if path.is_dir():
            shutil.copytree(path, dest / name, ignore=ignore)
        else:
            shutil.copy2(path, dest)
    for path in site.glob("_cffi_backend*.pyd"):
        shutil.copy2(path, dest)
    for dist in site.glob("*.dist-info"):
        if dist.name.split("-")[0].lower() in modules | {"pillow", "protobuf", "pywin32", "opencv_python", "cryptography", "cffi", "pycparser"}:
            shutil.copytree(dist, dest / dist.name, ignore=ignore)


def stage_windows(folder):
    runtime = folder / "runtime"
    runtime.mkdir(parents=True)
    shutil.copy2("desktop/src-tauri/target/release/fitness.exe", folder / "Fitness.exe")
    for name in ("desktop_bridge.py", "VERSION", "LICENSE.upstream", "LICENSE.ddddocr"):
        shutil.copy2(name, runtime)
    for pattern in ("backend/*.py", "backend/*.pyw", "backend/windows/*.py",
                    "backend/windows/tray.ico", "backend/xdty_booking/*/*.py",
                    "desktop/web/index.html", "desktop/web/assets/*", "desktop/src-tauri/icon.png"):
        for path in Path().glob(pattern):
            (runtime / path.parent).mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, runtime / path)
    (runtime / "THIRD-PARTY-NOTICES.txt").write_text(notices(), encoding="utf-8")
    copy_python(runtime / "python")
    # Fail before publishing if Tk, native DLLs, the controller or OCR imports are missing.
    subprocess.run([str((runtime / "python/python.exe").resolve()), "-E", "-s", "-B", "-c",
                    "import sys, pathlib, tkinter, win32crypt, cv2, ddddocr, onnxruntime, desktop_bridge, cryptography; "
                    "assert pathlib.Path(sys.prefix).resolve() == pathlib.Path('python').resolve(); "
                    "assert pathlib.Path('desktop/web/index.html').is_file(); "
                    "root=tkinter.Tk();root.withdraw();root.destroy()"], cwd=runtime, check=True, timeout=60)


def windows():
    import win32api
    version = Path("VERSION").read_text().strip()
    info = win32api.GetFileVersionInfo("desktop/src-tauri/target/release/fitness.exe", chr(92))
    ms, ls = info["ProductVersionMS"], info["ProductVersionLS"]
    if version != f"{ms >> 16}.{ms & 65535}.{ls >> 16}":
        raise RuntimeError("Recompile Fitness.exe after stamping VERSION")
    release = Path("release")
    packages = release / "packages"
    packages.mkdir(parents=True, exist_ok=True)
    staging_root = Path(".publish")
    staging_root.mkdir(exist_ok=True)
    dest = release / "Windows"
    with tempfile.TemporaryDirectory(dir=staging_root, prefix="stage-") as tmp:
        stage = Path(tmp) / "Windows"
        stage_windows(stage)
        package = Path(tmp) / f"XMU-Fit-v{version}-Windows-x64.zip"
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
            for path in sorted(stage.rglob("*")):
                if path.is_file():
                    archive.write(path, Path("XMU-Fit") / path.relative_to(stage))
        with zipfile.ZipFile(package) as archive:
            if archive.testzip() is not None:
                raise RuntimeError("ZIP integrity check failed")
        with package.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        checksum = package.with_suffix(".sha256")
        checksum.write_text(f"{digest}  {package.name}\n", encoding="ascii")
        # Preserve the previous installation outside the end-user directory.
        previous = None
        in_place = False
        if dest.exists():
            if not (dest / "runtime/VERSION").is_file():
                raise RuntimeError("Unrecognized release/Windows directory; refusing to replace")
            previous = Path(".publish") / ("Windows-" + time.strftime("%Y%m%d-%H%M%S"))
            previous.parent.mkdir(exist_ok=True)
            try:
                dest.rename(previous)
            except PermissionError as exc:
                # A directory handle (e.g. open Explorer/IDE) blocks renaming release/Windows
                # even when Fitness is closed. Verify binaries are unlocked before mirroring in place.
                for probe in (dest / "Fitness.exe", dest / "runtime/python/python.exe"):
                    if probe.exists():
                        try:
                            with probe.open("r+b"):
                                pass
                        except OSError:
                            raise RuntimeError("请先完全退出 Fitness（包括系统托盘），再重新打包到 release/Windows。") from exc
                in_place = True
                previous = None
        if in_place:
            staged_files = {p.relative_to(stage) for p in stage.rglob("*") if p.is_file()}
            for rel in sorted(staged_files):
                target = dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(stage / rel, target)
            for existing in sorted(dest.rglob("*"), reverse=True):
                rel = existing.relative_to(dest)
                if existing.is_file() and rel not in staged_files:
                    existing.unlink()
                elif existing.is_dir() and not (stage / rel).is_dir():
                    try:
                        existing.rmdir()
                    except OSError:
                        pass
        else:
            try:
                stage.rename(dest)
            except OSError:
                if previous:
                    previous.rename(dest)
                raise
            if previous and previous.exists():
                shutil.rmtree(previous, ignore_errors=True)
        package.replace(packages / package.name)
        checksum.replace(packages / checksum.name)
        print(dest / "Fitness.exe", packages / package.name, digest)


if __name__ == '__main__':
    if sys.platform == 'darwin':
        Path(sys.argv[1]).write_text(notices(), encoding='utf-8')
    else:
        windows()
