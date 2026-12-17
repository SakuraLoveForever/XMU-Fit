"""Assemble an arm64 application with a relocatable Python controller."""
import json
from pathlib import Path
import plistlib
import subprocess
import sys

from PIL import Image

contents, work = map(Path, sys.argv[1:])
resources = contents / 'Resources'
config = json.loads(Path('desktop/src-tauri/tauri.conf.json').read_text())
with (contents / 'Info.plist').open('wb') as stream:
    plistlib.dump(dict(
        CFBundleName='XMU Fit', CFBundleDisplayName='XMU Fit',
        CFBundleExecutable='fitness', CFBundleIdentifier=config['identifier'],
        CFBundleShortVersionString=config['version'], CFBundleVersion=config['version'],
        CFBundlePackageType='APPL', CFBundleIconFile='Fitness.icns',
        LSMinimumSystemVersion='15.0', NSHighResolutionCapable=True,
    ), stream)
Image.open('desktop/src-tauri/icon.png').save(resources / 'Fitness.icns')

# Keep a single copy of Python, the OCR model and frontend in the main app.
launcher = contents.parents[1] / 'XMU Fit 网页版.app/Contents'
(launcher / 'MacOS').mkdir(parents=True)
(launcher / 'Resources').mkdir()
with (launcher / 'Info.plist').open('wb') as stream:
    plistlib.dump(dict(
        CFBundleName='XMU Fit 网页版', CFBundleDisplayName='XMU Fit 网页版',
        CFBundleExecutable='open-web', CFBundleIdentifier=config['identifier'] + '.web',
        CFBundleShortVersionString=config['version'], CFBundleVersion=config['version'],
        CFBundlePackageType='APPL', CFBundleIconFile='Fitness.icns',
        LSMinimumSystemVersion='15.0', LSUIElement=True,
    ), stream)
(launcher / 'Resources/Fitness.icns').write_bytes((resources / 'Fitness.icns').read_bytes())
subprocess.run(['xcrun', 'clang', '-arch', 'arm64', '-fobjc-arc', '-framework', 'AppKit',
                'backend/macos/web_launcher.m', '-o', launcher / 'MacOS/open-web'], check=True)

# runpy loads the Tk application and QR login scripts as data. Have PyInstaller
# also analyze their imports, including any future changes to those scripts.
imports = []
for name in ('app', 'login'):
    module = f'fitness_{name}'
    (work / f'{module}.py').write_bytes(Path(f'backend/{name}.pyw').read_bytes())
    imports.extend(['--hidden-import', module, '--add-data', f'backend/{name}.pyw:.'])
subprocess.run([
    sys.executable, '-m', 'PyInstaller', '--onedir', '--name', 'controller',
    '--target-arch', 'arm64', '--distpath', str(work / 'dist'),
    '--workpath', str(work / 'build'), '--specpath', str(Path.cwd()),
    '--paths', str(work), '--paths', str(Path.cwd() / 'backend'),
    '--collect-all', 'ddddocr', '--hidden-import', 'keyring.backends.macOS',
    '--add-data', 'desktop/web:desktop/web', *imports, 'backend/macos/entry.py',
], check=True)
subprocess.run(['ditto', work / 'dist/controller', resources / 'backend'], check=True)
