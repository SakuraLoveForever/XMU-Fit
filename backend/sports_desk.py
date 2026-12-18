"""Desktop sports selections and account-bound, confirmed cancellation."""
from dataclasses import replace
from copy import deepcopy
from diagnostics import logger
from booking import badminton_mode, is_badminton
from datetime import date, timedelta
import hashlib
import hmac
import os

MAIN_SPORTS = ("健身房", "羽毛球", "乒乓球", "网球")
from sports_catalog import Catalog, CatalogError, read_cancel_target, cancel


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
        elif action == "catalog_apply":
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
            court = {**venue,**area}
            if mode:
                court["badminton_mode"] = mode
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

    def _apply(self, court, preset=None):
        a, client = self.app, self.client
        f = a.features
        a.stop(manual=True, pause_plan=False)
        client.use_court(court)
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
            a.both_days.set(preset["both"])
            a.date.set(days[preset["offset"]])
            a.poll_seconds = preset["interval"]
            a.poll_seconds_var.set(str(a.poll_seconds))
            f.shared_times.set(preset["shared"])
            f.tomorrow_first.set(preset["tomorrow_first"])
            a.selection.times=set(preset["base"]["times"])
            a.selection.priority=preset["base"]["priority"]
            a.priority_var.set(preset["priority_label"])
            f.day_times.update(dict(zip(days,deepcopy(preset["days"]))))
            a.remember_selection()
            self.directory={}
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
                return cancel(client.api,target)
        def done(ok,error):
            self.cancelling = a.submitting = False
            if a.client is not client:
                return
            if error or not ok:
                logger.warning("官方订单取消待核对 date=%s time=%s", row.date, row.time)
                self.cancel_message=str(error) if isinstance(error,CatalogError) else "取消结果待核对，请刷新官方记录，勿重复操作"
            else:
                logger.info("官方订单已确认取消 date=%s time=%s", row.date, row.time)
                self.cancel_message="学校已确认取消，正在同步官方记录"
                orders.records=tuple(replace(r,state="cancelled",status_text="已取消") if r==row else r for r in orders.records)
                orders.render()
                a.completed_dates.discard(row.date)
                a.slot_locks.get(row.date,{}).pop(row.time,None)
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
