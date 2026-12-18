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
                    assert metrics==[6,0,0,6,True] and not errors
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
