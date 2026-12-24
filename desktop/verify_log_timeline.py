"""Exercise retained timeline and realtime switching with isolated synthetic logs."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright
from verify_web import child

root = Path(__file__).resolve().parents[1]


def verify():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        address = Path(folder) / 'address'
        log_address = Path(folder) / 'log-address'
        env = dict(os.environ, LOCALAPPDATA=folder, FITNESS_TEST_PATH=str(address), FITNESS_LOG_PATH=str(log_address), TEMP=folder, TMP=folder)
        test_child = child.replace('app=Bridge(offline=True)', 'app=Bridge(offline=True)\npathlib.Path(os.environ["FITNESS_LOG_PATH"]).write_text(str(__import__("diagnostics").log_status()[0]))')
        proc = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-u', '-c', test_child], cwd=root, env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding='utf8')
        try:
            for _ in range(180):
                if address.exists() and address.stat().st_size:
                    break
                if proc.poll() is not None:
                    raise RuntimeError(proc.stderr.read()[-1000:])
                time.sleep(.1)
            url = address.read_text()
            day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
            log = Path(log_address.read_text())
            records = [
                f'{day} 06:55:01 INFO HTTP path=/mySubscribe status=200',
                f'{day} 06:58:00 INFO 队列预检开始 stage=orders opening=07:00',
                f'{day} 06:58:04 INFO 监控订单核对完成 pages=8 details=0',
                f'{day} 06:59:31 INFO HTTP path=/getStadiumDetails status=200',
                f'{day} 06:59:32 INFO HTTP path=/getVenueConfig status=200',
                f'{day} 07:00:00.282 INFO 队列任务本轮开始 sport=羽毛球',
            ] + [f'{day} 07:00:03 INFO 队列场次详情 kind=changed time=20:00-21:00 courts=A1 row={i}'
                 for i in range(415)] + [
                f'{day} 07:05:00 INFO 队列失败汇总 queries=41 network=8',
                f'{day} 07:05:00 WARNING 队列任务结束 status=failed reason=目标时段不存在',
            ]
            log.write_text('\n'.join(records) + '\n', encoding='utf8')
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True,
                                            args=['--no-proxy-server', '--disable-background-networking'])
                for width, height in ((1080, 800), (660, 620), (1440, 900)):
                    ctx = browser.new_context(viewport=dict(width=width, height=height), reduced_motion='reduce')
                    # Speed up only the midnight date check. The 10-second
                    # background refresh below still uses its production period.
                    ctx.add_init_script("""(() => {
                        const realInterval = window.setInterval;
                        window.setInterval = (callback, ms, ...args) => realInterval(callback, ms === 30000 ? 100 : ms, ...args);
                        const RealDate = Date;
                        window.__logDateShift = 0;
                        window.Date = class extends RealDate {
                            constructor(...args) { super(...(args.length ? args : [RealDate.now() + window.__logDateShift])); }
                            static now() { return RealDate.now() + window.__logDateShift; }
                        };
                    })();""")
                    ctx.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url) else route.abort())
                    active = dict(value=False)
                    def mock(route):
                        response = route.fetch()
                        payload = response.json()
                        payload['monitoring'] = active['value']
                        route.fulfill(response=response, json=payload)
                    ctx.route(url + 'api/request', mock)
                    page = ctx.new_page()
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(url)
                    page.get_by_role('button', name='运行日志', exact=True).click()
                    assert page.get_by_role('switch', name='自动跟随').is_enabled()
                    assert page.get_by_role('switch', name='自动跟随').is_checked()
                    page.get_by_role('button', name='今日预约时间线', exact=True).click()
                    page.get_by_text('共 423 条 · 第 1/5 页', exact=True).wait_for()
                    assert page.get_by_label('日志日期').input_value() == day
                    assert page.get_by_role('button', name='今日预约时间线', exact=True).get_attribute('aria-pressed') == 'true'
                    assert page.get_by_role('switch', name='自动跟随').is_disabled()
                    collected = []
                    for index in range(5):
                        page.get_by_text(f'共 423 条 · 第 {index + 1}/5 页', exact=True).wait_for()
                        collected.extend(page.locator('.log-row').evaluate_all('(rows) => rows.map(row => row.dataset.raw)'))
                        if index < 4:
                            page.get_by_role('button', name='下一页', exact=True).click()
                    assert collected == records
                    row = page.locator('.log-row').last
                    row.focus()
                    row.press('Enter')
                    assert '目标时段不存在' in page.locator('.log-row.is-selected').inner_text()
                    page.get_by_role('button', name='返回实时', exact=True).click()
                    page.get_by_role('button', name='历史日志', exact=True).wait_for()
                    assert page.get_by_role('switch', name='自动跟随').is_enabled()
                    assert '最近 500 条' in page.locator('.log-retention-note').inner_text()
                    page.get_by_role('button', name='今日预约时间线', exact=True).click()
                    page.get_by_text('共 423 条 · 第 1/5 页', exact=True).wait_for()
                    assert page.locator('.log-row').first.get_attribute('data-raw') == records[0]
                    if width == 1080:
                        selected = page.locator('.log-row').nth(20)
                        selected.click()
                        selected_raw = selected.get_attribute('data-raw')
                        output = page.locator('.log-rows')
                        output.evaluate('node => node.scrollTop = 120')
                        active['value'] = True
                        page.get_by_text('执行期间每 10 秒自动刷新', exact=False).wait_for()
                        with log.open('a', encoding='utf8') as stream:
                            stream.write(f'{day} 07:05:01 INFO 队列任务完成 result=防重保护检查完成\n')
                        page.get_by_text('共 424 条 · 第 1/5 页', exact=True).wait_for(timeout=15000)
                        assert page.locator('.log-row.is-selected').get_attribute('data-raw') == selected_raw
                        assert output.evaluate('node => node.scrollTop') == 120
                        active['value'] = False
                        with log.open('a', encoding='utf8') as stream:
                            stream.write(f'{day} 07:05:02 INFO 队列任务完成 result=结束刷新检查\n')
                        page.get_by_text('共 425 条 · 第 1/5 页', exact=True).wait_for(timeout=6000)
                        log.write_text('\n'.join(records) + '\n', encoding='utf8')
                        next_day = (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()
                        page.evaluate('window.__logDateShift = 86400000')
                        page.wait_for_function('(day) => document.querySelector("input[aria-label=日志日期]").value === day', arg=next_day)
                        page.get_by_label('日志日期').fill(day)
                        page.evaluate('window.__logDateShift = 2 * 86400000')
                        page.wait_for_timeout(250)
                        assert page.get_by_label('日志日期').input_value() == day
                        page.get_by_role('button', name='今日预约时间线', exact=True).click()
                        assert page.get_by_label('日志日期').input_value() == (datetime.fromisoformat(day) + timedelta(days=2)).date().isoformat()
                    assert page.evaluate('document.documentElement.scrollWidth === innerWidth')
                    assert page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches")
                    assert not errors, errors
                    print(width, height, 'PASS default/earliest/all-pages/realtime/keyboard/refresh/overflow/reduced-motion', flush=True)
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
