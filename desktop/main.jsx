import QueuePage from "./QueuePage";
import Logs from "./Logs";
import SportsPicker from "./SportsPicker";
import { WAKE_MODES, WakeOverlay } from "./WakePreview";
import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { invoke } from "@tauri-apps/api/core";
import {
  LayoutGrid,
  ListOrdered,
  Globe,
  CalendarDays,
  Ticket,
  ChartNoAxesCombined,
  Terminal,
  Settings2,
  ScanLine,
  ChevronRight,
  RefreshCw,
  Play,
  Square,
  Copy,
  Check,
  Zap,
  X,
  LoaderCircle,
  LogOut,
  Orbit,
  Search,
  Minus,
  Square as WinMax,
  ChevronUp,
  ChevronDown,
  FlaskConical,
} from "lucide-react";
import "./style.css";
import Strength from "./Strength";
import Pages from "./Pages";
import LiveText from "./LiveText";
import { verify } from "./verify";
import AgreementGate from "./Agreement";

const nav = [
  ["home", "预约大厅", LayoutGrid],
  ["plan", "预约计划", CalendarDays],
  ["queue", "多任务预约", ListOrdered],
  ["orders", "我的预约", Ticket],
  ["stats", "数据统计", ChartNoAxesCombined],
  ["logs", "运行日志", Terminal],
  ["settings", "系统设置", Settings2],
];
const demoMode = import.meta.env.MODE === "demo";
const browserMode = import.meta.env.MODE === "browser" || demoMode;
const captureMode = demoMode && typeof window !== "undefined" && new URLSearchParams(window.location.search).get("capture") === "1";
const framedDemo = demoMode && !captureMode;
async function call(action, extra = {}) {
  const payload = { ...extra, action };
  if (demoMode) {
    const { demoCall } = await import("./demoMock");
    return demoCall(action, extra);
  }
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
function dayParts(day) {
  const now = new Date();
  const delta = Math.round(
    (new Date(day + "T00:00:00") - now.setHours(0, 0, 0, 0)) / 86400000,
  );
  const wk = "周" + "日一二三四五六"[new Date(day + "T12:00:00").getDay()];
  const md = day.slice(5).replace("-", "/");
  return {
    title: ["今天", "明天"][delta] || wk,
    sub: `${md} ${wk}`,
  };
}
const locked = (s) => s.monitoring || s.submitting || s.busy || s.login_pending;
const badmintonMode = (s) =>
  String(s.court?.category_id) === "3" || s.court?.badminton_mode
    ? s.court?.badminton_mode === "court"
      ? "court"
      : "time"
    : "";
const canQueue = (s) => s.draining && !s.queued_action && !s.submitting && !s.monitoring && !s.login_pending;
const testWait = (s) =>
  s.test_processing ? "核对测试订单" : !s.test_mode && s.test_blocking > 0 ? "等待自动取消" : "";

function AtomicClock({ reduce, trayHidden }) {
  const ref = useRef(null);
  useEffect(() => {
    if (trayHidden) return;
    const tick = () => {
      if (!ref.current) return;
      const bj = new Date(Date.now() + 8 * 3600000);
      const hh = String(bj.getUTCHours()).padStart(2, "0");
      const mm = String(bj.getUTCMinutes()).padStart(2, "0");
      const ss = String(bj.getUTCSeconds()).padStart(2, "0");
      const d = Math.floor(bj.getUTCMilliseconds() / 100);
      ref.current.textContent = reduce ? `${hh}:${mm}:${ss}` : `${hh}:${mm}:${ss}.${d}`;
    };
    tick();
    const id = setInterval(tick, reduce ? 1000 : 100);
    return () => clearInterval(id);
  }, [reduce, trayHidden]);
  return <span ref={ref} className="hero-clock" aria-hidden="true">00:00:00.0</span>;
}

function TelemetryWave({ monitoring }) {
  const stroke = monitoring ? "#5df2b8" : "#a980ff";
  return (
    <svg viewBox="0 0 184 30" className="telemetry-wave" aria-hidden="true">
      <defs>
        <linearGradient id="tw-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={stroke} stopOpacity="0.34" />
          <stop offset="100%" stopColor={stroke} stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon
        points="0,29 0,18 16,20 33,15 49,21 66,18 82,22 98,19 115,21 131,16 148,22 164,20 180,21 180,29"
        fill="url(#tw-fill)"
      />
      <polyline
        fill="none"
        stroke={stroke}
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
        points="0,18 16,20 33,15 49,21 66,18 82,22 98,19 115,21 131,16 148,22 164,20 180,21"
      />
    </svg>
  );
}

function Day({ s, send, day, other, confirmSlot, setConfirmSlot }) {
  const mode = badmintonMode(s), allTimes = mode === "court";
  const { times, priority } = choice(s, day);
  const update = (extra) => send("selection", { day, times, priority, ...extra });
  const paused = s.stopped.includes(day);
  const done = s.monitoring && s.completed.includes(day);
  const slots = s.slots.filter((t) => t.date === day);
  const rows = [...new Set([...slots.map((t) => t.time), ...times])].sort();
  const selectable = rows.filter((time) => !slots.find((slot) => slot.time === time)?.paid);
  const [paintTimes, setPaintTimes] = useState(null);
  const paintRef = useRef({ active: false, add: true, moved: false, set: null });
  const activeTimes = paintTimes ?? times;
  const full = activeTimes.length > 0 && selectable.every((time) => activeTimes.includes(time));
  const { title, sub } = dayParts(day);

  useEffect(() => {
    const cancelPaint = () => {
      paintRef.current = { active: false, moved: false };
      setPaintTimes(null);
    };
    const endPaint = (event) => {
      const p = paintRef.current;
      if (!p.active || event.pointerId !== p.id) return;
      if (locked(s)) return cancelPaint();
      p.active = false;
      if (p.moved && p.set) {
        const next = [...p.set].sort();
        setPaintTimes(null);
        update({ times: next });
        setTimeout(() => { paintRef.current.moved = false; }, 0);
      } else {
        p.moved = false;
        setPaintTimes(null);
      }
    };
    window.addEventListener("pointerup", endPaint);
    window.addEventListener("pointercancel", cancelPaint);
    window.addEventListener("blur", cancelPaint);
    return () => {
      window.removeEventListener("pointerup", endPaint);
      window.removeEventListener("pointercancel", cancelPaint);
      window.removeEventListener("blur", cancelPaint);
    };
  }, [day, times, priority, locked(s)]);

  return (
    <section className="v-glass hud-corners day">
      <span className="c-tl" aria-hidden="true" />
      <span className="c-br" aria-hidden="true" />
      {s.monitoring && !paused && !done && <div className="scan-beam" aria-hidden="true" />}

      <div className="dayhead">
        <div className="day-title">
          <h3>{title}</h3>
          <span className="day-sub">{sub}</span>
          <span className="day-count">{allTimes ? "全时段" : `${activeTimes.length} 选`}</span>
        </div>
        <div className="day-actions">
          {done ? (
            <span className="checkup">成功 / 需核对</span>
          ) : s.monitoring ? (
            <button
              className={"day-pause-btn" + (paused ? " is-paused" : "")}
              disabled={done}
              onClick={() => send(paused ? "resume_day" : "stop_day", { day })}
            >
              {paused ? "恢复此日" : "停止此日"}
            </button>
          ) : (
            <>
              <button
                type="button"
                className="day-order-btn"
                aria-label={day + " 时段优先级"}
                disabled={locked(s)}
                onClick={() => update({ priority: priority === "latest" ? "earliest" : "latest" })}
              >
                {priority === "latest" ? "较晚优先" : "较早优先"}
              </button>
              {!allTimes && (
                <button
                  type="button"
                  className="column-toggle"
                  disabled={locked(s) || (!selectable.length && !times.length)}
                  aria-label={`${day} ${full ? "全不选" : "全选"}`}
                  title={s.settings.shared_times ? "仅修改当天，并关闭两日共用时段" : "仅修改当天"}
                  onClick={() => update({ times: full ? [] : selectable, independent: true })}
                >
                  {full ? "全不选" : "全选"}
                </button>
              )}
              {other && !allTimes && !s.settings.shared_times && (
                <button
                  type="button"
                  className="day-copy"
                  aria-label={`复制 ${day} 时段到另一天`}
                  title="复制到另一天"
                  disabled={locked(s)}
                  onClick={() => send("copy_day", { source: day, target: other })}
                >
                  <Copy size={12} />
                </button>
              )}
            </>
          )}
        </div>
      </div>

      <div className="slots-list">
        {rows.map((time) => {
          const slot = slots.find((t) => t.time === time);
          const chosen = allTimes || activeTimes.includes(time);
          const available =
            !slot?.locked && !slot?.paid && ["可约", "紧张"].includes(slot?.label) && slot.remaining > 0;
          const info =
            slot?.locked === "success"
              ? "已预约"
              : slot?.locked
                ? "待核对"
                : slot?.paid
                  ? "非免费"
                  : available
                    ? `余 ${slot.remaining} 位`
                    : slot?.label || "已满";
          const canDrag = !allTimes && !locked(s) && !slot?.paid;
          const cKey = `${day}|${time}`;
          const confirming = confirmSlot === cKey;
          const disabledRow = allTimes || locked(s) || (!chosen && !!slot?.paid);

          return (
            <div
              key={time}
              className={
                "v-slot" +
                (chosen && !allTimes ? " chosen" : "") +
                (confirming ? " is-confirm" : "") +
                (disabledRow ? " is-disabled" : "")
              }
            >
              <button
                type="button"
                className="slotcheck"
                aria-pressed={chosen}
                disabled={disabledRow}
                onPointerDown={(e) => {
                  if (e.button !== 0 || !canDrag) return;
                  const set = new Set(times);
                  if (chosen) set.delete(time);
                  else set.add(time);
                  paintRef.current = { id: e.pointerId, active: true, add: !chosen, moved: false, set, last: time };
                }}
                onPointerEnter={(e) => {
                  const p = paintRef.current;
                  if (!p.active || e.pointerId !== p.id || !canDrag || time === p.last) return;
                  p.moved = true;
                  const a = selectable.indexOf(p.last), b = selectable.indexOf(time);
                  for (const t of selectable.slice(Math.min(a, b), Math.max(a, b) + 1)) {
                    if (p.add) p.set.add(t);
                    else p.set.delete(t);
                  }
                  p.last = time;
                  setPaintTimes([...p.set]);
                }}
                onClick={() => {
                  if (paintRef.current.moved) return;
                  update({
                    times: chosen ? times.filter((t) => t !== time) : [...times, time],
                  });
                }}
              >
                {!allTimes && (
                  <i className="slot-box">{chosen && <Check size={11} strokeWidth={3} />}</i>
                )}
                <b>{time.replace("-", " - ")}</b>
                <span className="plasma-track" aria-hidden="true">
                  {available && (
                    <span
                      className={"plasma-fill" + (slot.remaining <= 2 ? " scarce" : "")}
                      style={{ width: `${Math.min(100, Math.max(22, slot.remaining * 12))}%` }}
                    />
                  )}
                </span>
                <span
                  className={
                    "slot-info" +
                    (slot?.locked === "success"
                      ? " open"
                      : available
                        ? slot.remaining <= 2
                          ? " scarce"
                          : " open"
                        : "")
                  }
                >
                  {info}
                </span>
              </button>

              {!mode && available && s.has_session && !locked(s) ? (
                <button
                  type="button"
                  className={"v-quick" + (confirming ? " confirming" : "")}
                  aria-label={"立即预约 " + day + " " + time}
                  onClick={(e) => {
                    e.stopPropagation();
                    if (confirming) {
                      setConfirmSlot(null);
                      send("book_now", {
                        index: s.slots.indexOf(slot),
                        court: s.court?.area_id,
                        date: day,
                        time,
                      });
                    } else {
                      setConfirmSlot(cKey);
                    }
                  }}
                >
                  {confirming ? "确认秒约" : <><Zap size={11} fill="currentColor" />秒约</>}
                </button>
              ) : (
                !mode && <span className="v-quick-spacer" aria-hidden="true" />
              )}
            </div>
          );
        })}
        {!slots.length && (
          <p className="no-data">
            <LiveText
              text={
                s.busy
                  ? "正在查询场次…"
                  : s.has_session
                    ? "暂无场次，请刷新余量"
                    : "登录后查看场次余量"
              }
            />
          </p>
        )}
      </div>
    </section>
  );
}

function PollStepper({ s, send }) {
  const [value, set] = useState(String(s.poll_seconds));
  useEffect(() => set(String(s.poll_seconds)), [s.poll_seconds]);
  const changed = value !== String(s.poll_seconds);
  const commit = async (nextVal) => {
    if (locked(s)) return;
    const r = await send("selection", { poll_seconds: String(nextVal) });
    if (r) set(String(r.poll_seconds));
  };
  return (
    <div className="console-row">
      <span className="console-label">查询间隔</span>
      <div className="stepper-box v-recess">
        <button
          type="button"
          className="step-btn"
          aria-label="减少查询间隔"
          disabled={locked(s) || Number(value) <= 1}
          onClick={() => commit(Math.max(1, (Number(value) || 10) - 1))}
        >
          −
        </button>
        <input
          id="poll-sec-input"
          aria-label="查询间隔秒数"
          disabled={locked(s)}
          inputMode="numeric"
          maxLength={4}
          value={value}
          onChange={(e) => set(e.target.value)}
          onBlur={() => { if (changed) commit(value); }}
          onKeyDown={(e) => { if (e.key === "Enter" && changed) commit(value); }}
        />
        <span className="unit-s">s</span>
        <button
          type="button"
          className="step-btn"
          aria-label="增加查询间隔"
          disabled={locked(s) || Number(value) >= 60}
          onClick={() => commit(Math.min(60, (Number(value) || 10) + 1))}
        >
          +
        </button>
      </div>
    </div>
  );
}

function MonitorStart({ s, send }) {
  const saved = s.monitor_start || "07:00";
  const [value, set] = useState(saved);
  useEffect(() => set(saved), [saved]);
  const saveTime = async (next) => {
    if (locked(s) || !next || next === saved) return;
    const result = await send("selection", { monitor_start: next });
    if (result) set(result.monitor_start);
  };
  return (
    <div className="console-row">
      <label className="console-label" htmlFor="monitor-start-input">每日开始预约</label>
      <input
        id="monitor-start-input"
        className="v-recess console-time"
        type="time"
        step="60"
        required
        aria-label="每日开始预约时间"
        value={value}
        disabled={locked(s)}
        onChange={(e) => { const v = e.target.value; set(v); saveTime(v); }}
      />
    </div>
  );
}

function RecentOrderLimit({ s, send }) {
  const saved = String(s.recent_order_limit ?? 5);
  const [value, set] = useState(saved);
  useEffect(() => set(saved), [saved]);
  const valid = /^[1-9]\d{0,3}$/.test(value) && Number(value) <= 1000;
  const saveLimit = async () => {
    if (valid && !locked(s) && value !== saved) {
      const result = await send("recent_order_limit_set", { limit: Number(value) });
      if (result && !result.error) set(String(result.recent_order_limit));
    }
  };
  return (
    <div className="console-row console-sep">
      <label className="console-label small" htmlFor="recent-order-limit">最近核对订单数（防重）</label>
      <div className="inline-unit">
        <input
          id="recent-order-limit"
          className="v-recess"
          type="number"
          min="1"
          max="1000"
          step="1"
          required
          aria-label="最近核对订单数"
          value={value}
          disabled={locked(s)}
          onChange={(e) => set(e.target.value)}
          onBlur={saveLimit}
          onKeyDown={(e) => { if (e.key === "Enter") saveLimit(); }}
        />
        <span>笔</span>
      </div>
    </div>
  );
}

function Lobby({ s, send, go, reduce, queueActive, trayHidden }) {
  const [confirmSlot, setConfirmSlot] = useState(null);
  const mode = badmintonMode(s);
  const dailyLimit = s.daily_limit !== false;
  const limitLocked = locked(s) || s.draining || !s.has_session;
  const dates = [...s.dates].sort();
  const active = s.both_days ? dates : [dates.includes(s.date) ? s.date : dates[0]];
  const status = s.cancelling
    ? "正在取消"
    : testWait(s) ||
      (s.submitting
        ? "提交中"
        : s.monitoring
          ? "监控中"
          : s.login_pending
            ? "等待认证"
            : s.draining
              ? s.queued_action
                ? "等待执行"
                : "收尾中"
              : s.busy
                ? "查询中"
                : "待启动");
  const selectedUnion = [...new Set(active.flatMap((d) => choice(s, d).times))];
  const orderedPref = [...new Set(String(s.settings?.ordered || "").split(",").map(t => t.trim()).filter(Boolean))];
  const prioritized = [
    ...orderedPref.filter((t) => selectedUnion.includes(t)),
    ...selectedUnion.filter((t) => !orderedPref.includes(t)),
  ];
  const totalCount = active.reduce((n, d) => n + choice(s, d).times.length, 0);
  const reorderPriority = (idx, delta) => {
    const nextIdx = idx + delta;
    if (locked(s) || nextIdx < 0 || nextIdx >= prioritized.length) return;
    const next = [...prioritized];
    [next[idx], next[nextIdx]] = [next[nextIdx], next[idx]];
    // Replace only visible positions, leaving other days’ preferences intact.
    let cursor = 0;
    const merged = orderedPref.map(t => selectedUnion.includes(t) ? next[cursor++] : t);
    send("settings_save", { values: { ordered: merged.concat(next.slice(cursor)).join(",") } });
  };

  useEffect(() => {
    if (!confirmSlot) return;
    const clear = () => setConfirmSlot(null);
    window.addEventListener("click", clear);
    return () => window.removeEventListener("click", clear);
  }, [confirmSlot]);

  return (
    <div className="lobby-cockpit">
      <div className="lobby-main">
        {/* Top Venue Glass Strip */}
        <div className="v-glass venue-strip">
          <section className="hero" data-monitoring={s.monitoring || undefined}>
            <span className={"eyebrow" + (s.monitoring ? " is-live" : "")}>{status}</span>
            <h2>{s.court?.stadium_name || "翔安校区健身房"}</h2>
            <p>
              · {[s.court?.name, dailyLimit ? "仅限免费场次" : "免费 · 允许多场"].filter(Boolean).join(" · ")}
            </p>
          </section>
          <SportsPicker s={s} send={send} compact />
        </div>

        {!s.has_session && !s.offline && (
          <div className="welcome">
            <ScanLine size={20} />
            <div>
              <h3>连接学校账号</h3>
              <p>点击「扫码登录」，用企业微信扫码并在手机上确认。</p>
            </div>
            <button className="v-reactor" disabled={locked(s)} onClick={() => send("login")}>
              扫码登录
            </button>
          </div>
        )}

        {/* Scope & Refresh Micro Toolbar */}
        <div className="toolbar">
          <div className="segments v-recess">
            {[["双日", null], ...dates.map((d) => [dayParts(d).title, d])].map(([label, d]) => (
              <button
                key={label}
                disabled={locked(s)}
                aria-pressed={d ? s.both_days === false && active[0] === d : s.both_days}
                onClick={() => send("selection", { both_days: !d, date: d || dates[0] })}
              >
                {label}
              </button>
            ))}
          </div>
          <span className="toolbar-status" role="status">
            {s.settings.shared_times
              ? "两日共用时段 · "
              : s.both_days
                ? s.settings.tomorrow_first
                  ? "明天优先 · "
                  : "今天优先 · "
                : ""}
            <LiveText text={s.test_status || (s.status && !/已更新|待启动/.test(s.status) ? s.status : "按住时段可拖拽连选")} />
          </span>
          {s.has_session && s.settings.notifications && !s.settings.hook_configured && (
            <button className="textlink" onClick={() => go("settings", "notifications")}>
              配置飞书 <ChevronRight size={12} />
            </button>
          )}
          <button
            className="refresh-slots"
            disabled={!!s.queued_action || (locked(s) && !canQueue(s)) || (!s.has_session && !s.offline)}
            onClick={() => send("refresh")}
          >
            <RefreshCw size={13} className={s.busy ? "spin" : ""} />
            刷新余量
          </button>
        </div>

        {/* Dual-Day / Single-Day Optical Matrix */}
        <div className={"days" + (active.length === 1 ? " is-single" : "")}>
          {active.map((day) => (
            <Day
              key={day}
              {...{ s, send, day, confirmSlot, setConfirmSlot }}
              other={active.find((d) => d !== day)}
            />
          ))}
        </div>
      </div>

      {/* Right 296px Quantum Engine Console */}
      <div className="lobby-console" aria-label="引擎控制台">
        <section className="v-glass hud-corners console-card">
          <span className="c-tl" aria-hidden="true" />
          <span className="c-br" aria-hidden="true" />
          <div className="orbital-row">
            <Strength monitoring={s.monitoring} seconds={s.poll_seconds} />
            <div className="orbital-meta">
              <div className="console-title">
                <span>BEIJING ATOMIC</span>
                <span className={s.monitoring ? "is-live" : ""}>{s.monitoring ? "SCAN" : "READY"}</span>
              </div>
              <AtomicClock reduce={reduce} trayHidden={trayHidden} />
              <div className="orbital-sub">
                <span>{s.poll_seconds}s 周期</span>
                <span>OCR {s.settings?.prewarm ? "ONNX" : "LAZY"}</span>
              </div>
            </div>
          </div>
          <div className="wave-box v-recess">
            <TelemetryWave monitoring={s.monitoring} />
          </div>
        </section>

        <section className="v-glass console-controls" aria-label="即时参数控制">
          <PollStepper s={s} send={send} />
          <MonitorStart s={s} send={send} />
          <div className="console-row console-sep daily-limit" aria-label="每日预约数量">
            <label htmlFor="daily-limit-switch" className="console-label bright">
              每天约到一场后停止
            </label>
            <input
              id="daily-limit-switch"
              className="v-switch"
              type="checkbox"
              role="switch"
              checked={dailyLimit}
              disabled={limitLocked}
              title={
                dailyLimit
                  ? "此运动每天最多成功一场，双日分别计算"
                  : mode === "court"
                    ? "已允许多场，将尝试该场地所有可预约时段"
                    : "已允许多场，将按优先级尝试多个时段"
              }
              onChange={(event) =>
                send("daily_limit", { enabled: event.target.checked, category: s.court.category_id })
              }
            />
          </div>
          <RecentOrderLimit s={s} send={send} />
        </section>

        <section className="v-glass console-card console-priority">
          <div className="console-title">
            <span className="prio-title">抢场优先队列</span>
            <span className="prio-count">{mode === "court" ? "ALL" : `已选 ${totalCount} 时段`}</span>
          </div>
          <div className="priority-preview no-scrollbar">
            {mode === "court" ? (
              <div className="priority-chip v-recess"><b>ALL</b><span>监控全部可约时段</span></div>
            ) : prioritized.length ? (
              prioritized.map((t, i) => (
                <div key={t} className="priority-chip v-recess">
                  <b>{i + 1}</b>
                  <span>{t.replace("-", " - ")}</span>
                  <div className="prio-btns">
                    <button
                      type="button"
                      aria-label={`上移 ${t}`}
                      disabled={locked(s) || i === 0}
                      onClick={() => reorderPriority(i, -1)}
                    >
                      <ChevronUp size={13} />
                    </button>
                    <button
                      type="button"
                      aria-label={`下移 ${t}`}
                      disabled={locked(s) || i === prioritized.length - 1}
                      onClick={() => reorderPriority(i, 1)}
                    >
                      <ChevronDown size={13} />
                    </button>
                  </div>
                </div>
              ))
            ) : (
              <div className="priority-empty">请在左侧勾选至少一个时段</div>
            )}
          </div>
        </section>

        {!queueActive && (
          <footer className="console-footer">
            {s.queued_action ? (
              <button className="v-reactor is-abort cancel-queue" onClick={() => send("stop")}>
                <Square size={13} fill="currentColor" />
                {s.queued_action === "start" ? "取消等待启动" : "取消等待刷新"}
              </button>
            ) : s.monitoring ? (
              <button className="v-reactor is-abort halt" title="同时暂停已启用的计划" onClick={() => send("stop")}>
                <Square size={13} fill="currentColor" />
                停止自动预约
              </button>
            ) : (
              <button
                className="v-reactor launch"
                disabled={
                  !!testWait(s) ||
                  (locked(s) && !canQueue(s)) ||
                  !s.has_session ||
                  (!totalCount && mode !== "court") ||
                  (!s.both_days && !s.dates.includes(s.date))
                }
                onClick={() => send("start")}
              >
                <Play size={14} fill="currentColor" />
                {s.cancelling ? "正在取消预约" : testWait(s) || (s.submitting ? "等待提交结果" : "开始自动预约")}
              </button>
            )}
          </footer>
        )}
      </div>
    </div>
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
    shellRef = useRef(),
    unfoldTimer = useRef(null),
    testing = useRef(false),
    busy = useRef(0);
  const [initialTab, tab] = useState("policy");
  const [follow, setFollow] = useState(true);
  const [logKind, setLogKind] = useState("all");
  const [reduce, motion] = useState(() => localStorage.getItem("reduce") === "1");
  const [cmdOpen, setCmdOpen] = useState(false);
  const [cmdQuery, setCmdQuery] = useState("");
  const [demoScale, setDemoScale] = useState(1);
  const [wakeMode, setWakeMode] = useState("ac");
  const [wakeRun, setWakeRun] = useState(0);
  const reducedNow = reduce || !!s?.verifyReduce;
  const trayHidden = !browserMode && s?.ui?.visible === false;
  useEffect(() => {
    document.documentElement.dataset.uiHidden = String(trayHidden);
    return () => { delete document.documentElement.dataset.uiHidden; };
  }, [trayHidden]);

  const playWake = (nextMode = wakeMode) => {
    const el = shellRef.current;
    if (!el || el.dataset.reduce === "true") return;
    setWakeMode(nextMode);
    clearTimeout(unfoldTimer.current);
    el.classList.remove("is-boot-unfold", "is-tray-unfold", "is-wake-ac", "is-wake-b", "is-wake-c");
    void el.offsetWidth;
    const cls = `is-wake-${nextMode}`;
    const dur = nextMode === "b" ? 720 : nextMode === "c" ? 460 : 520;
    el.classList.add(cls);
    setWakeRun((n) => n + 1);
    unfoldTimer.current = setTimeout(() => {
      el.classList.remove(cls);
      setWakeRun(0);
    }, dur);
  };

  useEffect(() => {
    window.__prepareUnfold = (kind) => {
      if (framedDemo) {
        playWake(wakeMode);
        return;
      }
      const el = shellRef.current;
      if (!el || el.dataset.reduce === "true") return;
      clearTimeout(unfoldTimer.current);
      el.classList.remove("is-boot-unfold", "is-tray-unfold");
      void el.offsetWidth;
      const cls = kind === "tray" ? "is-tray-unfold" : "is-boot-unfold";
      el.classList.add(cls);
      unfoldTimer.current = setTimeout(() => el.classList.remove(cls), 520);
    };
    return () => {
      delete window.__prepareUnfold;
      clearTimeout(unfoldTimer.current);
    };
  }, [wakeMode]);

  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
        setCmdQuery("");
      } else if (e.key === "Escape") {
        setCmdOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!framedDemo) return;
    const fit = () => {
      const sx = Math.max(0.25, (window.innerWidth - 32) / 1180);
      const sy = Math.max(0.25, (window.innerHeight - 68) / 680);
      setDemoScale(Math.min(1, sx, sy));
    };
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, []);

  useEffect(() => {
    if (reducedNow) return;
    const onMove = (e) => {
      for (const el of document.querySelectorAll(".v-glass")) {
        const r = el.getBoundingClientRect();
        if (e.clientX >= r.left - 80 && e.clientX <= r.right + 80 && e.clientY >= r.top - 80 && e.clientY <= r.bottom + 80) {
          const scale = el.offsetWidth ? r.width / el.offsetWidth : 1;
          el.style.setProperty("--gx", `${(e.clientX - r.left) / scale}px`);
          el.style.setProperty("--gy", `${(e.clientY - r.top) / scale}px`);
        }
      }
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    return () => window.removeEventListener("pointermove", onMove);
  }, [reducedNow]);

  function go(key, start = "policy") {
    tab(start);
    setPage(key);
    main.current?.scrollTo(0, 0);
  }

  async function send(action, extra) {
    if (disconnected.current || testing.current || s?.verify) return;
    if (
      browserMode &&
      action === "exit" &&
      !window.confirm("退出会结束桌面版和网页版共用的后台任务。若要继续预约，请只关闭标签页。确定退出？")
    )
      return;
    if (action === "snapshot" && busy.current) return;
    busy.current++;
    try {
      const r = await call(action, extra);
      if (testing.current) return r;
      if (browserMode && r.closed) {
        disconnected.current = true;
        fail("程序已退出，可以关闭此标签页。");
        return r;
      }
      if (r.error) {
        if (action === "snapshot" && String(r.error).includes("正在自动恢复")) return r;
        warn(r.error);
      } else if (action !== "snapshot") warn("");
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

  const startDrag = (e) => {
    if (browserMode || e.button !== 0 || e.target.closest("button,input,select,a")) return;
    if (e.detail === 2) {
      call("win_maximize").catch(() => {});
      return;
    }
    call("win_drag").catch(() => {});
  };

  if (!s || fatal)
    return (
      <div className="loading">
        {fatal ? (
          browserMode ? fatal : "本机服务连接中断，请关闭窗口并重新启动。"
        ) : (
          <>
            <LoaderCircle className="spin" />
            <LiveText text="正在连接本机预约服务…" />
          </>
        )}
      </div>
    );

  const queueActive = s.queue?.running || s.queue?.paused || s.queue?.busy;
  const controls = queueActive ? { ...s, busy: true } : s;
  const activeEngine = s.monitoring || queueActive;

  const shellNode = (
    <div ref={shellRef} className="shell v-shell" data-reduce={reducedNow}>
      {/* 42px Frameless Optical Glass Titlebar */}
      <header className="titlebar" onMouseDown={startDrag}>
        <div className="brand-inline">
          <div className="brand-mark" aria-hidden="true">X</div>
          <strong>XMU FIT</strong>
          <span className="brand-sep" aria-hidden="true">/</span>
          <h1>{nav.find((n) => n[0] === page)[1]}</h1>
          {demoMode && !captureMode && (
            <button
              className="title-test-pill"
              title="无账号离线交互体验 · 点击演示展开动效"
              onClick={() => window.__prepareUnfold?.("tray")}
            >
              DEMO · 免账号体验
            </button>
          )}
          {(s.test_mode || s.test_pending > 0 || s.test_processing || s.test_status) && (
            <button
              className="title-test-pill test-mode-notice"
              aria-label="查看预约测试模式设置"
              onClick={() => {
                go("settings", "policy");
                requestAnimationFrame(() => document.querySelector("#test-mode-toggle:enabled, #booking-test-mode:has(#test-mode-toggle:disabled)")?.focus());
              }}
              title={s.test_status || (s.test_minutes === 0 ? "新增预约成功后立即尝试取消" : `新增预约成功 ${s.test_minutes} 分钟后尝试取消`)}
            >
              <FlaskConical size={11} />
              {s.test_pending ? `测试 · ${s.test_pending} 笔待处理` : s.test_processing ? "核对测试订单" : s.test_mode ? (s.test_minutes === 0 ? "测试模式 · 立即取消" : `测试模式 · ${s.test_minutes} 分钟`) : "测试异常"}
            </button>
          )}
        </div>

        {/* Center Dynamic Holographic Status Capsule with Persistent Stop Guard */}
        <div className="status-capsule" data-live={activeEngine || undefined}>
          <i className="status-led" aria-hidden="true" />
          <span>
            {queueActive
              ? s.queue.paused
                ? "QUEUE PAUSED · 多任务已暂停"
                : "QUEUE ACTIVE · 光纤多任务调度中"
              : s.monitoring
                ? `SCANNING · ${s.poll_seconds}s · ${s.court?.stadium_name || ""}`
                : s.submitting
                  ? "BOOKING · 正在提交预约"
                  : `STANDBY · ${s.poll_seconds}s · ${s.plan.enabled ? (s.plan.mode === "once" ? "一次计划已启用" : "周计划已启用") : "未启用计划"}`}
          </span>
          {activeEngine && (
            <button
              className="capsule-stop"
              onClick={() => send(queueActive ? "queue_stop" : "stop")}
            >
              停止
            </button>
          )}
        </div>

        {/* Right Quick Access */}
        <div className="titlebar-right">
          <button
            className="cmd-trigger"
            title="打开全息指令面板 (Ctrl+K)"
            onClick={() => { setCmdOpen(true); setCmdQuery(""); }}
          >
            <Search size={13} />
            <kbd>Ctrl K</kbd>
          </button>
          <button
            className={"next" + (s.plan.enabled || queueActive ? " is-on" : "")}
            title={queueActive ? s.queue.message : s.plan.status}
            onClick={() => go(queueActive ? "queue" : "plan")}
          >
            {queueActive ? (s.queue.paused ? "队列暂停" : "队列运行") : s.plan.enabled ? "计划开启" : "未启用计划"}
          </button>
          <button
            className="profile"
            title={s.account}
            onClick={() => go("settings", "account")}
          >
            <i className={"acc-dot" + (s.has_session ? " on" : "")} aria-hidden="true" />
            <span>{s.account}</span>
          </button>
          {(!browserMode || demoMode) && (
            <div className="win-controls" aria-label="窗口控制">
              <button aria-label="最小化" title="最小化" onClick={() => !demoMode && call("win_minimize").catch(() => {})}><Minus size={13} /></button>
              <button aria-label="最大化" title="最大化" onClick={() => !demoMode && call("win_maximize").catch(() => {})}><WinMax size={11} /></button>
              <button className="win-close" aria-label="关闭窗口" title="关闭窗口" onClick={() => !demoMode && call("win_close").catch(() => {})}><X size={13} /></button>
            </div>
          )}
        </div>
      </header>

      {/* Body: 58px Laser Rail + Locked-Frame Active Page */}
      <div className="shell-body">
        <aside>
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
          </nav>
          <div className="rail-bottom">
            {!browserMode && (
              <button
                title="打开本地网页版"
                aria-label="打开本地网页版"
                disabled={s.offline}
                onClick={() => send("web_open")}
              >
                <Globe />
                <span>打开网页版</span>
              </button>
            )}
            <button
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
              className="rail-exit"
              disabled={s.submitting}
              onClick={() => send("exit")}
              title={browserMode ? "退出两端并结束任务" : "退出程序，结束后台任务"}
              aria-label="退出程序"
            >
              <LogOut />
              <span>退出程序</span>
            </button>
          </div>
        </aside>

        <div className="workspace">
          {!error && s.reminder_notice && (
            <div className="v-toast" role="status" aria-live="polite" aria-label="入场提醒" style={{ maxWidth: "min(520px, calc(100vw - 32px))", maxHeight: "50vh", overflowY: "auto", borderRadius: 16 }}>
              <span style={{ whiteSpace: "pre-line", overflowWrap: "anywhere" }}>{s.reminder_notice.text}</span>
              <button type="button" aria-label="关闭入场提醒" onClick={() => send("reminder_dismiss", { id: s.reminder_notice.id })}><X size={16} /></button>
            </div>
          )}
          {error && (
            <div className="v-toast is-err" role="alert">
              <i className="toast-dot" aria-hidden="true" />
              <span>{error}</span>
              <button aria-label="关闭提示" onClick={() => warn("")}><X size={13} /></button>
            </div>
          )}
          <main ref={main} className="locked-main">
            <div className="content" key={page}>
              {page === "home" ? (
                <Lobby s={controls} send={send} go={go} reduce={reducedNow} queueActive={queueActive} trayHidden={trayHidden} />
              ) : page === "queue" ? (
                <QueuePage s={s} send={send} go={go} />
              ) : page === "logs" ? (
                  <Logs s={s} send={send} follow={follow} setFollow={setFollow} kind={logKind} set={setLogKind} />
              ) : (
                <Pages key={initialTab} page={page} send={send} go={go} s={{ ...controls, initialTab }} browserMode={browserMode} />
              )}
            </div>
          </main>

          {!demoMode && s.notice && !cmdOpen && (
            <div className="cmd-overlay notice-overlay" role="dialog" aria-modal="true" aria-label={s.notice.title}>
              <div className="v-glass cmd-box notice-box" onClick={(e) => e.stopPropagation()}>
                <div className="notice-head">
                  <span className={"notice-badge" + (s.notice.is_update ? " is-update" : "")}>
                    {s.notice.is_update ? `UPDATE · v${s.notice.version}` : "ANNOUNCEMENT · 公告"}
                  </span>
                  <button aria-label="稍后提醒" onClick={() => send("notice_snooze", { id: s.notice.id })}>
                    <X size={14} />
                  </button>
                </div>
                <h3>{s.notice.title}</h3>
                {s.notice.message && <p className="notice-msg">{s.notice.message}</p>}
                <div className="notice-actions">
                  {s.notice.is_update && (
                    <button
                      type="button"
                      className="primary"
                      onClick={() => {
                        go("settings", "account");
                        send("notice_update", { id: s.notice.id });
                      }}
                    >
                      立即更新
                    </button>
                  )}
                  {s.notice.url && (
                    <button type="button" className="btn-ghost" onClick={() => send("notice_open", { id: s.notice.id })}>
                      查看详情
                    </button>
                  )}
                  <button type="button" className="btn-ghost" onClick={() => send("notice_snooze", { id: s.notice.id })}>
                    稍后提醒
                  </button>
                  <button type="button" className="btn-ghost" onClick={() => send("notice_dismiss", { id: s.notice.id })}>
                    {s.notice.is_update ? "不再提示" : "我知道了"}
                  </button>
                </div>
              </div>
            </div>
          )}

          {cmdOpen && (
            <div className="cmd-overlay" role="dialog" aria-label="全息指令面板" onClick={() => setCmdOpen(false)}>
              <div className="v-glass cmd-box" onClick={(e) => e.stopPropagation()}>
                <div className="cmd-head">
                  <Search size={14} />
                  <input
                    autoFocus
                    placeholder="全息指令：跳页、切换场馆、刷新余量、启停监控…"
                    value={cmdQuery}
                    onChange={(e) => setCmdQuery(e.target.value)}
                  />
                  <kbd>ESC</kbd>
                </div>
                <div className="cmd-list no-scrollbar">
                  {[
                    ...(s.monitoring
                      ? [["engine-stop", "停止自动预约监控", "ENGINE", () => send("stop")]]
                      : locked(controls) || s.queued_action || (!s.has_session && !s.offline) ? [] : [["engine-refresh", "刷新双日场次余量", "SYNC", () => send("refresh")]]),
                    ...nav.map(([key, name]) => [`page-${key}`, `前往 · ${name}`, "PAGE", () => go(key)]),
                    ...((locked(controls) || s.draining || !s.has_session) ? [] : s.presets || []).filter(Boolean).map((p) => [
                      `preset-${p.id}`,
                      `切换模板 · ${p.title}`,
                      "PRESET",
                      () => { go("home"); send("template_load", { id: p.id }); },
                    ]),
                  ]
                    .filter(([, label]) => !cmdQuery.trim() || label.toLowerCase().includes(cmdQuery.trim().toLowerCase()))
                    .map(([id, label, tag, runAct]) => (
                      <button key={id} onClick={() => { setCmdOpen(false); runAct(); }}>
                        <span>{label}</span>
                        <small>{tag}</small>
                      </button>
                    ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );

  if (!framedDemo) return shellNode;

  return (
    <div className="demo-stage" style={{ "--demo-scale": demoScale }}>
      <div className="demo-window-slot">
        <div className="demo-window">
          {shellNode}
          <WakeOverlay
            mode={wakeMode}
            runKey={wakeRun}
            live={activeEngine}
            page={nav.find((n) => n[0] === page)?.[1] || "预约大厅"}
          />
        </div>
      </div>
      <footer className="demo-caption">
        <div className="wake-switcher" role="group" aria-label="托盘唤醒动画预览">
          <span className="wake-switcher-lbl">唤醒预览</span>
          {WAKE_MODES.map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={wakeMode === id ? "is-on" : ""}
              onClick={() => playWake(id)}
            >
              {label}
            </button>
          ))}
        </div>
        <span className="demo-caption-links">
          <a href="https://github.com/SakuraLoveForever/XMU-Fit/releases/latest" target="_blank" rel="noreferrer">下载桌面版</a>
          <a href="https://github.com/SakuraLoveForever/XMU-Fit" target="_blank" rel="noreferrer">GitHub 仓库</a>
        </span>
      </footer>
    </div>
  );
}
createRoot(document.getElementById("root")).render(
  browserMode ? <App /> : <AgreementGate call={call}><App /></AgreementGate>,
);
