"""Isolated queue UI acceptance with synthetic state and loopback-only traffic."""
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from verify_web import child, root


def verify():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        address = Path(folder) / 'address'
        env = dict(os.environ, LOCALAPPDATA=folder, FITNESS_TEST_PATH=str(address), TEMP=folder, TMP=folder)
        guard = """
import sys
def local_only(event,args):
    if event == 'socket.connect' and isinstance(args[1],tuple) and args[1][0] not in ('127.0.0.1','::1','localhost'):
        raise RuntimeError('Only loopback traffic is allowed')
sys.addaudithook(local_only)
"""
        proc = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-u', '-c', guard + child],
            cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf8')
        try:
            for _ in range(180):
                if address.exists() and address.stat().st_size:
                    break
                if proc.poll() is not None:
                    raise RuntimeError(proc.stderr.read()[-1000:])
                time.sleep(.1)
            url = address.read_text().strip()
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True, args=['--no-proxy-server'])
                for width, height in ((1080, 800), (660, 620)):
                    ctx = browser.new_context(viewport=dict(width=width, height=height), reduced_motion='reduce')
                    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
                    badminton = dict(category_id='3', stadium_id='13', venue_id='11', area_id='23', badminton_mode='time')
                    gym = dict(category_id='8', stadium_id='13', venue_id='14', area_id='25')
                    presets = [dict(id='time', title='羽毛球按时段', times=['13:00-14:00'], court=badminton),
                               dict(id='court', title='羽毛球固定场地', times=[], any_time=True, court=dict(badminton, badminton_mode='court')),
                               dict(id='gym', title='健身房', times=['19:30-21:00'], court=gym)]
                    state = dict(tasks=[], version=1, running=False, paused=False, busy=False)
                    saves = []
                    commands = []
                    reject_save = False

                    def mock(route):
                        payload = route.request.post_data_json
                        if payload['action'].startswith('queue_'):
                            commands.append((payload['action'], payload['version']))
                        if payload['action'] == 'queue_start':
                            state['running'] = True
                        if payload['action'] == 'queue_slot_times':
                            task = next((t for t in state['tasks'] if t['id'] == payload.get('id')), None)
                            source = task or next(p for p in presets if p['id'] == payload['preset'])
                            scope = source.get('slot_scope') or source['court']
                            ranges = [f'{hour:02}:00-{hour + 1:02}:00' for hour in range(9, 21)] if scope['category_id'] == '3' else ['16:30-18:00', '18:00-19:30', '19:30-21:00']
                            dates = [(date.today() + timedelta(days=i)).isoformat() for i in range(4)]
                            table = dict(scope=scope, days={day: ranges for day in dates},
                                         coverage={day: dict(complete=True, opened=True) for day in dates})
                            state['slot_tables'] = [row for row in state.get('slot_tables', []) if row['scope'] != scope] + [table]
                        if payload['action'] == 'queue_save' and not reject_save:
                            saves.append(payload['tasks'])
                            state['tasks'] = [dict(t, id=t.get('id') or str(i),
                                supports_adjacent_times=t['preset'] == 'time') for i, t in enumerate(payload['tasks'])]
                            state['version'] += 1
                            # Existing saved tasks expose capability without requiring court metadata.
                            for task in state['tasks']:
                                task['slot_scope'] = task.get('slot_scope') or task.get('court')
                                task.pop('court', None)
                        response = route.fetch(post_data=json.dumps(dict(action='snapshot'))) if payload['action'].startswith('queue_') else route.fetch()
                        data = response.json()
                        if payload['action'] == 'queue_save' and reject_save:
                            data['error'] = '模拟队列保存失败'
                        data.update(queue=state, presets=presets, has_session=True, offline=False,
                            busy=False, submitting=False, monitoring=False, draining=False, login_pending=False)
                        data.update(court=gym, slots=[dict(date=date.today().isoformat(), time='18:00-19:30', paid=False)])
                        data['plan']['enabled'] = False
                        route.fulfill(response=response, json=data)

                    ctx.route(url + 'api/request', mock)
                    page = ctx.new_page()
                    errors = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    page.goto(url)
                    page.get_by_role('button', name='多任务预约', exact=True).click()
                    dock = page.get_by_label('从模板添加', exact=True)
                    dock.get_by_label('羽毛球按时段', exact=True).check()
                    page.get_by_role('button', name='添加到队列（1）', exact=True).click()
                    page.get_by_role('button', name='编辑', exact=True).click()
                    option = page.get_by_role('checkbox', name='自动选取附近时段（任意场地）', exact=True)
                    expect(option).not_to_be_checked()
                    slots = page.get_by_role('group', name='允许的时段', exact=True)
                    expect(slots.get_by_role('button', name='19:30-21:00', exact=True)).to_have_count(0)
                    expect(slots.get_by_role('button', name='18:00-19:30', exact=True)).to_have_count(0)
                    expect(slots.get_by_role('button', name='20:00-21:00', exact=True)).to_be_visible()
                    page.get_by_label('时段开始', exact=True).fill('16:30')
                    page.get_by_label('时段结束', exact=True).fill('18:00')
                    page.get_by_role('button', name='添加', exact=True).click()
                    expect(slots.get_by_role('button', name='16:30-18:00', exact=True)).to_have_attribute('aria-pressed', 'true')
                    expect(page.get_by_role('dialog').get_by_text('原选择已保留', exact=False)).to_be_visible()
                    slots.get_by_role('button', name='16:30-18:00', exact=True).click()
                    option.focus()
                    option.press('Space')
                    expect(option).to_be_checked()
                    page.get_by_role('button', name='完成编辑', exact=True).click()
                    expect(page.get_by_text('可选前后各 1 个时段', exact=False)).to_be_visible()
                    page.get_by_role('button', name='保存队列', exact=True).click()
                    expect(page.get_by_label('队列控制', exact=True).get_by_role('status')).to_have_text('已停止')
                    expect(page.get_by_role('button', name='保存队列', exact=True)).to_be_disabled()
                    assert saves[-1][0]['adjacent_times'] is True
                    assert 'supports_adjacent_times' not in saves[-1][0]
                    page.get_by_role('button', name='编辑', exact=True).click()
                    expect(option).to_be_checked()
                    expect(slots.get_by_role('button', name='20:00-21:00', exact=True)).to_be_visible()
                    expect(slots.get_by_role('button', name='19:30-21:00', exact=True)).to_have_count(0)
                    page.get_by_role('button', name='完成编辑', exact=True).click()
                    for label in ('羽毛球固定场地', '健身房', '羽毛球按时段'):
                        dock.get_by_label(label, exact=True).check()
                        page.get_by_role('button', name='添加到队列（1）', exact=True).click()
                        page.get_by_role('button', name='编辑', exact=True).last.click()
                        if label == '羽毛球按时段':
                            expect(option).not_to_be_checked()
                            expect(slots.get_by_role('button', name='19:30-21:00', exact=True)).to_have_count(0)
                        else:
                            expect(option).to_have_count(0)
                            if label == '健身房':
                                expect(slots.get_by_role('button', name='13:00-14:00', exact=True)).to_have_count(0)
                                expect(slots.get_by_role('button', name='19:30-21:00', exact=True)).to_be_visible()
                        page.get_by_role('button', name='完成编辑', exact=True).click()
                    page.get_by_role('button', name='保存队列', exact=True).click()
                    expect(page.get_by_label('队列控制', exact=True).get_by_role('status')).to_have_text('已停止')
                    expect(page.get_by_role('button', name='保存队列', exact=True)).to_be_disabled()
                    assert [t['adjacent_times'] for t in saves[-1]] == [True, False, False, False]
                    start = page.get_by_role('button', name='开始队列', exact=True)
                    for i in (2, 2, 2, 1):
                        page.get_by_label(f'删除任务 {i}', exact=True).click()
                    expect(start).to_be_disabled()
                    page.get_by_role('button', name='撤销修改').click()
                    for _ in range(3):
                        page.get_by_label('删除任务 2', exact=True).click()
                    expect(start).to_be_enabled()
                    version = state['version']
                    commands.clear()
                    reject_save = True
                    start.click()
                    expect(page.get_by_text('模拟队列保存失败', exact=False).first).to_be_visible()
                    expect(start).to_be_enabled()
                    expect(page.locator('.q-task')).to_have_count(1)
                    assert commands == [('queue_save', version)]
                    reject_save = False
                    commands.clear()
                    start.press('Enter')
                    expect(page.get_by_label('队列控制', exact=True).get_by_role('status')).to_have_text('队列运行中')
                    assert commands == [('queue_save', version), ('queue_start', version + 1)]
                    assert [t['id'] for t in saves[-1]] == ['0']
                    assert page.evaluate('document.documentElement.scrollWidth === innerWidth')
                    assert not errors, errors
                    print(width, height, 'PASS default-off/keyboard/edit-save/capability/template-isolation/delete/undo/save-failure/start/overflow', flush=True)
                    ctx.unroute_all(behavior='wait')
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


if __name__ == '__main__':
    verify()
