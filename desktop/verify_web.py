"""Run an isolated real controller, browser and IPC with synthetic slots. No input simulation."""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
child = """
import os, pathlib, sys
from desktop_bridge import Bridge
from windows.web_entry import BrowserEntry, activate
app=Bridge(offline=True)
path=pathlib.Path(os.environ["FITNESS_TEST_PATH"])
def open_local(address):
    path.write_text(address)
def request_web():
    assert activate(app.instance_name)
original=BrowserEntry.__init__
def capture(self,name,inbox):
    original(self,name,inbox,open_local)
BrowserEntry.__init__=capture
app.app.after(100,request_web)
app.run()
"""
def verify():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        path = Path(temp)/'address'
        env = dict(os.environ, LOCALAPPDATA=temp, FITNESS_TEST_PATH=str(path),TEMP=temp,TMP=temp)
        p = subprocess.Popen([sys.executable,'-B','-X','utf8','-u','-c',child],cwd=root,env=env,
                             stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding='utf8')
        try:
            for _ in range(180):
                if path.is_file() and path.stat().st_size: break
                if p.poll() is not None: raise RuntimeError('controller unavailable')
                time.sleep(.1)
            url=path.read_text()
            assert url.startswith('http://127.0.0.1:')
            with sync_playwright() as pw:
                edge=pw.chromium.launch(channel="msedge",headless=True,args=['--no-proxy-server','--disable-background-networking'])
                for w,h,dpr in ((1080,800,1),(660,620,1.5),(1440,900,1)):
                    ctx=edge.new_context(viewport=dict(width=w,height=h),device_scale_factor=dpr,reduced_motion="reduce")
                    ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(url) else route.abort())
                    page=ctx.new_page()
                    errors=[]
                    page.on('pageerror', lambda exc:errors.append(str(exc)))
                    page.on('console',lambda msg:errors.append(msg.text[:120]) if msg.type=='error' else None)
                    page.goto(url)
                    page.wait_for_selector('nav button',timeout=9000)
                    metrics=page.evaluate("""() => [document.querySelectorAll('nav button').length,
                        document.documentElement.scrollWidth-innerWidth,
                        document.documentElement.scrollHeight-innerHeight,
                        document.querySelectorAll('nav button:enabled').length,matchMedia('(prefers-reduced-motion: reduce)').matches]""")
                    print(w,h,dpr,metrics,errors,flush=True)
                    assert metrics==[7,0,0,7,True] and not errors
                    badge=page.locator("header .test-mode-notice")
                    assert not badge.count() and not page.locator("#booking-test-mode").count()
                    page.locator('aside [aria-label="系统设置"]').click()
                    mode=page.locator("#test-mode-toggle")
                    assert not mode.is_checked() and page.locator("#test-mode-minutes").input_value()=="1"
                    mode.click()
                    badge.wait_for(timeout=5000)
                    assert badge.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                    page.locator('aside [aria-label="预约大厅"]').click()
                    assert badge.is_visible() and not mode.count()
                    badge.click()
                    page.wait_for_selector("#test-mode-toggle:focus:checked",timeout=5000)
                    mode.click()
                    badge.wait_for(state="detached",timeout=5000)
                    assert not mode.is_checked()
                    page.locator('nav [aria-label="多任务预约"]').click()
                    page.wait_for_selector('nav [aria-label="多任务预约"][aria-current="page"]')
                    assert page.locator("main").inner_text().strip() and not errors
                    assert page.locator(".q-pipeline .q-empty").is_visible()
                    page.locator("nav button").nth(1).click()
                    page.wait_for_selector(".plan-grid", timeout=5000)
                    page.set_viewport_size(dict(width=375,height=812))
                    assert not page.locator('.plan-enable-wrap [role="switch"]').is_checked()
                    for theme in ("dark", "light"):
                        page.emulate_media(color_scheme=theme)
                        monday = page.locator(".wk-grid button").first
                        before = monday.get_attribute("aria-pressed")
                        monday.focus()
                        page.keyboard.press("Space")
                        assert monday.get_attribute("aria-pressed") != before
                        page.keyboard.press("Space")
                        assert monday.get_attribute("aria-pressed") == before
                        page.locator(".ex-add-btn").click()
                        assert page.locator(".ex-chip").count() >= 1
                        page.locator(".ex-chip button").first.click()
                        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                        assert not errors
                    if w == 1440:
                        page.get_by_text("编辑该日独立时段").click()
                        page.locator(".slot-pills").last.locator(".slot-pill").first.click()
                        page.get_by_text("立即保存该日安排").click()
                        page.locator(".ex-chip").first.wait_for(timeout=3000)
                        assert not errors
                    ctx.close()
                edge.close()
            def action(**data):
                import urllib.request
                req=urllib.request.Request(url+'api/request',json.dumps(data).encode(),
                    {'Content-Type':'application/json','Origin':url.rstrip('/'),'X-Fitness-Client':'browser'})
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=8) as res:
                    return json.load(res)
            assert '仅适用于桌面版' in action(action='web_open')['error']
            assert action(action='refresh')['offline']
            assert action(action='selection',poll_seconds=7)['poll_seconds']==7
            p.stdin.write('{"action":"snapshot"}\n')
            p.stdin.flush()
            assert json.loads(p.stdout.readline())['poll_seconds']==7
            assert action(action='exit')['closed']
            assert json.loads(p.stdout.readline())['closed']
            assert p.wait(10)==0
            print('PASS: browser, shared selection, IPC and exit')
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(10)

if __name__=='__main__':
    verify()
