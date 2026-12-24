"""Isolated browser test with synthetic test-mode responses and no school access."""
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
                    state = dict(test_mode=False,test_minutes=1,test_pending=0,test_status="")
                    writes = []
                    def mock(route):
                        payload = route.request.post_data_json
                        if payload["action"] == "test_mode_set":
                            writes.append(payload)
                            state.update(test_mode=payload["enabled"],test_minutes=payload["minutes"])
                            payload = dict(action="snapshot")
                        response = route.fetch(post_data=json.dumps(payload))
                        data = response.json()
                        data.update(state)
                        route.fulfill(response=response,json=data)
                    ctx.route(url+"api/request",mock)
                    page=ctx.new_page()
                    errors=[]
                    page.on("pageerror",lambda error:errors.append(str(error)))
                    page.goto(url)
                    toggle=page.get_by_role("switch",name="开启测试模式")
                    limit=page.get_by_label("最近核对订单数",exact=True)
                    assert limit.input_value()=="5"
                    limit.fill("0")
                    assert not limit.evaluate("el => el.checkValidity()")
                    limit.fill("2")
                    with page.expect_response(lambda r: r.url == url+"api/request" and
                            r.request.post_data_json["action"] == "recent_order_limit_set") as saved:
                        limit.press("Enter")
                    assert saved.value.json()["recent_order_limit"] == 2
                    page.reload()
                    assert limit.input_value()=="2"
                    limit.fill("5")
                    with page.expect_response(lambda r: r.url == url+"api/request" and
                            r.request.post_data_json["action"] == "recent_order_limit_set") as saved:
                        limit.press("Enter")
                    assert saved.value.json()["recent_order_limit"] == 5
                    page.get_by_role("button",name="系统设置",exact=True).click()
                    assert not toggle.is_checked()
                    assert page.locator("#test-mode-minutes").input_value()=="1"
                    assert page.locator(".test-mode-notice").count()==0
                    toggle.click()
                    notice=page.get_by_role("button",name="查看预约测试模式设置")
                    notice.wait_for()
                    assert "新增预约成功 1 分钟后尝试取消" in notice.get_attribute("title")
                    minutes=page.locator("#test-mode-minutes")
                    minutes.fill("5")
                    minutes.press("Enter")
                    page.wait_for_function("() => document.querySelector('.test-mode-notice').textContent.includes('5 分钟')")
                    assert writes[-1]["minutes"]==5
                    minutes.fill("0")
                    minutes.press("Enter")
                    page.wait_for_function("() => document.querySelector('.test-mode-notice').textContent.includes('立即取消')")
                    assert writes[-1]["minutes"]==0
                    assert "立即尝试取消" in notice.get_attribute("title")
                    minutes.fill("-1")
                    assert toggle.is_disabled()
                    minutes.fill("5")
                    page.get_by_role("button",name="运行日志",exact=True).click()
                    notice.click()
                    page.wait_for_function("() => document.activeElement.id === 'test-mode-toggle'")
                    assert toggle.is_checked()
                    toggle.click()
                    page.wait_for_function("() => !document.querySelector('.test-mode-notice')")
                    state.update(test_pending=1,test_status="取消结果待核对",monitoring=True)
                    page.wait_for_function("() => document.querySelector('.test-mode-notice')?.title.includes('待核对')")
                    assert toggle.is_disabled() and minutes.is_disabled()
                    page.get_by_role("button",name="数据统计",exact=True).click()
                    notice.click()
                    page.wait_for_function("() => document.activeElement.id === 'booking-test-mode'")
                    assert "1 笔待处理" in notice.inner_text()
                    state.update(monitoring=False, test_blocking=1, test_status="将在 16:14:31 自动取消", has_session=True,
                                 times=["12:00-13:00"], both_days=True)
                    launch=page.locator("button.launch")
                    page.get_by_role("button",name="预约大厅",exact=True).click()
                    page.get_by_role("button",name="等待自动取消",exact=True).wait_for(timeout=5000)
                    assert launch.is_disabled() and "16:14:31" in notice.get_attribute("title")
                    state.update(test_mode=True)
                    page.get_by_role("button",name="开始自动预约",exact=True).wait_for(timeout=5000)
                    assert launch.is_enabled() and notice.is_visible()
                    state.update(test_processing=True,submitting=True,test_blocking=0,test_pending=0,
                                 test_mode=True,test_status="",status="已确认取消，正在核对本次订单")
                    page.get_by_role("button",name="核对测试订单",exact=True).wait_for(timeout=5000)
                    assert launch.is_disabled() and "已确认取消" in page.locator(".toolbar-status").text_content()
                    state.update(test_processing=False,submitting=False,status="已取消，可以再次预约")
                    page.get_by_role("button",name="开始自动预约",exact=True).wait_for(timeout=5000)
                    assert launch.is_enabled()
                    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                    assert page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches")
                    assert not errors,errors
                    print(width,height,"PASS default/save/keyboard/jump/pending/locked/overflow/reduced-motion",flush=True)
                    ctx.close()
                browser.close()
        finally:
            if proc.poll() is None:
                proc.stdin.write('{"action":"exit"}\n');proc.stdin.flush()
                try:proc.wait(10)
                except subprocess.TimeoutExpired:proc.terminate();proc.wait(10)

if __name__ == "__main__":verify()
