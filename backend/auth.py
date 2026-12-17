import json
import os
import tempfile
from pathlib import Path
import sys
from platform_support import data_root

if sys.platform == 'win32':
    import win32crypt
    import pywintypes

ROOT = data_root() / 'private'
_isolated = {}


def _keychain():
    # Select Apple's backend explicitly. Never fall back to plaintext storage.
    from keyring.backends.macOS import Keyring
    return Keyring()


def _service():
    import hashlib
    return 'cn.xmufit.desktop.' + hashlib.sha256(str(ROOT.resolve()).encode()).hexdigest()[:16]


def load(name):
    if sys.platform == 'darwin':
        if os.environ.get('FITNESS_OFFLINE_STORAGE') == '1':
            return json.loads(_isolated.get((str(ROOT), name), '{}'))
        from keyring.errors import KeyringError
        try:
            return json.loads(_keychain().get_password(_service(), name) or '{}')
        except (KeyringError, ValueError):
            return {}
    try:
        raw = (ROOT / (name + ".bin")).read_bytes()
        return json.loads(win32crypt.CryptUnprotectData(raw, None, None, None, 1)[1])
    except (OSError, ValueError, pywintypes.error):
        return {}


def save(name, data):
    if sys.platform == 'darwin':
        encoded = json.dumps(data)
        if os.environ.get('FITNESS_OFFLINE_STORAGE') == '1':
            _isolated[(str(ROOT), name)] = encoded
        else:
            _keychain().set_password(_service(), name, encoded)
        return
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
    if sys.platform == 'darwin':
        if os.environ.get('FITNESS_OFFLINE_STORAGE') == '1':
            _isolated.pop((str(ROOT), name), None)
        else:
            from keyring.errors import PasswordDeleteError
            try:
                _keychain().delete_password(_service(), name)
            except PasswordDeleteError:
                pass
        return
    (ROOT / (name + ".bin")).unlink(missing_ok=True)

