"""Exercise the installed bundle, with synthetic data and no real account."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

contents = Path(sys.argv[1]) / 'Contents'
backend = contents / 'Resources/backend/controller'
result = subprocess.run([backend, '--ocr-worker'], input=b'', stdout=subprocess.PIPE,
                        timeout=45, check=True)
assert result.stdout.strip() == b'ready', result.stdout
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
assert not data.get('failed'), data
cases = data['cases']
print('Offline UI cases:', len(cases), flush=True)
assert data['ipc'] and len(cases) == 45
assert {(c['width'], c['height']) for c in cases} == {(660,620),(860,760),(1080,800)}
for case in cases:
    assert not case['failures'] and case['minContrast'] >= 4.5, case
assert sum(bool(c.get('sports')) for c in cases) == 9
assert sum(bool(c.get('cancel')) for c in cases) == 3
