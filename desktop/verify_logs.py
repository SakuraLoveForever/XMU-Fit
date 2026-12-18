"""Isolated browser test with synthetic structured logs and no school access."""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
from playwright.sync_api import sync_playwright
from verify_web import child

root = Path(__file__).resolve().parents[1]

def verify():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        address = Path(folder)/"address"
        env = dict(os.environ, LOCALAPPDATA=folder, FITNESS_TEST_PATH=str(address), TEMP=folder, TMP=folder)
        proc = subprocess.Popen([sys.executable,"-B","-X","utf8","-u","-c",child], cwd=root, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf8")
        try:
            for _ in range(180):
                if address.exists() and address.stat().st_size: break
                if proc.poll() is not None: raise RuntimeError(proc.stderr.read()[-1000:])
                time.sleep(.1)
            url = address.read_text()
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge",headless=True,args=["--no-proxy-server","--disable-background-networking"])
                for width,height in ((1080,800),(660,620),(1440,900)):
                    ctx = browser.new_context(viewport=dict(width=width,height=height), reduced_motion="reduce")
                    ctx.route("**/*",lambda route: route.continue_() if route.request.url.startswith(url) else route.abort())
                    rows=[dict(time=f"13:20:{i%60:02d}.000",module="场次" if i%2 else "预约",status="无余量" if i%2 else "预约成功",message="羽毛球 · 目标时段" if i%2 else "健身房 · 官方确认成功",http="200",duration="1500 ms" if i%2 else "141 ms",interval="5.000 s",raw=f"synthetic {i} · full detail") for i in range(100)]
                    def mock(route):
                        response=route.fetch()
                        data=response.json()
                        data.update(log_rows=dict(all=rows,success=rows,error=rows),logs=dict(all="",success="",error=""))
                        route.fulfill(response=response,json=data)
                    ctx.route(url+"api/request",mock)
                    page=ctx.new_page()
                    errors=[]
                    page.on("pageerror",lambda error:errors.append(str(error)))
                    page.goto(url)
                    page.get_by_role("button",name="运行日志",exact=True).click()
                    output=page.locator(".log-table")
                    output.wait_for()
                    assert page.locator(".log-entry").count()==100
                    assert page.locator(".log-entry").first.get_attribute("data-raw")==rows[0]["raw"]
                    assert page.locator(".log-entry").last.get_attribute("data-raw")==rows[-1]["raw"]
                    assert output.evaluate("e=>Math.abs(e.scrollHeight-e.scrollTop-e.clientHeight)<2")
                    follow=page.get_by_role("switch",name="自动滚动")
                    follow.uncheck()
                    output.evaluate("e=>e.scrollTop=120")
                    page.wait_for_timeout(1100)
                    assert output.evaluate("e=>e.scrollTop")==120
                    follow.check()
                    assert output.evaluate("e=>Math.abs(e.scrollHeight-e.scrollTop-e.clientHeight)<2")
                    page.locator("summary").last.press("Enter")
                    page.wait_for_timeout(100)
                    assert output.evaluate("e=>Math.abs(e.scrollHeight-e.scrollTop-e.clientHeight)<2")
                    page.locator("summary").last.press("Enter")
                    follow.uncheck()
                    output.evaluate("e=>e.scrollTop=0")
                    page.locator("summary").first.press("Enter")
                    assert page.locator("details[open] pre").inner_text()==rows[0]["raw"]
                    page.get_by_label("日志模块",exact=True).select_option("场次")
                    assert page.locator(".log-entry").count()==50
                    page.get_by_label("日志状态",exact=True).select_option("预约成功")
                    assert page.locator(".log-entry").count()==0
                    page.get_by_label("日志模块",exact=True).select_option("")
                    assert page.locator(".log-entry").count()==50
                    page.get_by_label("日志状态",exact=True).select_option("")
                    page.get_by_label("搜索日志",exact=True).fill("羽毛球")
                    assert page.locator(".log-entry").count()==50
                    assert page.evaluate("document.documentElement.scrollWidth===innerWidth")
                    assert page.locator(".log-duration.log-amber").count()==50
                    assert not errors,errors
                    print(width,height,"PASS table/order/filters/search/raw/keyboard/follow/pause/overflow",flush=True)
                    ctx.close()
                browser.close()
        finally:
            if proc.poll() is None:
                proc.stdin.write('{"action":"exit"}\n');proc.stdin.flush()
                try:proc.wait(10)
                except subprocess.TimeoutExpired:proc.terminate();proc.wait(10)

if __name__ == "__main__":verify()
