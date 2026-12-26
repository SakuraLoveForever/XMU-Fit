"""Desktop sports selections and account-bound, confirmed cancellation."""
from dataclasses import replace
from copy import deepcopy
from diagnostics import logger
from booking import badminton_mode, is_badminton
from datetime import date, timedelta
import hashlib
import hmac
import os
import re

MAIN_SPORTS = ("健身房", "羽毛球", "乒乓球", "网球")
from sports_catalog import Catalog, CatalogError, read_cancel_target, cancel


CLOCK = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
TIME_RANGE = re.compile(f"{CLOCK}-{CLOCK}")


def pick(rows, key, value):
    matches = [r for r in rows if r[key] == value]
    if len(matches) != 1:
        raise ValueError("当前目录中没有唯一匹配的选项，请刷新目录")
    return matches[0]


class SportsDesk:
    def __init__(self, app):
        self.app = app
        self.client = None
        self.key = os.urandom(32)
        self.cancel_message = ""
        self.cancelling = False
        self.directory = {}

    def sync(self):
        if self.app.client is not self.client:
            self.client = self.app.client
            self.key = os.urandom(32)
            self.directory = {}
            self.cancel_message = ""

    def token(self, row):
        if row.state != "active" or not row.order_id or not row.order_num or not row.date or not row.time:
            return ""
        return hmac.new(self.key,repr(row).encode(),hashlib.sha256).hexdigest()

    def display_token(self, row, *, order_only=False):
        if not row.order_id or not row.order_num:
            return ""
        identity = ("receipt", row.order_id, row.order_num)
        if not order_only:
            identity += (row.date, row.time, row.stadium_id, row.venue_id, row.area_id)
        return hmac.new(self.key, repr(identity).encode(), hashlib.sha256).hexdigest()

    def receipt_scope(self):
        return hmac.new(self.key, b"receipt-account", hashlib.sha256).hexdigest()

    def catalog(self, action, request):
        self.sync()
        a, client, d = self.app, self.client, self.directory
        if not client:
            raise ValueError("请先登录后选择场馆")
        if a.monitoring or a.busy or a.submitting or a.login_process or a.draining:
            raise ValueError("请先停止任务并等待当前操作完成")
        if d.get("loading"):
            raise ValueError("请等待目录返回")
        api = Catalog(client.api)
        if action == "catalog_home":
            d.clear()
            def load():
                rows=api.home()["categories"]
                return {"categories": [row for name in MAIN_SPORTS for row in rows if row["name"]==name]}
        elif action == "catalog_category":
            key = request.get("category_id")
            pick(d.get("categories",[]),"category_id",key)
            d.update(category_id=key,stadium_id="",venue_id="",stadiums=[],venues=[],areas=[])
            load = lambda: {"stadiums":api.stadiums(key)}
        elif action == "catalog_stadium":
            key = request.get("stadium_id")
            pick(d.get("stadiums",[]),"stadium_id",key)
            d.update(stadium_id=key,venue_id="",venues=[],areas=[])
            category = d["category_id"]
            load = lambda: {"venues":[v for v in api.venues(key) if v["category_id"]==category]}
        elif action == "catalog_venue":
            key = request.get("venue_id")
            venue = pick(d.get("venues",[]),"venue_id",key)
            d.update(venue_id=key,areas=[])
            load = lambda: {"areas":api.areas(venue)}
        elif action == "catalog_template_times":
            key = request.get("id")
            item = self._saved().get(key) if isinstance(key, str) else None
            if not item:
                raise ValueError("模板已失效，请重新打开")
            court = dict(item["court"])
            d["preview"] = {"id": key, "times": []}
            def load():
                areas = api.areas(court)
                times = {t for area in areas
                         if is_badminton(court) or area["area_id"] == court["area_id"]
                         for t in area["times"] if TIME_RANGE.fullmatch(t)}
                return {"preview": {"id": key, "times": sorted(times)}}
        elif action == "catalog_apply":
            court = self._catalog_court(request)
            mode = badminton_mode(court)
            if "title" in request:
                return self.template("template_create", request, court=court)
            if (any(client.court[k]!=court[k] for k in ("stadium_id","venue_id","area_id","category_id","user_range"))
                    or badminton_mode(client.court)!=mode):
                self._apply(court)
            a.refresh()
            return
        else:
            raise ValueError("不支持的目录操作")
        d.update(loading=True,error="")
        def done(result,error):
            if a.client is not client or self.directory is not d:
                return
            d["loading"]=False
            if error:
                d["error"]="场馆目录读取失败，请刷新或更新登录"
            else:
                d.update(result)
        if a.work(load,done) is False:
            d["loading"]=False
            raise ValueError("请等待上一项操作结束")

    def _catalog_court(self, request):
        d = self.directory
        venue = pick(d.get("venues",[]),"venue_id",d.get("venue_id"))
        mode = request.get("badminton_mode","time") if is_badminton(venue) else ""
        if is_badminton(venue) and mode not in ("time","court"):
            raise ValueError("请选择羽毛球预约方式")
        areas = d.get("areas",[])
        if mode == "time" and not request.get("area_id"):
            area = next((r for r in areas if r["has_free_slots"]), None)
        else:
            area = pick(areas,"area_id",request.get("area_id"))
        if venue.get("paid") or not area or not area["has_free_slots"]:
            raise ValueError("该场地未返回免费时段")
        court = {**venue, "area_id": area["area_id"], "name": area["name"]}
        if mode:
            court["badminton_mode"] = mode
        return court

    def _limit(self, court):
        limits = self.app.settings.get("daily_limits", {})
        return limits.get(str(court["category_id"]), True) is not False

    def _edited_court(self, original, choice):
        if choice is None:
            return original
        if not isinstance(choice, dict):
            raise ValueError("请选择有效的场馆")
        if set(choice) == {"badminton_mode"} and is_badminton(original):
            if choice["badminton_mode"] not in ("time", "court"):
                raise ValueError("请选择羽毛球预约方式")
            return {**original, **choice}
        ids = ("category_id", "stadium_id", "venue_id")
        if any(not self.directory.get(k) or choice.get(k) != self.directory[k] for k in ids):
            raise ValueError("场馆目录已变化，请重新选择")
        return self._catalog_court(choice)

    def _edit_template(self, item, request):
        court = self._edited_court(item["court"], request.get("court"))
        priority = request.get("priority")
        times = request.get("times")
        limit = request.get("daily_limit")
        if priority not in ("earliest", "latest") or type(limit) is not bool:
            raise ValueError("请检查时段优先级和每日预约限制")
        if not isinstance(times, list) or any(
                not isinstance(t, str) or not TIME_RANGE.fullmatch(t) or t[:5] >= t[6:] for t in times):
            raise ValueError("时段应为 HH:MM-HH:MM，结束时间须晚于开始时间")
        item["daily_limit"] = limit
        times = sorted(set(times)) if badminton_mode(court) != "court" else []
        # Preserve separate day selections on edits to just the name or limit.
        if not item["shared"] and court == item["court"]:
            previous = sorted({t for day in item["days"] for t in day["times"]})
            first = next((day for day in item["days"] if day["times"]), item["base"])
            if times == previous and priority == first["priority"]:
                return
        base = dict(times=times, priority=priority)
        item.update(court=court, shared=True, base=base, days=[deepcopy(base), deepcopy(base)],
                    priority_label="较早优先" if priority == "earliest" else "较晚优先")

    def _apply(self, court, preset=None, template=None):
        wanted = self.app.date.get()
        a, client = self.app, self.client
        f = a.features
        a.stop(manual=True, pause_plan=False)
        client.use_court(court)
        if hasattr(f, "stats_view"):
            f.stats_view.generation += 1
            f.stats_view.show("")
        if template:
            preset["court"] = dict(client.court)
            if "daily_limit" in preset:
                limits = a.settings.get("daily_limits", {})
                a.settings["daily_limits"] = {**limits, client.court["category_id"]: preset["daily_limit"]}
        a.settings["court"]=dict(client.court)
        a.settings["selection_account"]=client.account
        a.settings.pop("single_date",None)
        a.selection.times=set()
        f.day_times.clear()
        f.stopped.clear()
        a.completed_dates.clear()
        a.slot_locks.clear()
        a.target_dates=[]
        a.slots=[]
        a.date.set("")
        f.paused_run=None
        f.recovery_attempted=True
        a.storage_save("task_snapshot",dict(stopped=True,dates=[],account=client.account))
        if preset:
            days = self._days()
            if template:
                a.date.set(wanted)
            else:
                a.both_days.set(preset["both"])
                a.date.set(days[preset["offset"]])
                a.poll_seconds = preset["interval"]
                a.poll_seconds_var.set(str(a.poll_seconds))
            f.shared_times.set(preset["shared"])
            if not template:
                f.tomorrow_first.set(preset["tomorrow_first"])
            a.selection.times=set(preset["base"]["times"])
            a.selection.priority=preset["base"]["priority"]
            a.priority_var.set(preset["priority_label"])
            f.day_times.update(dict(zip(days,deepcopy(preset["days"]))))
            a.remember_selection()
            self.directory={}
        if template:
            self._store(*template)
        else:
            a.persist()
        a.render()

    @staticmethod
    def _days():
        today=date.today()
        return [(today+timedelta(days=i)).isoformat() for i in (0,1)]

    def _saved(self):
        owner = getattr(self.client,"account",None)
        if not isinstance(owner,str) or not owner:
            return {}
        return self.app.settings.get("sports_presets",{}).get(owner,{})

    @staticmethod
    def _place(court):
        return "任意场地" if badminton_mode(court)=="time" else court["name"]

    def templates(self):
        saved = self._saved()
        active = self.app.settings.get("active_templates", {}).get(getattr(self.client, "account", ""))
        rows = []
        for key, item in saved.items():
            court = item["court"]
            choices = [item["base"]] if item["shared"] else item["days"]
            summary = "任意时段" if badminton_mode(court)=="court" else "；".join(
                ("" if item["shared"] else ("今天 ", "明天 ")[i]) +
                ("、".join(row["times"]) + (" · 较早优先" if row["priority"]=="earliest" else " · 较晚优先")
                 if row["times"] else "未选时段") for i, row in enumerate(choices))
            public = {k: court.get(k, "") for k in ("category_id", "stadium_id", "venue_id", "area_id",
                                                     "campus", "project_name", "stadium_name", "name")}
            public["badminton_mode"] = badminton_mode(court)
            rows.append(dict(id=key, title=item["title"], sport=court.get("project_name", ""),
                             court=public, separate=not item["shared"], daily_limit=item.get("daily_limit", self._limit(court)),
                             detail=" · ".join(filter(None, (court.get("campus"), court["stadium_name"], self._place(court)))),
                             times=sorted({t for row in choices for t in row["times"]}),
                             priority=next((r["priority"] for r in choices if r["times"]),item["base"]["priority"]),
                             any_time=badminton_mode(court)=="court", summary=summary, active=active==key and court==self.client.court))
        return rows

    def _capture(self, court, title, fresh=False):
        a = self.app
        f = a.features
        base = dict(times=[] if fresh else sorted(a.selection.times), priority=a.selection.priority)
        shared = fresh or f.shared_times.get()
        days = [deepcopy(base if shared else f.day_times.get(day, base)) for day in self._days()]
        return dict(court=dict(court), title=title, base=base, days=days, shared=shared,
                    daily_limit=self._limit(court), priority_label=a.priority_var.get())

    def _store(self, saved, active=None):
        a = self.app
        previous = a.settings.get("sports_presets", {})
        selected = a.settings.get("active_templates", {})
        account = self.client.account
        a.settings["sports_presets"] = {**previous, account: saved}
        if active is not None:
            a.settings["active_templates"] = {**selected, account: active}
        try:
            a.persist()
        except Exception:
            a.settings.update(sports_presets=previous, active_templates=selected)
            raise

    def template(self, action, request, *, court=None):
        self.sync()
        a = self.app
        if (not self.client or a.monitoring or a.busy or a.submitting or a.login_process
                or a.draining or self.directory.get("loading")):
            raise ValueError("请先登录并等待当前任务结束")
        saved = deepcopy(self._saved())
        key = request.get("id")
        title = request.get("title", "")
        if action not in ("template_load", "template_delete"):
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 32:
                raise ValueError("请输入 1 至 32 个字符的模板名称")
            title = title.strip()
            if any(v["title"]==title and (k!=key or action not in ("template_edit", "template_update"))
                   for k,v in saved.items()):
                raise ValueError("已有同名模板，请换一个名称")
        if action=="template_create":
            key = os.urandom(12).hex()
            saved[key] = self._capture(court or self.client.court, title, fresh=court is not None and court!=self.client.court)
            if court is None:
                self._store(saved, key)
                return
        elif not isinstance(key, str) or key not in saved:
            raise ValueError("模板已变更，请重新选择")
        elif action=="template_delete":
            del saved[key]
            self._store(saved)
            return
        elif action=="template_copy":
            saved[os.urandom(12).hex()] = dict(saved[key], title=title)
            self._store(saved)
            return
        elif action=="template_edit":
            saved[key] = dict(saved[key], title=title)
            if any(k in request for k in ("times", "priority", "daily_limit", "court")):
                self._edit_template(saved[key], request)
            self._store(saved)
            return
        elif action=="template_update":
            if not any(row["id"]==key and row["active"] for row in self.templates()):
                raise ValueError("请先在大厅选择该模板，再保存更改")
            saved[key] = self._capture(self.client.court, title)
            self._store(saved, key)
            return
        elif action!="template_load":
            raise ValueError("不支持的模板操作")
        item = saved[key]
        wanted = a.date.get()
        self._apply(item["court"], item, template=(saved,key))
        def loaded(slots, error):
            a.refreshed(slots, error)
            if not error and wanted and not a.both_days.get() and a.date.get()!=wanted:
                a.date.set(wanted)
                a.render()
                a.status.set("所选日期暂无场次")
        a.refresh(loaded)

    def presets(self):
        saved=self._saved()
        return [dict(title=saved[k]["title"],detail=saved[k]["detail"]) if k in saved else None
                for k in ("0","1","2")]

    def preset(self, action, index):
        self.sync()
        a, client = self.app, self.client
        f = a.features
        if type(index) is not int or index not in range(3):
            raise ValueError("请选择配置 1 至 3")
        if (not client or a.monitoring or a.busy or a.submitting or
                a.login_process or a.draining or self.directory.get("loading")):
            raise ValueError("请先登录、停止任务并等待当前操作完成")
        key=str(index)
        if action=="preset_load":
            item=self._saved().get(key)
            if not item:
                raise ValueError("此配置尚未保存")
            self._apply(item["court"],item)
            wanted = a.date.get()
            def loaded(slots,error):
                a.refreshed(slots,error)
                if not error and not item["both"] and a.date.get()!=wanted:
                    a.date.set(wanted)
                    a.render()
                    a.status.set("配置已加载，所选日期暂无场次")
            a.refresh(loaded)
            return
        if action!="preset_save":
            raise ValueError("不支持的配置操作")
        days=self._days()
        if not a.both_days.get() and a.date.get() not in days:
            raise ValueError("请先选择今天或明天")
        offset=0 if a.both_days.get() else days.index(a.date.get())
        base=dict(times=sorted(a.selection.times),priority=a.selection.priority)
        selections=[deepcopy(base if f.shared_times.get() else f.day_times.get(day,base)) for day in days]
        court=dict(client.court)
        mode=badminton_mode(court)
        place="任意场地" if mode=="time" else court["name"]
        label="双日" if a.both_days.get() else ("今天","明天")[offset]
        chosen=selections if a.both_days.get() else [selections[offset]]
        count=sum(len(row["times"]) for row in chosen)
        times="任意时段" if mode=="court" else f"{count} 个时段"
        item=dict(court=court,both=a.both_days.get(),offset=offset,shared=f.shared_times.get(),
                  tomorrow_first=f.tomorrow_first.get(),base=base,days=selections,
                  priority_label=a.priority_var.get(),interval=a.poll_seconds,
                  title=court["stadium_name"],detail=f"{place} · {label} · {times} · {a.poll_seconds} 秒")
        previous=a.settings.get("sports_presets",{})
        a.settings["sports_presets"]={**previous,client.account:{**self._saved(),key:item}}
        try:
            a.persist()
        except Exception:
            a.settings["sports_presets"]=previous
            raise
        a.status.set(f"已保存当前选择至配置 {index+1}")

    def cancel_order(self, token, confirm):
        self.sync()
        a, client = self.app, self.client
        orders = a.features.orders
        if not client or a.busy or a.submitting or a.monitoring or a.login_process or self.cancelling:
            raise ValueError("请先停止当前任务并等待请求结束")
        if orders.account != client.account or not isinstance(token,str) or not token:
            raise ValueError("请刷新本账号的官方预约")
        matches = [r for r in orders.visible if self.token(r)==token]
        if len(matches)!=1:
            raise ValueError("预约已变化，请刷新后重试")
        row = matches[0]
        same_court = (client.court["stadium_name"] in row.venue.split(" / ") and
                      (badminton_mode(client.court)=="time" or client.court["name"] in row.venue.split(" / ")))
        if badminton_mode(client.court)=="court":
            same_court = False
        note = "取消后也会移除该日该时段的勾选。" if same_court else ""
        if not confirm("取消预约",f"确认取消以下预约？\n{row.venue}\n{row.date}  {row.time}\n\n取消后名额将释放，学校的取消规则和次数限制仍然适用。{note}",parent=a,default="no"):
            return
        if a.client is not client or a.busy or a.monitoring or a.submitting or a.login_process:
            raise ValueError("账号或任务状态已变化，未取消")
        self.cancelling = a.submitting = True
        self.cancel_message = "正在核对官方明细并取消预约…"
        a.status.set(self.cancel_message)
        def perform():
            with client._lock:
                target=read_cancel_target(client.api,row)
                if a.client is not client or a._closing:
                    raise CatalogError("账号已变更，未提交取消")
                ok = cancel(client.api,target)
                if ok and hasattr(client, "release_cancelled_slot"):
                    try:
                        client.release_cancelled_slot(row, target)
                    except Exception:
                        logger.exception("应用内取消已确认，本地防重释放异常")
                return ok
        def done(ok,error):
            self.cancelling = a.submitting = False
            if a.client is not client:
                return
            if error or not ok:
                logger.warning("官方订单取消待核对 date=%s time=%s", row.date, row.time)
                self.cancel_message=str(error) if isinstance(error,CatalogError) else "取消结果待核对，请刷新官方记录，勿重复操作"
            else:
                logger.info("官方订单已确认取消 date=%s time=%s", row.date, row.time)
                queue = getattr(a, "booking_queue", None)
                if queue is not None:
                    try:
                        queue.engine.cancel_receipt(client.account, row)
                    except Exception:
                        logger.exception("取消后的队列执行记录更新失败")

                self.cancel_message="学校已确认取消，正在同步官方记录"
                orders.records=tuple(replace(r,state="cancelled",status_text="已取消") if r==row else r for r in orders.records)
                orders.render()
                a.completed_dates.discard(row.date)
                a.slot_locks.get(row.date,{}).pop(row.time,None)
                if hasattr(a, "_sync_slot_locks"):
                    a._sync_slot_locks()
                if same_court:
                    f = a.features
                    fallback = dict(times=sorted(a.selection.times),priority=a.selection.priority)
                    if f.shared_times.get():
                        for offset in (0,1):
                            f.day_times[(date.today()+timedelta(days=offset)).isoformat()] = dict(fallback)
                        f.shared_times.set(False)
                    selected=f.day_times.get(row.date,fallback)
                    f.day_times[row.date]=dict(selected,times=[t for t in selected["times"] if t!=row.time])
                    try:
                        a.persist()
                        saved=a.storage_load("task_snapshot")
                        if saved and saved.get("account")==client.account:
                            a.storage_save("task_snapshot",dict(saved,day_times=f.day_times))
                    except Exception:
                        self.cancel_message="学校已确认取消，本地勾选保存失败，请核对自动预约设置"
            a.status.set(self.cancel_message)
            orders.refresh()
        if a.work(perform,done) is False:
            self.cancelling = a.submitting = False
            self.cancel_message = "当前任务繁忙，未提交取消"
            raise ValueError(self.cancel_message)
