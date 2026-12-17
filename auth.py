import json
import os
import tempfile
from pathlib import Path
import win32crypt
import pywintypes

ROOT = Path(os.environ["LOCALAPPDATA"]) / "Fitness" / "private"


def load(name):
    try:
        raw = (ROOT / (name + ".bin")).read_bytes()
        return json.loads(win32crypt.CryptUnprotectData(raw, None, None, None, 1)[1])
    except (OSError, ValueError, pywintypes.error):
        return {}


def save(name, data):
    ROOT.mkdir(exist_ok=True, parents=True)
    raw = win32crypt.CryptProtectData(json.dumps(data).encode(), None, None, None, None, 1)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as f:
            temporary = f.name
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, ROOT / (name + ".bin"))
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)


def clear(name):
    """删除当前用户加密数据；不影响预约防重数据库。"""
    (ROOT / (name + ".bin")).unlink(missing_ok=True)

