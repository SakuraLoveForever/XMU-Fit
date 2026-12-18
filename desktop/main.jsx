import Logs from "./Logs";
import SportsPicker from "./SportsPicker";
import TestMode, { TestModeNotice } from "./TestMode";
import React, { useState, useEffect, useLayoutEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { invoke } from "@tauri-apps/api/core";
import {
  LayoutGrid,
  Globe,
  CalendarDays,
  Ticket,
  ChartNoAxesCombined,
  ScrollText,
  Settings2,
  ScanLine,
  ChevronRight,
  RefreshCw,
  Timer,
  Play,
  Square,
  Copy,
  Check,
  ArrowUpRight,
  Activity,
  ShieldCheck,
  X,
  CalendarClock,
  LoaderCircle,
  UserRound,
  LogOut,
  Orbit,
} from "lucide-react";
import "./style.css";
import Strength from "./Strength";
import Pages from "./Pages";
import { verify } from "./verify";

const nav = [
  ["home", "预约大厅", LayoutGrid],
  ["plan", "预约计划", CalendarDays],
  ["orders", "我的预约", Ticket],
  ["stats", "数据统计", ChartNoAxesCombined],
  ["logs", "运行日志", ScrollText],
  ["settings", "系统设置", Settings2],
];
const browserMode = import.meta.env.MODE === "browser";
async function call(action, extra = {}) {
  const payload = { ...extra, action };
  if (!browserMode) return invoke("request", { payload });
  const response = await fetch("/api/request", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Fitness-Client": "browser" },
    body: JSON.stringify(payload),
    cache: "no-store",
    redirect: "error",
  });
  if (!response.ok) throw new Error("本机请求失败");
  return response.json();
}
function choice(s, day) {
  return (
    (!s.settings.shared_times && s.day_times[day]) || {
      times: s.times,
      priority: s.priority,
    }
  );
}
function dayName(day) {
  const now = new Date(),
    delta = Math.round(
      (new Date(day + "T00:00:00") - now.setHours(0, 0, 0, 0)) / 86400000,
    );
  return (
    (["今天", "明天"][delta] ||
      "周" + "日一二三四五六"[new Date(day + "T12:00:00").getDay()]) +
    "  " +
    day.slice(5).replace("-", "/")
  );
}
const locked = (s) => s.monitoring || s.submitting || s.busy || s.login_pending;
const badmintonMode = s => String(s.court?.category_id) === "3" || s.court?.badminton_mode
  ? s.court?.badminton_mode === "court" ? "court" : "time" : "";
