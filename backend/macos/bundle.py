"""Assemble an arm64 application with a relocatable Python controller."""
import json
from pathlib import Path
import plistlib
import subprocess
import sys

from PIL import Image

root = Path(__file__).resolve().parents[2]
contents, work = (Path(value).resolve() for value in sys.argv[1:])
resources = contents / 'Resources'
config = json.loads((root / 'desktop/src-tauri/tauri.conf.json').read_text())
with (contents / 'Info.plist').open('wb') as stream:
    plistlib.dump(dict(
        CFBundleName='XMU Fit', CFBundleDisplayName='XMU Fit',
        CFBundleExecutable='fitness', CFBundleIdentifier=config['identifier'],
        CFBundleShortVersionString=config['version'], CFBundleVersion=config['version'],
        CFBundlePackageType='APPL', CFBundleIconFile='Fitness.icns',
        LSMinimumSystemVersion='15.0', NSHighResolutionCapable=True,
    ), stream)
Image.open(root / 'desktop/src-tauri/icon.png').save(resources / 'Fitness.icns')


# runpy loads the Tk application and QR login scripts as data. Have PyInstaller
# also analyze their imports, including any future changes to those scripts.
imports = []
metadata = [argument for name in ('requests', 'pillow', 'ddddocr', 'onnxruntime')
            for argument in ('--copy-metadata', name)]
for name in ('app', 'login'):
    module = f'fitness_{name}'
    source = root / f'backend/{name}.pyw'
    (work / f'{module}.py').write_bytes(source.read_bytes())
    imports.extend(['--hidden-import', module, '--add-data', f'{source}:.'])
subprocess.run([
    sys.executable, '-m', 'PyInstaller', '--onedir', '--name', 'controller',
    '--target-arch', 'arm64', '--distpath', str(work / 'dist'),
    '--workpath', str(work / 'build'), '--specpath', str(work),
    '--paths', str(work), '--paths', str(root / 'backend'),
    '--collect-all', 'ddddocr', '--collect-all', 'cryptography', '--hidden-import', 'keyring.backends.macOS',
    '--add-data', f'{root / "VERSION"}:.', *metadata,
    '--add-data', f'{root / "desktop/web"}:desktop/web', *imports, str(root / 'backend/macos/entry.py'),
], check=True)
subprocess.run(['ditto', work / 'dist/controller', resources / 'backend'], check=True)
