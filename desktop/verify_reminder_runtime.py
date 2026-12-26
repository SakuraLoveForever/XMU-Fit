"""Synthetic reminder delivery through the real isolated controller and browser."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import expect, sync_playwright
from verify_web import child, root


def verify():
    seed = '''
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock
from booking import Booking
from orders import OfficialOrder, OrderSnapshot
from reminder_context import ReminderSession
from reminders import BJ
a=app.app
f=app.f
a.client=Booking('fixture-session','fixture-user')
a.client.api=Mock()
a.solver=Mock()
f.prewarm.set(False)
f.auto_resume.set(False)
f.notifications.set(False)
f._reminder_session=ReminderSession('fixture-session','fixture-user',a.client.account)
order=OfficialOrder('fixture-order','','2030-01-07','19:30-21:00','周一','翔安','翔安健身房','16','14','67','active','有效预约')
book=SimpleNamespace(account=a.client.account,fetch_orders=lambda:OrderSnapshot((order,),True,1))
f.new_reminder_booking=lambda:book
f.reminders.booking_factory=lambda:book
f.reminders.clock=lambda:datetime(2030,1,7,19,0,tzinfo=BJ)
f.reminders.configure(True,30,True,False)
'''
    test_child = child.replace('app=Bridge(offline=True)', 'app=Bridge(offline=True)\n' + seed)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        address = Path(folder) / 'address'
        env = dict(os.environ, LOCALAPPDATA=folder, TEMP=folder, TMP=folder, FITNESS_TEST_PATH=str(address))
        proc = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-u', '-c', test_child],
                                cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding='utf8')
        try:
            for _ in range(180):
                if address.exists() and address.stat().st_size:
                    break
                if proc.poll() is not None:
                    raise RuntimeError(proc.stderr.read()[-1500:])
                time.sleep(.1)
            url = address.read_text().strip()
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True,
                                             args=['--no-proxy-server', '--disable-background-networking'])
                ctx = browser.new_context(viewport=dict(width=1080, height=800), reduced_motion='reduce')
                ctx.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url) else route.abort())
                page = ctx.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(url)
                notice = page.get_by_role('status', name='入场提醒')
                expect(notice).to_contain_text('2030-01-07 19:30-21:00', timeout=7000)
                for width, height in ((1080, 800), (660, 620), (375, 812)):
                    page.set_viewport_size(dict(width=width, height=height))
                    assert notice.evaluate('el => el.getBoundingClientRect().left >= 0 && el.getBoundingClientRect().right <= innerWidth && el.scrollWidth <= el.clientWidth + 1')
                    assert not errors, errors
                    print(width, height, 'PASS reminder-worker/real-snapshot/desktop-toast/overflow/no-network', flush=True)
                close = page.get_by_role('button', name='关闭入场提醒', exact=True)
                close.focus()
                page.keyboard.press('Enter')
                expect(notice).to_have_count(0)
                page.wait_for_timeout(1000)
                expect(notice).to_have_count(0)
                assert not errors, errors
                print('PASS keyboard dismissal persists across repeated backend snapshots', flush=True)
                ctx.close()
                browser.close()
        finally:
            if proc.poll() is None:
                proc.stdin.write('{"action":"exit"}\n')
                proc.stdin.flush()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait(10)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()


if __name__ == '__main__':
    verify()
