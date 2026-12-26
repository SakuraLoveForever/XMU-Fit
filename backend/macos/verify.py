"""Exercise the installed bundle, with synthetic data and no real account."""
import json
import importlib.metadata
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile

contents = Path(sys.argv[1]) / 'Contents'
backend = contents / 'Resources/backend/controller'
result = subprocess.run([backend, '--ocr-worker'], input=b'', stdout=subprocess.PIPE,
                        timeout=45, check=True)
assert result.stdout.strip() == b'ready', result.stdout
print('OCR worker ready', flush=True)
result = subprocess.run([backend, '--event-worker'], timeout=20, check=True,
                        input=json.dumps(dict(hook='', secret='', text='offline verification', expires_at=0)),
                        text=True, encoding='utf-8', stdout=subprocess.PIPE)
assert result.stdout == 'expired', result.stdout
print('Bundled event worker rejected expired notification without sending', flush=True)
actions = [
    dict(action='runtime_save', values=dict(close_to_tray=True)),
    dict(action='window_close'), dict(action='app_activate'), dict(action='app_exit'),
]
result = subprocess.run([backend, '--offline'], timeout=40, check=True,
                        input=''.join(json.dumps(item) + '\n' for item in actions),
                        text=True, encoding='utf-8', stdout=subprocess.PIPE)
saved, hidden, reopened, closed = map(json.loads, result.stdout.splitlines())
assert saved['offline'] and saved['runtime']['platform'] == 'darwin'
with (contents / 'Info.plist').open('rb') as stream:
    version = plistlib.load(stream)['CFBundleShortVersionString']
system_version = subprocess.check_output(['sw_vers', '-productVersion'], text=True).strip()
startup_log = saved['logs']['all']
assert f'软件启动 version={version} Python=' in startup_log, startup_log
assert f'macOS={system_version}' in startup_log and ' Windows=' not in startup_log, startup_log
for package in ('requests', 'pillow', 'ddddocr', 'onnxruntime'):
    assert f'依赖 {package}={importlib.metadata.version(package)}' in startup_log, startup_log
print('Installed startup diagnostics verified:', version, 'macOS', system_version, 'four dependency versions', flush=True)
assert not hidden['ui']['visible'], hidden['runtime']['status']
assert reopened['ui']['visible'] and closed['closed']
print('Menu bar registration, restore and exit passed', flush=True)
if 'FITNESS_SCREENSHOTS' in os.environ:
    screenshots = Path(os.environ['FITNESS_SCREENSHOTS'])
    screenshots.mkdir(parents=True, exist_ok=False)
with subprocess.Popen([contents / 'MacOS/fitness', '--verify']) as proc:
    try:
        code = proc.wait(timeout=120)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise
report = Path(tempfile.gettempdir()) / f'fitness-{proc.pid}.json'
assert code == 0 and report.exists(), (code, report)
data = json.loads(report.read_text())
report.unlink()
cases = data.get('cases', [])
sizes = {(c['width'], c['height']) for c in cases}
print('Offline UI cases:', len(cases), 'CSS viewports:', sorted(sizes), flush=True)
for case in cases:
    if case['failures']:
        print(case['name'], case['width'], case['failures'], flush=True)
assert not data.get('failed'), data.get('failed')
assert data['ipc'] and len(cases) == 45
assert sizes == {(660,620),(860,760),(1080,800)}, sizes
for case in cases:
    assert not case['failures'] and case['minContrast'] >= 4.5, case
assert sum(bool(c.get('sports')) for c in cases) == 9
assert sum(bool(c.get('cancel')) for c in cases) == 3
assert [c['planPickers'] for c in cases if c['name']=='plan'] == [True]*3
assert [c['pickers'] for c in cases if c['name']=='policy'] == [True]*3

if 'FITNESS_SCREENSHOTS' in os.environ:
    from PIL import Image
    pages = 'home plan queue orders stats logs policy notifications account'.split()
    thumbnails = set()
    for page in pages:
        with Image.open(screenshots / f'{page}.png') as image:
            assert image.format == 'PNG' and image.width >= 1080 and image.height >= 800, image.size
            sample = image.convert('RGB').resize((128, 96))
            assert len(set(sample.getdata())) > 100, f'Empty snapshot: {page}'
            thumbnails.add(sample.tobytes())
            print('WebKit snapshot:', page, image.size)
    assert len(thumbnails) == len(pages), 'Repeated page snapshots'