function Day({ s, send, day, other }) {
  const mode = badmintonMode(s), allTimes = mode === "court";
  const { times, priority } = choice(s, day);
  const update = (extra) =>
    send("selection", { day, times, priority, ...extra });
  const paused = s.stopped.includes(day),
    done = s.monitoring && s.completed.includes(day);
  const slots = s.slots.filter((t) => t.date === day);
  const rows = [...new Set([...slots.map((t) => t.time), ...times])].sort();
  const selectable = rows.filter(time => !slots.find(slot => slot.time === time)?.paid);
  const full = times.length > 0 && selectable.every(time => times.includes(time));
  return (
    <section className="day">
      <div className="dayhead">
        <h3>{dayName(day)}</h3>
        {!allTimes && !s.monitoring && (
          <button className="column-toggle" disabled={locked(s) || (!selectable.length && !times.length)}
            aria-label={`${day} ${full ? "全不选" : "全选"}`}
            title={s.settings.shared_times ? "仅修改当天，并关闭两日共用时段" : "仅修改当天"}
            onClick={() => update({ times: full ? [] : selectable, independent: true })}>
            {full ? "全不选" : "全选"}
          </button>
        )}
        {done ? (
          <span className="checkup">成功 / 需核对</span>
        ) : s.monitoring ? (
          <span>{paused ? "已停止" : "监控中"}</span>
        ) : (
          <select
            aria-label={day + " 时段优先级"}
            disabled={locked(s)}
            value={priority}
            onChange={(e) => update({ priority: e.target.value })}
          >
            <option value="latest">较晚优先</option>
            <option value="earliest">较早优先</option>
          </select>
        )}
      </div>
      {rows.map((time) => {
        const slot = slots.find((t) => t.time === time),
          chosen = allTimes || times.includes(time);
        const available =
          !slot?.locked && !slot?.paid && ["可约", "紧张"].includes(slot?.label) && slot.remaining > 0;
        const info = slot?.locked === "success" ? "已预约" :
          slot?.locked ? "待核对" : slot?.paid ? "非免费" : available
          ? "余 " + slot.remaining + " 位"
          : slot?.label || "未返回";
        return (
          <div key={time} className={"slot" + (chosen ? " chosen" : "")}>
            <button
              className="slotcheck"
              aria-pressed={chosen}
              disabled={allTimes || locked(s) || (!chosen && !!slot?.paid)}
              onClick={() =>
                update({
                  times: chosen
                    ? times.filter((t) => t !== time)
                    : [...times, time],
                })
              }
            >
              {!allTimes && <i>{chosen && <Check size={13} strokeWidth={3} />}</i>}
              <b>{time.replace("-", " – ")}</b>
              <span
                className={
                  available ? (slot.remaining <= 2 ? "scarce" : "open") : ""
                }
              >
                {info}
              </span>
            </button>
            {!mode && <button
              className="instant"
              aria-label={"立即预约 " + day + " " + time}
              title="立即预约此时段"
              disabled={!available || locked(s) || !s.has_session}
              onClick={() =>
                send("book_now", {
                  index: s.slots.indexOf(slot),
                  court: s.court?.area_id,
                  date: day,
                  time,
                })
              }
            >
              <ArrowUpRight size={16} />
            </button>}
          </div>
        );
      })}
      {!slots.length && (
        <p className="no-data">
          {s.busy
            ? "正在查询场次…"
            : s.has_session
              ? "暂无场次，请刷新"
              : "登录后查看场次余量"}
        </p>
      )}
      <div className="dayfoot">
        <span>{allTimes ? "监控所选日期全部时段" : `已选 ${times.length} 个时段`}</span>
        {s.monitoring ? (
          <button
            disabled={done}
            onClick={() => send(paused ? "resume_day" : "stop_day", { day })}
          >
            {paused ? "恢复此日" : "停止此日"}
          </button>
        ) : (
          other && !allTimes &&
          !s.settings.shared_times && (
            <button
              disabled={locked(s)}
              onClick={() => send("copy_day", { source: day, target: other })}
            >
              <Copy size={13} />
              复制到另一天
            </button>
          )
        )}
      </div>
    </section>
  );
}
// Only refresh and restart can queue behind a stopped read. Never unlock an order.
const canQueue = s => s.draining && !s.queued_action && !s.submitting && !s.monitoring && !s.login_pending;
const testWait = s => s.test_processing ? "核对测试订单" : s.test_blocking > 0 ? "等待自动取消" : "";
function Lobby({ s, send, go }) {
  const mode = badmintonMode(s);
  const dailyLimit = s.daily_limit !== false;
  const limitLocked = locked(s) || s.draining || !s.has_session;
  const dates = [...s.dates].sort();
  const active = s.both_days
    ? dates
    : [dates.includes(s.date) ? s.date : dates[0]];
  const status = s.cancelling ? "正在取消预约" : testWait(s) || (s.submitting
    ? "正在提交"
    : s.monitoring
      ? "监控中"
      : s.login_pending
        ? "等待认证"
        : s.draining
          ? s.queued_action ? "等待执行" : "正在结束查询"
          : s.busy
          ? "正在查询"
          : "待启动");
  return (
    <>
      <section className="hero">
        <Strength />
        <div>
          <span className="eyebrow">
            <Activity size={16} /> {status}
          </span>
          <h2>{s.court?.stadium_name || "翔安校区健身房"}</h2>
          <p>{dailyLimit ? "仅限免费场次　/　每个日期成功一场后停止" : "仅限免费场次　/　按优先级尝试多个时段"}</p>
        </div>
      </section>
      <div className="taskline" role="status">
        <ShieldCheck size={17} />
        <div>
          {s.status || "请选择希望监控的时段"}
          {s.has_session &&
            s.settings.notifications &&
            !s.settings.hook_configured && (
              <button
                className="textlink"
                onClick={() => go("settings", "notifications")}
              >
                请配置或关闭飞书通知 <ChevronRight size={14} />
              </button>
            )}
          {s.plan.enabled && (
            <button className="textlink" onClick={() => go("plan")}>
              {s.plan.status || "计划已启用"} <ChevronRight size={14} />
            </button>
          )}
        </div>
      </div>
      {!s.has_session && !s.offline && (
        <div className="welcome">
          <ScanLine size={30} />
          <div>
            <h3>连接学校账号</h3>
            <p>点击「扫码登录」，用企业微信扫码并在手机上确认。</p>
          </div>
          <button
            className="primary"
            disabled={locked(s)}
            onClick={() => send("login")}
          >
            扫码登录
          </button>
        </div>
      )}
      <SportsPicker s={s} send={send} />
      <MonitorStart s={s} send={send} />
      <RecentOrderLimit s={s} send={send} />
      <TestMode s={s} send={send} />
      <section className="daily-limit" aria-label="每日预约数量">
        <label>
          <input type="checkbox" checked={dailyLimit} disabled={limitLocked}
            onChange={event=>send("daily_limit",{enabled:event.target.checked,category:s.court.category_id})}/>
          <span>每天约到一场后停止</span>
        </label>
        <p role="status">{dailyLimit
          ? "此运动每天最多成功一场，双日模式分别计算。"
          : mode === "court"
            ? "已允许多场，将尝试该场地在所选日期的所有可预约时段，请确认可参加的时间。"
            : "已允许多场，将按优先级尝试所有勾选时段，可能预约成功多场。"}
          {limitLocked ? " 停止任务并等待当前操作结束后可修改。" : " 此开关按运动单独保存。"}
        </p>
      </section>
      <div className="toolbar">
        <h2>{mode === "court" ? "监控全部时段" : "选择时段"}</h2>
        <div className="segments">
          {[
            ["双日", null],
            ...dates.map((d) => [dayName(d).split(" ")[0], d]),
          ].map(([label, d]) => (
            <button
              key={label}
              disabled={locked(s)}
              aria-pressed={
                d ? s.both_days === false && active[0] === d : s.both_days
              }
              onClick={() =>
                send("selection", { both_days: !d, date: d || dates[0] })
              }
            >
              {label}
            </button>
          ))}
        </div>
        <button
          className="refresh-slots"
          disabled={!!s.queued_action || (locked(s) && !canQueue(s)) || (!s.has_session && !s.offline)}
          onClick={() => send("refresh")}
        >
          <RefreshCw size={15} className={s.busy ? "spin" : ""} />
          刷新
        </button>
      </div>
      <div className="days">
        {active.map((day) => (
          <Day
            key={day}
            {...{ s, send, day }}
            other={active.find((d) => d !== day)}
          />
        ))}
      </div>
      <p className="lobbyhint">
        {s.settings.shared_times
          ? "两天共用所选时段。使用单列全选或全不选会切换为各日独立。"
          : s.both_days
            ? s.settings.tomorrow_first
              ? "明天优先。"
              : "今天优先。"
            : ""}
        {mode === "court" ? "指定场地的所有可预约时段都会监控，无需勾选。" :
          mode === "time" ? "按优先级监控勾选时段，同馆任意免费场地有余量即可尝试。" :
          "勾选的时段都会尝试预约，右侧箭头可立即预约。"}
        {dailyLimit ? "每个日期首次成功后停止该日预约。" : "已关闭每天一场限制，可能预约多个时段。"}
        {s.monitoring ? "停止后仍须等待在途订单结果。" : ""}
      </p>
    </>
  );
}
function RecentOrderLimit({ s, send }) {
  const saved = String(s.recent_order_limit ?? 5);
  const [value, set] = useState(saved);
  useEffect(() => set(saved), [saved]);
  const valid = /^[1-9]\d{0,3}$/.test(value) && Number(value) <= 1000;
  return (
    <form className="monitor-start" onSubmit={async event => {
      event.preventDefault();
      if (valid && !locked(s) && value !== saved) {
        const result = await send("recent_order_limit_set", { limit: Number(value) });
        if (result && !result.error) set(String(result.recent_order_limit));
      }
    }}>
      <label>
        <ShieldCheck size={17} />
        最近核对订单数
        <input type="number" min="1" max="1000" step="1" required aria-label="最近核对订单数"
          aria-describedby="order-limit-help" value={value} disabled={locked(s)} onChange={e => set(e.target.value)} />
        笔
      </label>
      <button disabled={locked(s) || !valid || value === saved} type="submit">保存数量</button>
      <p id="order-limit-help">当前核对最近 {saved} 笔。同步预约和测试取消时，仍会检查有效订单、待确认订单及取消目标，防止重复预约。</p>
    </form>
  );
}
function MonitorStart({ s, send }) {
  const saved = s.monitor_start || "07:00";
  const [value, set] = useState(saved);
  useEffect(() => set(saved), [saved]);
  return (
    <form className="monitor-start" onSubmit={async event => {
      event.preventDefault();
      const result = await send("selection", { monitor_start: value });
      if (result) set(result.monitor_start);
    }}>
      <label>
        <CalendarClock size={17} />
        每日开始预约
        <input type="time" step="60" required aria-label="每日开始预约时间"
          value={value} disabled={locked(s)} onChange={event => set(event.target.value)} />
        北京时间
      </label>
      <button disabled={locked(s) || value === saved} type="submit">保存时间</button>
      <p>每天运动 07:00 开放。当前设置 {saved}，提前启动会等待到点，已过时间则立即监控。预约计划使用计划内的时间。</p>
    </form>
  );
}
function CommandBar({ s, send, page, go }) {
  const mode = badmintonMode(s);
  const dailyLimit = s.daily_limit !== false;
  const [value, set] = useState(String(s.poll_seconds));
  useEffect(() => set(String(s.poll_seconds)), [s.poll_seconds]);
  const changed = value !== String(s.poll_seconds);
  const dates = s.both_days ? s.dates : [s.date];
  const count = dates.reduce((n, d) => n + choice(s, d).times.length, 0);
  return (
    <footer>
      {page === "home" ? (
        <>
          <label>
            <Timer size={17} />
            查询间隔{" "}
            <input
              aria-label="查询间隔秒数"
              disabled={locked(s)}
              inputMode="numeric"
              maxLength={6}
              value={value}
              onChange={(e) => set(e.target.value)}
            />{" "}
            秒
          </label>
          {changed && (
            <button
              disabled={locked(s)}
              onClick={async () => {
                const r = await send("selection", { poll_seconds: value });
                if (r) set(String(r.poll_seconds));
              }}
            >
              应用
            </button>
          )}
          <span>
            {mode === "court" ? "全部时段" : <>已选 <b>{count}</b> 个时段</>}
            {dailyLimit ? " · 每天一场" : " · 允许多场"}
          </span>
        </>
      ) : (
        <button onClick={() => go("home")}>
          <Activity size={16} />
          {s.status || "返回大厅"}
        </button>
      )}
      {s.queued_action ? (
        <button className="halt cancel-queue" onClick={() => send("stop")}>
          <Square size={14} /> {s.queued_action === "start" ? "取消等待启动" : "取消等待刷新"}
        </button>
      ) : s.monitoring ? (
        <button
          className="halt"
          title="同时暂停已启用的计划"
          onClick={() => send("stop")}
        >
          <Square size={14} fill="currentColor" />
          停止自动预约
        </button>
      ) : (
        <button
          className="primary launch"
          disabled={
            changed ||
            !!testWait(s) ||
            (locked(s) && !canQueue(s)) ||
            !s.has_session ||
            (!count && mode !== "court") ||
            (!s.both_days && !s.dates.includes(s.date))
          }
          onClick={() => send("start")}
        >
          <Play size={16} fill="currentColor" />
          {s.cancelling ? "正在取消预约" : testWait(s) || (s.submitting ? "等待提交结果" : "开始自动预约")}
        </button>
      )}
    </footer>
  );
}
function App() {
  const [s, update] = useState(null),
    [page, setPage] = useState("home"),
    [error, warn] = useState(""),
    [fatal, fail] = useState(false);
  const rev = useRef(-1),
    disconnected = useRef(false),
    main = useRef(),
    testing = useRef(false),
    busy = useRef(0),
    locateTestMode = useRef(false);
  const [initialTab, tab] = useState("policy");
  const [follow, setFollow] = useState(true);
  const [logKind, setLogKind] = useState("all");
  const [reduce, motion] = useState(
    () => localStorage.getItem("reduce") === "1",
  );
  function go(key, start = "policy") {
    tab(start);
    setPage(key);
    main.current?.scrollTo(0, 0);
  }
  function showTestMode() {
    locateTestMode.current = true;
    go("home");
    requestAnimationFrame(focusTestMode);
  }
  function focusTestMode() {
    const section = document.getElementById("booking-test-mode");
    if (!locateTestMode.current || !section) return;
    locateTestMode.current = false;
    section.scrollIntoView({ block: "center", behavior: "instant" });
    const toggle = section.querySelector("#test-mode-toggle");
    (toggle && !toggle.disabled ? toggle : section).focus({ preventScroll: true });
  }
  useLayoutEffect(focusTestMode, [page]);
  async function send(action, extra) {
    // The isolated verifier publishes synthetic snapshots and uses call() directly.
    // Component effects must not replace those snapshots with backend responses.
    if (disconnected.current || testing.current || s?.verify) return;
    if (browserMode && action === "exit" &&
        !window.confirm("退出会结束桌面版和网页版共用的后台任务。若要继续预约，请只关闭标签页。确定退出？")) return;
    if (action === "snapshot" && busy.current) return;
    busy.current++;
    try {
      const r = await call(action, extra);
      // A request started before verification may finish after the harness takes over.
      if (testing.current) return r;
      if (browserMode && r.closed) {
        disconnected.current = true;
        fail("程序已退出，可以关闭此标签页。");
        return r;
      }
      if (r.error) warn(r.error);
      else if (action !== "snapshot") warn("");
      if (r.ui) {
        if (rev.current !== r.ui.revision) {
          rev.current = r.ui.revision;
          go(nav.find((n) => n[1] === r.ui.page)?.[0] || "home");
        }
        update(r);
      }
      return r;
    } catch {
      if (!disconnected.current) {
        disconnected.current = browserMode;
        fail(browserMode ? "本机连接中断。请重新打开本地网页版，核对预约状态后再操作。" : true);
      }
    } finally {
      busy.current--;
    }
  }
  useEffect(() => {
    send("snapshot");
    const timer = setInterval(() => {
      if (!testing.current) send("snapshot");
    }, 850);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (s?.verify && !testing.current) {
      testing.current = true;
      verify({ go, update, call, s, nav, setFollow, setLogKind }).catch(async (e) => {
        await call("verify_result", { report: { failed: String(e) } });
        await call("exit");
      });
    }
  }, [s]);
  useEffect(() => {
    if (s?.runtime?.platform !== "darwin") return;
    const revealFocus = ({target}) => {
      if (!(target instanceof Element) || !target.matches("input,select,textarea,button,summary")) return;
      const panel = target.closest("main");
      if (!panel) return;
      const rect = target.getBoundingClientRect(), bounds = panel.getBoundingClientRect();
      if (rect.top < Math.max(0, bounds.top) || rect.bottom > Math.min(innerHeight, bounds.bottom))
        target.scrollIntoView({block: "center", inline: "nearest", behavior: "auto"});
    };
    // Native listeners also receive WebKit date-control focus events.
    document.addEventListener("focus", revealFocus, true);
    document.addEventListener("focusin", revealFocus, true);
    return () => {
      document.removeEventListener("focus", revealFocus, true);
      document.removeEventListener("focusin", revealFocus, true);
    };
  }, [s?.runtime?.platform]);
  if (!s || fatal)
    return (
      <div className="loading">
        {fatal ? (
          browserMode ? fatal : "本机服务连接中断，请关闭窗口并重新启动。"
        ) : (
          <>
            <LoaderCircle className="spin" />
            正在连接本机预约服务…
          </>
        )}
      </div>
    );
  return (
    <div className="shell" data-reduce={reduce || !!s.verifyReduce}>
      <aside>
        <div className="brand">
          <img
            src={new URL("./src-tauri/icon.png", import.meta.url).href}
            alt=""
          />
          <strong>XMU FIT</strong>
        </div>
        <nav aria-label="功能区">
          {nav.map(([key, name, Icon]) => (
            <button
              key={key}
              title={name}
              aria-label={name}
              aria-current={key === page ? "page" : undefined}
              onClick={() => go(key)}
            >
              <Icon />
              <span>{name}</span>
            </button>
          ))}
          {!browserMode && (
            <button title="打开本地网页版" aria-label="打开本地网页版"
              disabled={s.offline} onClick={() => send("web_open")}>
              <Globe />
              <span>打开网页版</span>
            </button>
          )}
        </nav>
        <button
          className="exit"
          title="减少动态效果"
          aria-label="减少动态效果"
          aria-pressed={reduce}
          onClick={() => {
            localStorage.setItem("reduce", reduce ? "0" : "1");
            motion(!reduce);
          }}
        >
          <Orbit />
          <span>减少动效</span>
        </button>
        <button
          disabled={s.submitting}
          onClick={() => send("exit")}
          title={browserMode ? "退出两端并结束任务。仅关闭标签页可继续预约" : "退出程序，结束后台任务"}
          aria-label="退出程序"
        >
          <LogOut />
          <span>退出程序</span>
        </button>
      </aside>
      <div className="workspace">
        <header>
          <h1>{nav.find((n) => n[0] === page)[1]}</h1>
          <button
            className="next"
            title={s.plan.status}
            onClick={() => go("plan")}
          >
            <CalendarClock size={16} />
            {s.plan.enabled ? s.plan.status || "计划已启用" : "未启用计划"}
          </button>
          <button
            className="profile"
            title={s.account}
            onClick={() => go("settings", "account")}
          >
            <UserRound size={16} />
            <span>{s.account}</span>
            <ChevronRight size={14} />
          </button>
        </header>
        <TestModeNotice s={s} onLocate={showTestMode} />
        {error && (
          <div role="alert">
            {error}
            <button aria-label="关闭提示" onClick={() => warn("")}>
              <X size={16} />
            </button>
          </div>
        )}
        <main ref={main} className={page === "logs" ? "logs-main" : undefined}>
          <div className="content" key={page}>
            {page === "home" ? (
              <Lobby {...{ s, send, go }} />
            ) : page === "logs" ? (
              <Logs s={s} follow={follow} setFollow={setFollow} kind={logKind} set={setLogKind} />
            ) : (
              <Pages
                key={initialTab}
                page={page}
                send={send}
                s={{ ...s, initialTab }}
              />
            )}
          </div>
        </main>
        {(page === "home" || s.monitoring || s.submitting) && (
          <CommandBar {...{ page, s, send, go }} />
        )}
      </div>
    </div>
  );
}
createRoot(document.getElementById("root")).render(<App />);
