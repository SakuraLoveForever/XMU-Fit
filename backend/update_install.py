"""Windows portable update helper. Runs outside both runtimes after explicit approval."""
import os
from pathlib import Path
import subprocess
import sys
import time


def replace_installation(stage, launch):
    root = stage.parent
    backup = stage / "previous"
    backup.mkdir()
    moved = []
    try:
        for name in ("Fitness.exe", "runtime"):
            for src, dst in ((root / name, backup / name), (stage / "XMU-Fit" / name, root / name)):
                src.rename(dst)
                moved.append((src, dst))
        launch(root)
    except OSError:
        for src, dst in reversed(moved):
            dst.rename(src)
        raise


def launch(root):
    # Never pass the old runtime environment to the new application.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FITNESS_", "PYTHON", "TCL_", "TK_"))}
    subprocess.Popen([str(root / "Fitness.exe")], cwd=root, env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    stage = Path.cwd()
    handles = [kernel.OpenProcess(0x100000, False, int(pid)) for pid in sys.argv[1:]]
    if len(handles) != 2 or not all(handles):
        return 1
    print("ready", flush=True)
    if sys.stdin.readline().strip() != "install":
        return 0
    try:
        for handle in handles:
            if kernel.WaitForSingleObject(handle, 60000) != 0:
                raise TimeoutError("等待旧版退出超时")
        for attempt in range(10):
            try:
                replace_installation(stage, launch)
                return 0
            except PermissionError:
                # Retry only if the previous installation was fully restored.
                (stage / "previous").rmdir()
                if attempt == 9:
                    raise
                time.sleep(0.5)
    except OSError as exc:
        ctypes.windll.user32.MessageBoxW(None, f"更新未完成，请检查文件占用。\n{stage}\n{exc}", "XMU Fit", 16)
        return 1


if __name__ == "__main__":
    sys.exit(main())
