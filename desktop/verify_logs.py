"""Real local log UI with parser-produced fixtures and loopback-only traffic."""
import json, os, subprocess, sys, tempfile, time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect
from verify_web import child

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/'backend'))
from log_rows import parse_logs


def fixture_rows():
    messages = [
        '预约阶段耗时 phase=query elapsed_ms=1500',
        '预约成功 date=2099-01-01 time=19:30-21:00 elapsed_ms=141',
        '场次查询成功 count=14 available=0 elapsed_ms=1500 sport=羽毛球 campus=翔安',
        '预约请求失败 elapsed_ms=1500',
    ]
    start = datetime(2026,12,20,13,20)
    text = '\n'.join(f'{start+timedelta(seconds=i):%Y-%m-%d %H:%M:%S} INFO {messages[i%4]}' for i in range(2020))
    rows = parse_logs(text)
    assert len(rows) == 2020
    return rows


def verify():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        address = Path(folder)/'address'
        env = dict(os.environ,LOCALAPPDATA=folder,FITNESS_TEST_PATH=str(address),TEMP=folder,TMP=folder)
        guard = """
import sys
def local_only(event,args):
    if event == 'socket.connect':
        address = args[1]
        if isinstance(address,tuple) and address[0] not in ('127.0.0.1','::1','localhost'):
            raise RuntimeError('Only loopback networking is allowed in log verification')
sys.addaudithook(local_only)
"""
        proc = subprocess.Popen([sys.executable,'-B','-X','utf8','-u','-c',guard+child],cwd=root,env=env,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8')
        try:
            for _ in range(180):
                if address.exists() and address.stat().st_size:break
                if proc.poll() is not None:raise RuntimeError(proc.stderr.read()[-1000:])
                time.sleep(.1)
            url = address.read_text().strip()
            assert urlsplit(url).hostname == '127.0.0.1'
            rows = fixture_rows()
            kinds = dict(all=rows,success=[r for r in rows if r['status']=='预约成功'],error=[r for r in rows if r['status']=='失败'])
            shown = {key: value[-500:] for key, value in kinds.items()}
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge',headless=True,args=['--no-proxy-server','--disable-background-networking'])
                for width,height in ((1080,800),(660,620),(1440,900)):
                    ctx = browser.new_context(viewport=dict(width=width,height=height),reduced_motion='reduce')
                    ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(url) else route.abort())
                    def mock(route):
                        payload = route.request.post_data_json
                        if payload.get('action') == 'log_history':
                            history_request.clear(); history_request.update(payload)
                            route.fulfill(json=dict(history_job=1)); return
                        if payload.get('action') == 'log_history_result':
                            archive_rows = rows[:100] + rows[:25]
                            if history_request.get('query'):
                                archive_rows = [r for r in archive_rows if history_request['query'] in r['raw']]
                            index = history_request.get('page', 0)
                            route.fulfill(json=dict(history=dict(rows=archive_rows[index*100:(index+1)*100],
                                page=index, pages=(len(archive_rows)+99)//100, total=len(archive_rows),
                                modules=list({r['module'] for r in archive_rows}), note='历史快照'))); return
                        response=route.fetch()
                        data=response.json()
                        data.update(log_rows=kinds,logs=dict(all='',success='',error=''))
                        route.fulfill(response=response,json=data)
                    history_request = {}
                    ctx.route(url+'api/request',mock)
                    page=ctx.new_page()
                    errors=[]
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    page.goto(url)
                    page.get_by_role('button',name='运行日志',exact=True).click()
                    panel=page.get_by_role('region',name='运行日志明细',exact=True)
                    expect(panel.get_by_role('button',name='历史日志',exact=True)).to_have_attribute('aria-pressed','false')
                    expect(panel.get_by_role('switch',name='自动跟随')).to_be_checked()
                    expect(panel.get_by_role('switch',name='自动跟随')).to_be_enabled()
                    output=panel.locator('.log-rows')
                    entries=output.locator('.log-row')
                    expect(entries).to_have_count(500)
                    assert entries.evaluate_all('(els)=>els.map(e=>e.dataset.raw)') == [r['raw'] for r in shown['all']]
                    at_bottom=lambda:output.evaluate('e=>Math.abs(e.scrollHeight-e.scrollTop-e.clientHeight)<2')
                    assert at_bottom()
                    follow=panel.get_by_role('switch',name='自动跟随')
                    follow.focus();follow.press('Space')
                    expect(follow).not_to_be_checked()
                    output.evaluate('e=>e.scrollTop=120')
                    page.wait_for_timeout(1100)
                    assert output.evaluate('e=>e.scrollTop')==120
                    entries.first.click()
                    expect(panel.locator('.inspector-raw pre')).to_have_text(shown['all'][0]['raw'])
                    entries.first.focus(); entries.first.press('Enter')
                    if width <= 900:
                        expect(entries.first.locator('.log-mobile-details')).to_be_visible()
                        expect(entries.first.locator('.log-mobile-details')).to_have_text(shown['all'][0]['raw'])
                    follow.focus();follow.press('Space')
                    expect(follow).to_be_checked()
                    assert at_bottom()
                    follow.uncheck()
                    module=panel.get_by_label('日志模块',exact=True)
                    module.select_option('场次')
                    expect(entries).to_have_count(125)
                    search=panel.get_by_label('搜索日志',exact=True)
                    search.fill('预约成功')
                    expect(entries).to_have_count(0)
                    module.focus();module.press('Home');module.press('Enter')
                    expect(module).to_have_value('')
                    expect(entries).to_have_count(125)
                    search.fill('')
                    expect(entries).to_have_count(500)
                    search.fill('羽毛球')
                    expect(entries).to_have_count(125)
                    search.fill('失败')
                    expect(entries).to_have_count(125)
                    search.fill('')
                    module.select_option('耗时')
                    phases=[r for r in shown['all'] if r['module']=='耗时']
                    expect(entries).to_have_count(len(phases))
                    assert entries.locator('.log-message').all_text_contents()==[r['message'] for r in phases]
                    assert entries.locator('.log-duration').all_text_contents()==[r['duration'] for r in phases]
                    assert all('查询' in r['message'] and 'phase=' not in r['message'] and r['duration']=='1.5 s' for r in phases)
                    entries.last.click()
                    expect(panel.locator('.inspector-raw pre')).to_have_text(phases[-1]['raw'])
                    for kind,label in (('success','预约成功'),('error','异常'),('all','全部')):
                        button=panel.get_by_role('button',name=label,exact=True)
                        button.focus();button.press('Enter')
                        expect(button).to_have_attribute('aria-pressed','true')
                        expect(entries).to_have_count(len(shown[kind]))
                    expect(entries.locator('.log-duration.log-amber')).to_have_count(375)
                    panel.get_by_role('button',name='历史日志',exact=True).click()
                    history_panel = panel.get_by_label('历史日志筛选',exact=True)
                    expect(history_panel.get_by_role('status')).to_have_text('共 125 条 · 第 1/2 页')
                    expect(entries).to_have_count(100)
                    expect(follow).to_be_disabled()
                    history_panel.get_by_role('button',name='下一页',exact=True).click()
                    expect(history_panel.get_by_role('status')).to_have_text('共 125 条 · 第 2/2 页')
                    expect(entries).to_have_count(25)
                    history_panel.get_by_label('日志日期',exact=True).fill('2026-12-21')
                    history_panel.get_by_label('日志开始时间',exact=True).fill('07:00:07')
                    history_panel.get_by_label('日志结束时间',exact=True).fill('07:02:55')
                    expect(history_panel.get_by_role('status')).to_have_text('共 125 条 · 第 1/2 页')
                    search.fill('预约成功')
                    expect(history_panel.get_by_role('status')).to_have_text('共 31 条 · 第 1/1 页')
                    assert history_request['day']=='2026-12-21' and history_request['start']=='07:00:07'
                    panel.get_by_role('button',name='返回实时',exact=True).click()
                    search.fill('')
                    expect(entries).to_have_count(500)
                    expect(follow).not_to_be_disabled()
                    assert page.evaluate('document.documentElement.scrollWidth===innerWidth')
                    assert output.evaluate('e=>e.scrollWidth<=e.clientWidth+1')
                    assert not errors,errors
                    print(width,height,'PASS latest500/all-tabs500/module/status-search/raw/click/keyboard/follow/pause/timing/overflow',flush=True)
                    ctx.unroute_all(behavior='wait')
                    ctx.close()
                browser.close()
        finally:
            if proc.poll() is None:
                proc.stdin.write('{"action":"exit"}\n');proc.stdin.flush()
                try:proc.wait(10)
                except subprocess.TimeoutExpired:proc.terminate();proc.wait(10)


if __name__=='__main__':verify()
