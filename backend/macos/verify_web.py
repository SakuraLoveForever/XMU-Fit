"""Test the installed desktop and browser modes using one isolated profile per scenario."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

folder, check = map(Path, sys.argv[1:])
desktop = folder / 'XMU Fit.app/Contents/MacOS/fitness'
local = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def open_web(profile):
    env = dict(os.environ, FITNESS_WEB_TEST_DIR=str(profile), FITNESS_OFFLINE_STORAGE='1')
    env['FITNESS_OPEN_BROWSER'] = '1'
    return subprocess.Popen([desktop], env=env)


def launch(profile, count):
    proc = open_web(profile)
    try:
        assert proc.wait(timeout=40) == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)
    return wait_for_open(profile, count)


def wait_for_open(profile, count):
    deadline = time.monotonic() + 30
    path = profile / 'opens.txt'
    while time.monotonic() < deadline:
        if path.exists():
            urls = path.read_text().splitlines()
            if len(urls) >= count and re.fullmatch(r'http://127\.0\.0\.1:[0-9]+/', urls[-1]):
                assert len(urls) == count, 'Duplicate browser opens'
                return urls[-1]
        time.sleep(.1)
    raise TimeoutError(f'Browser request {count} did not reach the controller')


def action(url, name, **fields):
    request = urllib.request.Request(url + 'api/request', json.dumps(dict(action=name, **fields)).encode(),
                                     {'Content-Type': 'application/json', 'Origin': url.rstrip('/'),
                                      'X-Fitness-Client': 'browser'})
    with local.open(request, timeout=10) as response:
        state = json.load(response)
    assert 'error' not in state, state.get('error')
    return state


def stop(url):
    assert action(url, 'exit')['closed']
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            with local.open(url, timeout=1):
                time.sleep(.1)
        except OSError:
            return
    raise TimeoutError('Local web server survived exit')


with tempfile.TemporaryDirectory() as temp:
    profile = Path(temp)
    agreement = json.loads((Path(__file__).resolve().parents[2] / 'desktop/agreement.json').read_text('utf-8'))
    (profile / 'agreement.json').write_text(json.dumps({'version': agreement['version'], 'accepted': True}), 'utf-8')
    proc = open_web(profile)
    try:
        url = wait_for_open(profile, 1)
        state = action(url, 'snapshot')
        assert state['offline'] and not state['ui']['visible']
        subprocess.run([check, url], timeout=35, check=True)
        assert action(url, 'selection', poll_seconds=7)['poll_seconds'] == 7
        assert launch(profile, 2) == url
        assert action(url, 'snapshot')['poll_seconds'] == 7
        stop(url)
        assert proc.wait(timeout=15) == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)
    print('Web mode: cold start, WebKit navigation, reopen and exit passed', flush=True)

    # Start the installed desktop with no web flag. A second invocation must
    # neither replace it nor hide it, and the web exit must close that process.
    marker = next(p for p in (profile / 'runtime').iterdir() if not p.suffix)
    before = marker.stat().st_mtime_ns
    proc = subprocess.Popen([desktop], env=dict(os.environ, FITNESS_WEB_TEST_DIR=temp,
                                                FITNESS_OFFLINE_STORAGE='1'))
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            assert proc.poll() is None
            if marker.stat().st_mtime_ns != before:
                break
            time.sleep(.1)
        else:
            raise TimeoutError('Desktop did not acquire its instance lock')
        url = launch(profile, 3)
        state = action(url, 'snapshot')
        assert state['offline'] and state['ui']['visible']
        stop(url)
        assert proc.wait(timeout=15) == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)
    print('Desktop restart, shared browser controller and joint exit passed', flush=True)
