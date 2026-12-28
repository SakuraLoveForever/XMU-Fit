"""Exercise the agreement UI with isolated IPC and synthetic data only.

Start Vite in default mode and pass its local URL. No real backend is launched.
Native persistence and pre-backend gating are covered by the Rust tests.
"""
import json
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright


def verify(url):
    agreement = json.loads(Path(__file__).with_name("agreement.json").read_text("utf-8"))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True,
                                     args=["--no-proxy-server", "--disable-background-networking"])
        context = browser.new_context(viewport={"width": 660, "height": 620},
                                      device_scale_factor=1.5, reduced_motion="reduce")
        context.route("**/*", lambda route: route.continue_()
                      if route.request.url.startswith(url) else route.abort())
        context.add_init_script("""(() => {
            const agreementVersion = __AGREEMENT_VERSION__;
            window.__agreementCalls = [];
            window.__TAURI_INTERNALS__ = {invoke: async (command, {payload}) => {
                window.__agreementCalls.push(payload.action);
                if (payload.action === 'agreement_status') {
                    if (sessionStorage.getItem('test-agreement-fail-status') === '1')
                        throw new Error('isolated read failure');
                    try {
                        const record = JSON.parse(localStorage.getItem('test-agreement-record'));
                        return record?.accepted === true && typeof record.version === 'string' && record.version.trim().length > 0;
                    } catch { return false; }
                }
                if (payload.action === 'agreement_accept') {
                    if (sessionStorage.getItem('test-agreement-fail-accept') === '1')
                        throw new Error('isolated write failure');
                    if (payload.version !== agreementVersion) throw new Error('wrong version');
                    localStorage.setItem('test-agreement-record', JSON.stringify({version: payload.version, accepted: true}));
                    return true;
                }
                if (payload.action === 'agreement_decline' || payload.action === 'win_drag') return true;
                const {demoCall} = await import('/demoMock.js');
                return demoCall(payload.action, payload);
            }};
        })()""".replace("__AGREEMENT_VERSION__", json.dumps(agreement["version"])))
        errors = []
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.wait_for_selector(".agreement-consent")
        assert not page.locator(".shell").count()
        assert page.evaluate("window.__agreementCalls") == ["agreement_status"]
        assert page.get_by_role("button", name="同意并继续", exact=True).is_disabled()
        assert not page.get_by_role("checkbox").is_checked()
        assert page.locator("#agreement-welcome").evaluate("el => el === document.activeElement")
        assert page.locator("#agreement-welcome").evaluate("el => getComputedStyle(el).outlineStyle") == "none"
        page.keyboard.press("Tab")
        assert page.locator(".agreement-scroll").evaluate("el => el === document.activeElement")
        assert page.locator(".agreement-scroll").evaluate("el => getComputedStyle(el).outlineStyle") != "none"
        page.keyboard.press("End")
        page.locator(".agreement-scroll").evaluate("el => el.scrollTop = el.scrollHeight")
        assert page.locator(".agreement-document section").count() == len(agreement["sections"])
        for section in agreement["sections"]:
            assert section["text"] in page.locator(".agreement-document").inner_text()
        for width, height in ((660, 620), (1180, 680), (440, 413)):
            page.set_viewport_size({"width": width, "height": height})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.locator(".agreement-close").evaluate(
                "el => {const r=el.getBoundingClientRect();return innerWidth-r.right>=0 && innerWidth-r.right<=16 && r.left>innerWidth-70;}")
            assert page.get_by_role("button", name="同意并继续", exact=True).evaluate(
                "el => {const r=el.getBoundingClientRect(); return r.bottom<=innerHeight && r.top>=0;}")
            assert page.locator(".agreement-scroll").evaluate(
                "el => el.clientHeight > 40 && el.scrollHeight > el.clientHeight")
        page.set_viewport_size({"width": 660, "height": 620})
        assert "dark" in page.locator("html").evaluate("el => getComputedStyle(el).colorScheme")
        assert page.locator(".agreement-gate").evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(7, 5, 14)"
        page.get_by_role("button", name="不同意并退出", exact=True).click()
        page.get_by_text("已拒绝协议，正在退出软件…", exact=True).wait_for()
        assert page.evaluate("window.__agreementCalls") == ["agreement_status", "agreement_decline"]
        assert page.evaluate("localStorage.getItem('test-agreement-record')") is None
        page.reload()
        page.wait_for_selector(".agreement-consent")
        page.evaluate("sessionStorage.setItem('test-agreement-fail-accept', '1')")
        page.get_by_role("checkbox").check()
        page.get_by_role("button", name="同意并继续", exact=True).click()
        page.get_by_role("alert").filter(has_text="未能保存协议确认").wait_for()
        assert not page.locator(".shell").count()
        assert "snapshot" not in page.evaluate("window.__agreementCalls")
        page.evaluate("sessionStorage.removeItem('test-agreement-fail-accept')")
        page.get_by_role("button", name="同意并继续", exact=True).click()
        page.wait_for_selector(".shell nav")
        assert page.evaluate("JSON.parse(localStorage.getItem('test-agreement-record'))") == {"version": agreement["version"], "accepted": True}
        page.reload()
        page.wait_for_selector(".shell nav")
        assert not page.locator(".agreement-gate").count()
        assert page.evaluate("window.__agreementCalls[0]") == "agreement_status"
        page.get_by_role("button", name="系统设置", exact=True).click()
        page.get_by_role("tab", name="使用协议", exact=True).click()
        page.wait_for_selector(".agreement-settings")
        assert page.locator(".agreement-settings section").count() == len(agreement["sections"])
        last_section = page.locator(".agreement-settings section").last
        last_section.scroll_into_view_if_needed()
        assert last_section.evaluate(
            "el => {const r=el.getBoundingClientRect();return r.top>=0 && r.top<innerHeight;}")
        assert not page.get_by_role("checkbox", name="我已阅读并同意").count()
        # Existing consent survives later application and document versions.
        page.evaluate("localStorage.setItem('test-agreement-record', JSON.stringify({version: '0.9', accepted: true}))")
        page.reload()
        page.wait_for_selector(".shell nav")
        assert not page.locator(".agreement-gate").count()
        assert page.evaluate("JSON.parse(localStorage.getItem('test-agreement-record')).version") == "0.9"
        for record in (None, "broken", '{"accepted":false,"version":"1.0"}', '{"accepted":true}', '{"accepted":true,"version":""}'):
            page.evaluate("record => record === null ? localStorage.removeItem('test-agreement-record') : localStorage.setItem('test-agreement-record', record)", record)
            page.reload()
            page.wait_for_selector(".agreement-consent")
            assert not page.locator(".shell").count()
            assert page.evaluate("window.__agreementCalls") == ["agreement_status"]
        # Force one status-read failure in a separate isolated document.
        page.evaluate("sessionStorage.setItem('test-agreement-fail-status', '1')")
        page.reload()
        page.get_by_role("button", name="重试", exact=True).wait_for()
        assert not page.locator(".shell").count()
        page.evaluate("sessionStorage.removeItem('test-agreement-fail-status')")
        page.get_by_role("button", name="重试", exact=True).click()
        page.wait_for_selector(".agreement-consent")
        assert not errors, errors
        context.close()
        browser.close()
        print("PASS first use, keyboard, full text, dark layout, scaling, decline, failed save/read, retry, acceptance, restart, cross-version consent and settings")


if __name__ == "__main__":
    verify(sys.argv[1].rstrip("/") + "/")
