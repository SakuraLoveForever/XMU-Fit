"""Check the copied application metadata and native architectures before launch."""
from pathlib import Path
import plistlib
import subprocess
import sys

app = Path(sys.argv[1])
version = sys.argv[2]
contents = app / 'Contents'
with (contents / 'Info.plist').open('rb') as stream:
    info = plistlib.load(stream)
assert info['CFBundleShortVersionString'] == version, info
assert info['CFBundleVersion'] == version, info
assert info['LSMinimumSystemVersion'] == '15.0', info
assert info['CFBundleIdentifier'] == 'cn.xmufit.desktop', info
for relative in ('MacOS/fitness', 'Resources/backend/controller'):
    executable = contents / relative
    architecture = subprocess.check_output(['lipo', '-archs', executable], text=True).strip()
    assert architecture == 'arm64', (relative, architecture)
    print('Installed executable:', relative, architecture, flush=True)
print('Installed bundle version:', version, 'minimum macOS:', info['LSMinimumSystemVersion'], flush=True)
