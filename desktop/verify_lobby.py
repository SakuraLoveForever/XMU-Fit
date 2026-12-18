from playwright.sync_api import sync_playwright
from pathlib import Path
from datetime import datetime,timezone,timedelta
from urllib.parse import urlsplit
days=[str(datetime.now(timezone(timedelta(hours=8))).date()+timedelta(days=i)) for i in range(2)]
slots=[dict(date=days[0],time=f"{h}:00-{h+1}:00",remaining=5,paid=False) for h in range(10,13)]
s=dict(ui=dict(page="预约大厅",revision=1),dates=days,date=days[0],both_days=False,has_session=True,settings=dict(ordered="10:00-11:00,15:00-16:00,11:00-12:00"),times=[],day_times={},priority="latest",slots=slots,completed=[],stopped=[],court={},poll_seconds=10,plan=dict(mode="once",enabled=True,once=days[0]+"T23:59",offset="1"),orders=dict(status="查询失败",records=[]),account="demo",status="",queue={},offline=True)
actions=[]; errors=[]
def route(r):
    path=urlsplit(r.request.url).path
    if path=="/api/request":
        data=r.request.post_data_json
        if data["action"]!="snapshot": actions.append(data)
        if data["action"]=="selection": s["times"]=data["times"]
        return r.fulfill(json=s)
    r.fulfill(path=Path(__file__).parent/"web"/(path.strip("/") or "index.html"))
with sync_playwright() as pw:
    b=pw.chromium.launch(channel="msedge",headless=True)
    p=b.new_page(viewport=dict(width=1440,height=900),reduced_motion="reduce")
    p.set_default_timeout(2500);p.on("pageerror",lambda e:errors.append(str(e)));p.route("**/*",route);p.goto("http://localhost/")
    rows=p.locator(".slotcheck")
    rows.first.hover();p.mouse.down();rows.last.hover()
    with p.expect_response(lambda r:r.url.endswith("/api/request") and r.request.post_data_json["action"]=="selection"):
        p.mouse.up()
    assert [a["times"] for a in actions if a["action"]=="selection"] == [[slot["time"] for slot in slots]], actions
    with p.expect_response(lambda r: r.url.endswith("/api/request") and r.request.post_data_json["action"] == "settings_save"):
        p.get_by_label("下移 10:00-11:00").click()
    assert actions[-1]["values"]["ordered"] == "11:00-12:00,15:00-16:00,10:00-11:00,12:00-13:00"
    p.locator("nav button").nth(1).click()
    assert days[1] in p.locator(".tl-item.active").inner_text()
    p.get_by_role("button",name="每周重复").click()
    p.locator(".ex-add-btn").click()
    edit=p.get_by_text("编辑该日独立时段")
    assert edit.is_disabled()
    p.locator(".ex-chip button").click();edit.click()
    p.locator(".slot-pills").last.locator(".slot-pill").first.click()
    with p.expect_response(lambda r: r.url.endswith("/api/request") and r.request.post_data_json["action"]=="day_rule"):
        p.get_by_text("立即保存该日安排").click()
    assert actions[-1]["values"]["rule_times"]==slots[0]["time"]
    p.locator("nav button").nth(3).click();assert "查询失败" in p.locator(".orders-meta").inner_text()
    p.get_by_role("button", name="系统设置", exact=True).click()
    p.get_by_role("tab", name="通知渠道").click()
    p.get_by_text("入场前提醒与待发通知").click()
    p.get_by_label("开启入场提醒").click()
    save = p.get_by_text("保存提醒", exact=True)
    assert save.is_disabled()
    p.locator("details").get_by_label("桌面弹窗").click()
    assert save.is_enabled()
    for w,h in [(1080,800),(660,620),(375,812)]:
        p.set_viewport_size(dict(width=w,height=h));p.locator("nav button").first.click()
        for control in (rows.first,rows.last,p.locator(".launch")):
            control.click(trial=True)
        print(w,h,"PASS scroll and hit testing")
    assert not errors,errors
    assert not any(a["action"] in ("start", "book_now") for a in actions)
    b.close()
