"""Exercise visual activity in an isolated demo. No backend or school requests.

Start Vite in default mode, then pass its local URL to this script.
Tauri IPC is replaced with the isolated demo controller.
"""
import json
import sys

from playwright.sync_api import sync_playwright


def verify(url):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True,
                                     args=["--no-proxy-server"])
        page = browser.new_page(viewport={"width": 1180, "height": 800})
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(url) else route.abort())
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("""(() => {
            window.__testVisible = true;
            window.__snapshotCount = 0;
            window.__TAURI_INTERNALS__ = {invoke: async (command, {payload}) => {
                if (payload.action === 'agreement_status') return true;
                const {demoCall} = await import('/demoMock.js');
                if (payload.action === 'snapshot') window.__snapshotCount++;
                const state = await demoCall(payload.action, payload);
                return {...state, ui: {...state.ui, visible: window.__testVisible}};
            }};
        })()""")
        page.goto(url)
        page.wait_for_selector(".orbital-core")
        page.wait_for_timeout(1200)
        assert page.locator(".orb-cw").evaluate(
            "el => getComputedStyle(el).animationPlayState") == "running"
        page.wait_for_function("document.querySelector('.hero-clock').textContent.length === 10")
        cdp = page.context.new_cdp_session(page)
        cdp.send("Performance.enable")

        def measure(label):
            before = {x["name"]: x["value"] for x in cdp.send("Performance.getMetrics")["metrics"]}
            events = []
            handler = lambda data: events.extend(data["value"])
            cdp.on("Tracing.dataCollected", handler)
            cdp.send("Tracing.start", {"categories": "devtools.timeline,disabled-by-default-devtools.timeline.frame",
                                       "transferMode": "ReportEvents"})
            page.wait_for_timeout(3000)
            cdp.send("Tracing.end")
            page.wait_for_timeout(400)
            cdp.remove_listener("Tracing.dataCollected", handler)
            after = {x["name"]: x["value"] for x in cdp.send("Performance.getMetrics")["metrics"]}
            result = {k: round(after[k] - before[k], 5)
                      for k in ("LayoutCount", "RecalcStyleCount", "TaskDuration", "ScriptDuration")}
            result.update(paint_events=sum(e["name"] == "Paint" for e in events),
                          draw_frames=sum(e["name"] == "DrawFrame" for e in events))
            print(json.dumps({label: result}), flush=True)
            return result

        visible = measure("visible_3s")
        page.get_by_role("button", name="开始自动预约", exact=True).click()
        page.wait_for_selector(".orbital-core.is-live")
        # Native ui.visible controls the tray state even while document.hidden is false.
        assert page.evaluate("document.hidden") is False
        page.evaluate("window.__testVisible = false")
        page.wait_for_function("document.documentElement.dataset.uiHidden === 'true'")
        assert page.locator(".orb-cw").evaluate(
            "el => getComputedStyle(el).animationPlayState") == "paused"
        frozen = page.locator(".hero-clock").inner_text()
        snapshots = page.evaluate("window.__snapshotCount")
        hidden = measure("tray_3s")
        assert page.locator(".hero-clock").inner_text() == frozen
        assert page.evaluate("window.__snapshotCount") > snapshots
        assert hidden["paint_events"] < visible["paint_events"] / 2
        assert hidden["draw_frames"] < visible["draw_frames"] / 2
        # Backend state changes still arrive while the native window is in tray.
        page.evaluate("""async () => {
            const {demoCall} = await import('/demoMock.js');
            await demoCall('stop');
        }""")
        page.wait_for_selector(".orbital-core:not(.is-live)")
        page.evaluate("window.__testVisible = true")
        page.wait_for_function("document.documentElement.dataset.uiHidden === 'false'")
        assert page.locator(".orb-cw").evaluate(
            "el => getComputedStyle(el).animationPlayState") == "running"
        old = page.locator(".hero-clock").inner_text()
        page.wait_for_timeout(300)
        assert page.locator(".hero-clock").inner_text() != old
        # A browser visibility event alone must not pause the native UI.
        page.evaluate("""() => {
            Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        assert page.locator(".orb-cw").evaluate(
            "el => getComputedStyle(el).animationPlayState") == "running"
        page.get_by_role("button", name="开始自动预约", exact=True).click()
        page.wait_for_selector(".orbital-core.is-live")
        page.evaluate("document.querySelector('.shell').dataset.reduce = 'true'")
        assert page.locator(".orb-cw").evaluate("el => getComputedStyle(el).animationName") == "none"
        for width, height in ((660, 620), (1440, 900)):
            page.set_viewport_size({"width": width, "height": height})
            page.wait_for_timeout(100)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.locator("nav button").count() == 7
        assert not errors, errors
        browser.close()
        print("PASS visible rings/clock, native tray, resume, polling and reduced motion")


if __name__ == "__main__":
    verify(sys.argv[1].rstrip("/") + "/")
