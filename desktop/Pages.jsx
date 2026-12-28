import React, { useEffect, useRef, useState } from "react";
import TestMode from "./TestMode";
import { receiptKey, resolveReceipt } from "./orderSelection";
import { QRCodeSVG } from "qrcode.react";
import LiveText from "./LiveText";
import {
  RefreshCw,
  ChevronLeft,
  ChevronRight,
  Eye,
  EyeOff,
  X,
  Globe,
  BarChart3,
  Inbox,
} from "lucide-react";
import "./pages.css";
import SlotRules from "./SlotRules";
import Insights, { parseStats } from "./Insights";
import { AgreementDocument } from "./Agreement";

const EVENTS = {
  preflight_failed: "开抢前预检失败",
  login_expired: "登录失效",
  result_unknown: "结果未知",
  booking_failed: "预约未成功",
  missed_plan: "错过计划",
  task_stopped: "任务停止",
  network_down: "网络异常",
};
const weekNames = [..."一二三四五六日"];
const selectedDays = (value) => String(value || "").split(",").filter(Boolean).map(Number);

function useDraft(source = {}) {
  const [value, setValue] = useState(source);
  const [dirty, setDirty] = useState(false);
  const serialized = JSON.stringify(source);
  useEffect(() => {
    if (!dirty) setValue(JSON.parse(serialized));
  }, [serialized, dirty]);
  return [
    value,
    (key, val) => {
      setDirty(true);
      setValue((x) => ({ ...x, [key]: val }));
    },
    () => setDirty(false),
    dirty,
  ];
}

function parseExceptions(str = "") {
  return String(str || "")
    .split(",")
    .filter(Boolean)
    .map((row) => row.split("="))
    .filter(([d, f]) => /^\d{4}-\d{2}-\d{2}$/.test(d) && ["0", "1"].includes(f))
    .map(([date, flag]) => ({ date, mode: flag === "1" ? "enable" : "rest" }));
}

function serializeExceptions(list) {
  return list
    .slice()
    .sort((a, b) => a.date.localeCompare(b.date))
    .map((e) => `${e.date}=${e.mode === "enable" ? "1" : "0"}`)
    .join(",");
}

function bjDateStr(offsetDays = 0) {
  const d = new Date(Date.now() + 8 * 3600000 + offsetDays * 86400000);
  return d.toISOString().slice(0, 10);
}

function padTime(value, fallback = "07:00") {
  const match = /^(\d{1,2}):(\d{1,2})$/.exec(String(value || "").trim());
  if (!match) return fallback;
  return `${match[1].padStart(2, "0")}:${match[2].padStart(2, "0")}`;
}

function normalizeStamp(value) {
  const raw = String(value || "").trim().replace(" ", "T");
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{1,2}:\d{1,2})/.exec(raw);
  return match ? `${match[1]}T${padTime(match[2])}` : raw.slice(0, 16);
}

function nextTriggerStamp(openTime = "07:00") {
  const hhmm = padTime(openTime);
  const nowBJ = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 16);
  const todayStamp = `${bjDateStr(0)}T${hhmm}`;
  return todayStamp > nowBJ ? todayStamp : `${bjDateStr(1)}T${hhmm}`;
}

function formatCourtLabel(court) {
  if (!court || typeof court !== "object") return "翔安校区健身房";
  const mode = court.badminton_mode || (String(court.category_id || "") === "3" ? "time" : "");
  const place = mode === "time" ? "任意场地" : court.name || "";
  return [court.project_name, court.stadium_name, place].filter(Boolean).join(" · ") || "翔安校区健身房";
}

function courtScopeKey(court) {
  if (!court || typeof court !== "object" || !court.stadium_id || !court.venue_id) return "";
  const mode = court.badminton_mode || (String(court.category_id || "") === "3" ? "time" : "");
  const area = mode === "time" ? "" : String(court.area_id || "");
  return [court.category_id || "", court.stadium_id, court.venue_id, area, mode].map(String).join("|");
}

function formatTimelineSlots(slots, courtMode) {
  if (courtMode) return "全部时段";
  if (!slots.length) return "沿用大厅";
  return slots.length > 2 ? `${slots.slice(0, 2).join(" / ")} +${slots.length - 2}` : slots.join(" / ");
}

/* ---------- PAGE 2: PLAN (Exact 2-Column Locked-Frame Timeline) ---------- */
function Plan({ s, run, busy, go }) {
  const p = s.plan || {};
  const [v, set, reset, dirty] = useDraft({
    ...Object.fromEntries(["once", "open_time", "offset", "preflight", "exceptions"].map((k) => [k, p[k] ?? ""])),
    mode: p.mode === "once" && (p.enabled || p.has_saved_once) ? "once" : "weekly",
    weekdays: selectedDays(p.weekdays).filter((d) => !p.weekly_rules?.[d - 1]?.rest).join(","),
    weekly_rules: p.weekly_rules || {},
    weekly_priority: p.weekly_priority || Object.values(p.weekly_rules || {}).find((r) => r?.priority)?.priority || "latest",
  });
  const court = s.court?.badminton_mode === "court";
  const currentCourtLabel = formatCourtLabel(s.court);
  const savedCourtLabel = p.court ? formatCourtLabel(p.court) : "";
  const courtMismatch = Boolean(
    p.court_mismatch ??
      (p.court && s.court && courtScopeKey(p.court) && courtScopeKey(s.court) && courtScopeKey(p.court) !== courtScopeKey(s.court)),
  );
  const days = selectedDays(v.weekdays);
  const liveSlots = [...new Set((s.slots || []).filter((x) => x.paid !== true).map((x) => x.time))].sort();
  const liveSet = new Set(liveSlots);
  const hasLiveSlots = liveSlots.length > 0;
  const staleWeeklySlots =
    !court && hasLiveSlots
      ? [...new Set(days.flatMap((day) => (v.weekly_rules[day - 1]?.times || []).filter((t) => !liveSet.has(t))))].sort()
      : [];
  const special = Object.entries(p.day_rules || {}).filter(([day]) => day.includes("-"));
  const staleSpecialDays =
    !court && hasLiveSlots
      ? special
          .filter(([, rule]) => !rule?.rest && (rule?.times || []).some((t) => !liveSet.has(t)))
          .map(([day]) => day)
      : [];
  const missing = days.filter((day) => !court && !v.weekly_rules[day - 1]?.times?.length);
  const issue =
    v.mode !== "weekly"
      ? ""
      : !days.length
        ? "请选择至少一个入场星期"
        : staleWeeklySlots.length
          ? `已选时段包含不属于「${currentCourtLabel}」的旧时段：${staleWeeklySlots.join("、")}，请先移除并重选`
          : staleSpecialDays.length
            ? `特殊日期（${staleSpecialDays.join("、")}）包含不属于当前场馆的旧时段，请先编辑或删除`
            : missing.length
              ? `请为${missing.map((d) => "周" + weekNames[d - 1]).join("、")}选择时段`
              : "";

  const [focus, choose] = useState(days[0] || 1);
  const active = focus;
  const current = v.weekly_rules[active - 1] || {};
  const times = current.times || [];
  const activeStaleTimes = !court && hasLiveSlots ? times.filter((t) => !liveSet.has(t)) : [];
  const allSlots = hasLiveSlots
    ? liveSlots
    : [
        ...new Set([
          ...(s.times || []),
          ...Object.values(v.weekly_rules || {}).flatMap((r) => r?.times || []),
        ]),
      ].sort();

  const [newExDate, setNewExDate] = useState(() => bjDateStr(2));
  const [newExMode, setNewExMode] = useState("rest");
  const exceptions = parseExceptions(v.exceptions);
  const [custom, editCustom] = useState(null);
  const [customTimes, setCustomTimes] = useState([]);
  const staleCustomTimes = !court && hasLiveSlots ? customTimes.filter((t) => !liveSet.has(t)) : [];
  function openRule(day) {
    editCustom(day);
    setCustomTimes(p.day_rules?.[day]?.times || []);
  }
  const conflicts = (day) => exceptions.some(e => e.date === day) || parseExceptions(p.exceptions).some(e => e.date === day);
  const locked = busy || s.busy || s.monitoring || s.submitting || s.login_pending;

  function toggleDay(day) {
    const next = days.includes(day) ? days.filter((d) => d !== day) : [...days, day];
    if (next.includes(day)) choose(day);
    set("weekdays", next.sort((a, b) => a - b).join(","));
  }

  function toggleSlot(slot) {
    const nextTimes = times.includes(slot) ? times.filter((x) => x !== slot) : [...times, slot].sort();
    set("weekly_rules", { ...v.weekly_rules, [active - 1]: { times: nextTimes } });
  }

  function removeStaleSlots() {
    if (!hasLiveSlots) return;
    const next = { ...v.weekly_rules };
    for (const d of days) {
      const existing = next[d - 1]?.times || [];
      next[d - 1] = { times: existing.filter((t) => liveSet.has(t)) };
    }
    set("weekly_rules", next);
  }

  function applyToAllDays() {
    const validTimes = hasLiveSlots ? times.filter((t) => liveSet.has(t)) : [...times];
    const next = { ...v.weekly_rules };
    for (const d of days) next[d - 1] = { times: [...validTimes] };
    set("weekly_rules", next);
  }

  function addException() {
    if (!newExDate) return;
    const filtered = exceptions.filter((e) => e.date !== newExDate);
    filtered.push({ date: newExDate, mode: newExMode });
    set("exceptions", serializeExceptions(filtered));
  }

  function removeException(date) {
    set("exceptions", serializeExceptions(exceptions.filter((e) => e.date !== date)));
  }

  const commit = async (action, { bindCourt = true } = {}) => {
    const { weekly_rules, weekly_priority, ...values } = v;
    if (bindCourt) values.bind_court = true;
    if (values.mode === "weekly") {
      if (issue) return;
      values.weekly_priority = weekly_priority;
      values.weekly_rules = Object.fromEntries(
        days.map((day) => [day - 1, { times: court ? [] : weekly_rules[day - 1]?.times || [] }]),
      );
    }
    if (await run(action, { values })) {
      if (action !== "plan_preview") reset();
    }
  };

  // Live 7-Day visual timeline computed directly from draft
  const advanceNum = Number(v.offset || 0);
  const openTime = padTime(v.open_time, "07:00");
  const nowBJ = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 16);
  const onceStamp = normalizeStamp(v.once);
  const onceExpired = v.mode === "once" && !!onceStamp && onceStamp < nowBJ;
  const onceHint = v.mode === "once" && onceExpired ? `所选一次定时（${onceStamp.replace("T", " ").slice(5)}）已过触发时间，请改为未来时间` : "";
  const savedOnceRule = !dirty && v.mode === "once" && p.once_rule &&
    normalizeStamp(p.once_rule.once) === onceStamp && Number(p.once_rule.offset) === advanceNum
      ? p.once_rule : null;
  const buildRow = (i) => {
    // The backend enumerates operation days, not entry days.
    const operation = bjDateStr(i);
    const ds = bjDateStr(i + advanceNum);
    const wd = ((new Date(ds + "T12:00:00Z").getUTCDay() + 6) % 7) + 1;
    const once = v.mode === "once";
    const stamp = once ? onceStamp : `${operation}T${openTime}`;
    const rule = !once && p.day_rules?.[ds];
    const ex = !once && exceptions.find(e => e.date === ds);
    const scheduled = once ? stamp.slice(0, 10) === operation && !savedOnceRule?.rest
      : rule ? !rule.rest : ex ? ex.mode === "enable" : days.includes(wd);
    const expired = scheduled && stamp < nowBJ;
    return { ds, wd, active: scheduled && !expired, expired, ex,
      opText: stamp.replace("T", " ").slice(5),
      slots: once ? (savedOnceRule?.times ?? ((!s.settings?.shared_times && s.day_times?.[ds]?.times) || s.times || []))
        : rule?.times || v.weekly_rules?.[wd - 1]?.times || [],
    };
  };
  const weeklyTodayPassed = v.mode === "weekly" && `${bjDateStr(0)}T${openTime}` < nowBJ;
  const todayRow = weeklyTodayPassed ? buildRow(0) : null;
  const startOffset = weeklyTodayPassed ? 1 : 0;
  const timeline = Array.from({ length: 7 }, (_, i) => buildRow(i + startOffset));

  return (
    <div className="plan-grid">
      {/* Left: Compact Plan Configuration */}
      <section className="v-glass hud-corners plan-card">
        <span className="c-tl" aria-hidden="true" />
        <span className="c-br" aria-hidden="true" />

        <div className="plan-head">
          <div className="plan-head-left">
            <h2>自动预约计划 · 北京时间</h2>
            <div className="v-recess pill-seg" role="group" aria-label="计划类型">
              <button
                type="button"
                className={v.mode === "once" ? "on" : ""}
                onClick={() => {
                  set("mode", "once");
                  if (!onceStamp || onceStamp < nowBJ) set("once", nextTriggerStamp(openTime));
                }}
              >一次定时</button>
              <button type="button" className={v.mode === "weekly" ? "on" : ""} onClick={() => set("mode", "weekly")}>每周重复</button>
            </div>
          </div>
          <label className="plan-enable-wrap">
            <span className={p.enabled ? "is-live" : ""}>{p.enabled ? "计划已启用" : "计划已关闭"}</span>
            <input
              type="checkbox"
              role="switch"
              className="v-switch"
              checked={!!p.enabled}
              disabled={busy || (!p.enabled && (locked || !!issue || onceExpired))}
              onChange={(e) => (e.target.checked ? commit("plan_enable", { bindCourt: false }) : run("plan_disable"))}
            />
          </label>
        </div>

        <div className="plan-body no-scrollbar">
          {/* Target Venue Bar */}
          <div className="v-recess plan-court-bar">
            <div className="plan-court-info">
              <span className="plan-court-tag">目标场馆</span>
              <span className="plan-court-name">{currentCourtLabel}</span>
              <span className="sub-hint">执行时沿用大厅当前场馆</span>
            </div>
            {typeof go === "function" && (
              <div className="plan-court-actions">
                <button type="button" className="plan-court-btn" onClick={() => go("home")}>切换场馆</button>
                <button type="button" className="inline-link" onClick={() => go("queue")}>多运动分别定计划 →</button>
              </div>
            )}
          </div>
          {courtMismatch && (
            <div className="plan-warn-banner" role="alert">
              <span>
                当前已保存计划针对「{savedCourtLabel}」，与大厅当前场馆「{currentCourtLabel}」不一致；不重新保存前，到点将自动跳过。
              </span>
            </div>
          )}

          {/* Row 1: Timing parameters */}
          <div className="plan-row-3">
            <label className="mini-field">
              <span>{v.mode === "once" ? "开始预约时间" : "每周开始时间"}</span>
              <input
                className="v-recess mono"
                type={v.mode === "once" ? "datetime-local" : "time"}
                value={v.mode === "once" ? v.once : v.open_time}
                onChange={(e) => set(v.mode === "once" ? "once" : "open_time", e.target.value)}
              />
            </label>
            <label className="mini-field">
              <span>操作日与入场日</span>
              <select className="v-recess" value={String(v.offset ?? "0")} onChange={(e) => set("offset", e.target.value)}>
                <option value="1">操作次日入场</option>
                <option value="0">操作当日入场</option>
              </select>
            </label>
            <label className="mini-field">
              <span>提前检查登录 (分)</span>
              <input
                className="v-recess mono"
                type="number"
                min="0"
                max="120"
                value={v.preflight ?? "5"}
                onChange={(e) => set("preflight", e.target.value)}
              />
            </label>
          </div>

          {v.mode === "weekly" && (
            <>
              {/* Weekly 7-day Matrix + Priority */}
              <div className="plan-week-row">
                <div className="mini-field">
                  <span>入场星期（点选启用 / 停用）</span>
                  <div className="wk-grid" role="group" aria-label="入场星期">
                    {weekNames.map((n, idx) => {
                      const d = idx + 1;
                      const on = days.includes(d);
                      return (
                        <button
                          key={d}
                          type="button"
                          className={"wk-btn" + (on ? " on" : " v-recess")}
                          aria-pressed={on}
                          onClick={() => toggleDay(d)}
                        >
                          周{n}
                        </button>
                      );
                    })}
                  </div>
                </div>
                <label className="mini-field">
                  <span>全周抢场优先级</span>
                  <select className="v-recess" value={v.weekly_priority} onChange={(e) => set("weekly_priority", e.target.value)}>
                    <option value="latest">较晚时段优先</option>
                    <option value="earliest">较早时段优先</option>
                  </select>
                </label>
              </div>

              {/* Per-weekday custom slot picker */}
              <div className="v-recess plan-subbox">
                <div className="plan-subhead">
                  <span className="sub-title">单日专属时段规则（点击切换编辑某天）</span>
                  <div className="wk-mini-tabs">
                    {weekNames.map((n, i) => (
                      <button
                        key={n}
                        type="button"
                        className={active === i + 1 ? "on" : ""}
                        onClick={() => choose(i + 1)}
                      >
                        周{n}
                      </button>
                    ))}
                  </div>
                </div>
                {court ? (
                  <p className="sub-hint">当前为羽毛球指定场地模式，自动覆盖全部可约时段。</p>
                ) : allSlots.length ? (
                  <>
                    {!hasLiveSlots && (
                      <p className="sub-hint">
                        尚未加载当前场馆场次，请先
                        <button type="button" className="inline-link" onClick={() => run("refresh")}>刷新场次</button>
                        核对时段是否匹配。
                      </p>
                    )}
                    {staleWeeklySlots.length > 0 && (
                      <div className="plan-warn-banner" role="alert">
                        <span>
                          检测到旧场馆残留时段（不属于「{currentCourtLabel}」）：{staleWeeklySlots.map((t) => t.replace("-", " - ")).join("、")}
                        </span>
                        <button type="button" className="ex-add-btn" onClick={removeStaleSlots}>
                          一键移除失效时段
                        </button>
                      </div>
                    )}
                    <div className="slot-pills">
                      {allSlots.map((t) => {
                        const on = times.includes(t);
                        return (
                          <button
                            key={t}
                            type="button"
                            className={"slot-pill" + (on ? " on" : "")}
                            aria-pressed={on}
                            onClick={() => toggleSlot(t)}
                          >
                            {t.replace("-", " - ")}
                          </button>
                        );
                      })}
                      {activeStaleTimes.map((t) => (
                        <button
                          key={`stale-${t}`}
                          type="button"
                          className="slot-pill stale"
                          title="不属于当前场馆，点击移除"
                          onClick={() => toggleSlot(t)}
                        >
                          {t.replace("-", " - ")} ×（失效）
                        </button>
                      ))}
                      {days.length > 1 && times.some((t) => !hasLiveSlots || liveSet.has(t)) && (
                        <button type="button" className="slot-copy-all" onClick={applyToAllDays}>
                          同步至其余 {days.length - 1} 天
                        </button>
                      )}
                    </div>
                  </>
                ) : (
                  <div className="sub-hint">
                    暂无场次列表，请先
                    <button type="button" className="inline-link" onClick={() => run("refresh")}>刷新场次</button>
                  </div>
                )}
              </div>

              {/* Date Exceptions */}
              <div className="v-recess plan-subbox">
                <div className="plan-subhead">
                  <span className="sub-title">特殊日期例外（休假跳过 / 临时启用）</span>
                  <div className="ex-controls">
                    <input type="date" value={newExDate} onChange={(e) => setNewExDate(e.target.value)} />
                    <select value={newExMode} onChange={(e) => setNewExMode(e.target.value)}>
                      <option value="rest">当天休息</option>
                      <option value="enable">临时启用</option>
                    </select>
                    <button type="button" className="ex-add-btn" disabled={!newExDate || !!p.day_rules?.[newExDate]} onClick={addException}>添加</button>
                  </div>
                </div>
                <div className="ex-chips">
                  {special.map(([day, rule]) => (
                      <span className="ex-chip enable" key={day}>
                        <button type="button" onClick={() => { setNewExDate(day); openRule(day); }}>{day} · {rule.rest ? "休息" : rule.times?.join(" / ") || "全部时段"}</button>
                        <button type="button" disabled={locked} aria-label={`删除独立安排 ${day}`} onClick={async () => {
                          if (await run("day_rule_delete", { values: { rule_day: day } })) editCustom(null);
                        }}>×</button>
                      </span>
                    ))}
                    {exceptions.length ? exceptions.map((e) => (
                    <span key={e.date} className={"ex-chip " + e.mode}>
                      <b>{e.date}</b> · {e.mode === "rest" ? "休息跳过" : "临时启用"}
                      <button type="button" aria-label={`移除 ${e.date}`} onClick={() => removeException(e.date)}>×</button>
                    </span>
                  )) : !special.length && <span className="sub-hint">暂无特殊日期例外</span>}
                  </div>
                  <button type="button" className="inline-link" disabled={!newExDate || conflicts(newExDate)} onClick={() => openRule(newExDate)}>编辑该日独立时段</button>
                  {conflicts(newExDate) && <small>请先移除该日期例外并保存计划。</small>}
                  {custom && custom === newExDate && !conflicts(custom) && (
                    <div className="slot-pills">
                      <span>{custom} · {court ? "全部时段" : "沿用全周优先级"}</span>
                      {!court && (hasLiveSlots ? liveSlots : [...new Set([...allSlots, ...customTimes])].sort()).map(t => (
                        <button type="button" key={t} className={"slot-pill" + (customTimes.includes(t) ? " on" : "")} aria-pressed={customTimes.includes(t)}
                          onClick={() => setCustomTimes(old => old.includes(t) ? old.filter(x => x !== t) : [...old, t].sort())}>{t}</button>
                      ))}
                      {staleCustomTimes.map(t => (
                        <button type="button" key={`stale-custom-${t}`} className="slot-pill stale" title="不属于当前场馆，点击移除"
                          onClick={() => setCustomTimes(old => old.filter(x => x !== t))}>{t} ×（失效）</button>
                      ))}
                      <button type="button" className="inline-link" disabled={locked || staleCustomTimes.length > 0 || (!court && !customTimes.length)} onClick={async () => {
                        if (await run("day_rule", { values: { rule_day: custom, rule_times: court ? "" : customTimes.join(","), rule_priority: v.weekly_priority, rule_rest: false } })) editCustom(null);
                      }}>立即保存该日安排</button>
                      <button type="button" className="inline-link" onClick={() => editCustom(null)}>取消</button>
                    </div>
                  )}
              </div>
            </>
          )}
          {issue && <p className="plan-issue" role="status">{issue}</p>}
          {onceHint && (
            <p className="plan-issue" role="status">
              {onceHint}{" "}
              <button type="button" className="inline-link" onClick={() => set("once", nextTriggerStamp(openTime))}>
                设为下次 {openTime}
              </button>
            </p>
          )}
        </div>

        <div className="plan-foot">
          <span className="plan-venue-note" title={currentCourtLabel}>
            执行时沿用当前场馆：{currentCourtLabel}
            {p.status ? ` · ${p.status}` : ""}
          </span>
          <div className="plan-foot-btns">
            {p.enabled && (
              <button type="button" className="btn-ghost" disabled={busy} onClick={() => run("plan_disable")}>
                关闭计划
              </button>
            )}
            <button type="button" className="btn-ghost" disabled={busy || !!issue} onClick={() => commit("plan_save")}>
              仅保存{dirty ? " *" : ""}
            </button>
            <button type="button" className="v-reactor" disabled={busy || !!issue || onceExpired} onClick={() => commit("plan_enable")}>
              保存并启用
            </button>
          </div>
        </div>
      </section>

      {/* Right: Live 7-Day Execution Timeline */}
      <section className="v-glass plan-timeline-card">
        <div className="timeline-head">
          <div>
            <h3>未来七天执行时间轴</h3>
            <p>实时映射触发时刻 → 实际入场日</p>
          </div>
          <span className="live-tag">LIVE PREVIEW</span>
        </div>
        <div className="timeline-list no-scrollbar">
          {todayRow && (todayRow.expired || todayRow.ex?.mode === "rest") && (
            <p className="sub-hint" style={{ margin: "0 0 6px" }}>
              {todayRow.expired
                ? `今日触发 ${todayRow.opText}（对应 ${todayRow.ds.slice(5)}）已过，当前从下次触发起预览`
                : `今日触发 ${todayRow.opText}（对应 ${todayRow.ds.slice(5)}）例外休息`}
            </p>
          )}
          {timeline.map((row) => {
            const rowStale = row.active && !court && hasLiveSlots && row.slots.some((t) => !liveSet.has(t));
            return (
              <div key={row.ds} className={"v-recess tl-item" + (row.active ? " active" : "")}>
                <div className="tl-top">
                  <span className="tl-date">{row.ds} · 周{weekNames[row.wd - 1]}</span>
                  <span className={"tl-pill" + (rowStale ? " rest" : row.active ? " ok" : row.ex?.mode === "rest" ? " rest" : "")}>
                    {rowStale
                      ? "时段不匹配"
                      : row.active
                        ? (dirty || !p.enabled ? "预览" : "待执行")
                        : row.expired
                          ? "已过触发时间"
                          : row.ex?.mode === "rest"
                            ? "例外休息"
                            : "无安排"}
                  </span>
                </div>
                {(row.active || row.expired) && (
                  <div className="tl-sub">
                    <span className="tl-trigger">触发 {row.opText}{row.expired ? "（已过）" : ""}</span>
                    <span className="tl-slots" title={court ? "全部时段" : row.slots.join("、") || "沿用大厅"}>
                      {formatTimelineSlots(row.slots, court)}
                    </span>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}

/* ---------- PAGE 4: ORDERS (3D Holographic Pass Vault + Slide-Over Receipt) ---------- */
function Orders({ s, run, busy }) {
  const o = s.orders || {};
  const records = o.records || [];
  const [detailOrder, setDetailOrder] = useState(null);
  const [cancelIdx, setCancelIdx] = useState(null);
  const selectedOrder = resolveReceipt(detailOrder, records, o.loading);

  useEffect(() => { setCancelIdx(null); }, [JSON.stringify(records)]);
  useEffect(() => {
    if (!detailOrder) return;
    if (!selectedOrder) setDetailOrder(null);
    else if (receiptKey(selectedOrder) !== receiptKey(detailOrder)) setDetailOrder(selectedOrder);
  }, [JSON.stringify(records), o.loading]);
  useEffect(() => { setDetailOrder(null); }, [o.kind, o.page, s.has_session, o.scope_key]);
  useEffect(() => {
    if (s.has_session && !s.offline && !s.verify && !s.cancelling && !o.loading) run("orders_open");
  }, [s.has_session]);
  useEffect(() => {
    if (detailOrder === null) return;
    const onKey = (e) => { if (e.key === "Escape") setDetailOrder(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [detailOrder]);

  const tilt = (el, e) => {
    if (document.querySelector(".shell")?.dataset.reduce === "true") return;
    const r = el.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width;
    const y = (e.clientY - r.top) / r.height;
    el.style.transform = `perspective(900px) rotateX(${((0.5 - y) * 9).toFixed(1)}deg) rotateY(${((x - 0.5) * 11).toFixed(1)}deg) translateY(-2px)`;
    el.style.setProperty("--px", `${(x * 100).toFixed(0)}%`);
    el.style.setProperty("--py", `${(y * 100).toFixed(0)}%`);
  };
  const untilt = (el) => { el.style.transform = "perspective(900px) rotateX(0deg) rotateY(0deg)"; };

  return (
    <div className="orders-wrap">
      <div className="v-glass orders-topbar">
        <div className="orders-bar-left">
          <div className="v-recess pill-seg" role="group" aria-label="预约记录筛选">
            {["有效预约", "历史预约", "全部记录"].map((kind) => (
              <button
                key={kind}
                disabled={busy}
                className={(o.kind || "有效预约") === kind ? "on" : ""}
                aria-pressed={(o.kind || "有效预约") === kind}
                onClick={() => run("orders_filter", { kind })}
              >
                {kind}
              </button>
            ))}
          </div>
          <span className="orders-meta" role="status">
            {o.cancel_message ? `${o.cancel_message} · ` : ""}
            共 {o.total ?? records.length} 条 · <LiveText text={o.status || (o.loading ? "正在同步官方预约…" : "尚未核对官方记录")} />
          </span>
        </div>
        <button className="btn-ghost" disabled={busy || s.cancelling} onClick={() => run("orders_refresh")}>
          <RefreshCw size={13} className={o.loading ? "spin" : ""} />
          {o.loading ? "同步中" : "刷新官方记录"}
        </button>
      </div>

      <div className="orders-grid no-scrollbar">
        {!records.length ? (
          <div className="v-glass empty-box">
            <Inbox size={28} />
            <h3><LiveText text={o.loading ? "正在同步官方预约…" : "当前没有可显示的预约"} /></h3>
            <p>{o.loading ? "有效预约将优先显示，可返回大厅继续操作。" : "刷新官方记录后，在这里查看训练安排与预约状态。"}</p>
          </div>
        ) : (
          records.map((r, i) => {
            const isActive = /有效|成功/.test(r.status || "");
            const isCancelled = /取消/.test(r.status || "");
            const cancelling = cancelIdx === i;
            const dateStr = String(r.date || "");
            const monStr = dateStr.length >= 7 ? `${Number(dateStr.slice(5, 7))}月` : "";
            const dayNum = dateStr.length >= 10 ? dateStr.slice(8, 10) : "—";

            return (
              <article
                className="holo-pass"
                key={i}
                onMouseMove={(e) => tilt(e.currentTarget, e)}
                onMouseLeave={(e) => untilt(e.currentTarget)}
              >
                <div className="hp-top">
                  <div className="hp-head">
                    <span className={"hp-badge" + (isActive ? " active" : isCancelled ? " cancelled" : "")}>
                      {r.status || "有效预约"}
                    </span>
                    <h3>{r.venue || "健身房"}</h3>
                    <p>{[r.campus, r.area].filter(Boolean).join(" · ") || "厦大体育"}</p>
                  </div>
                  <div className="hp-date">
                    <span>{[monStr, r.week].filter(Boolean).join(" · ") || dateStr}</span>
                    <strong>{dayNum}</strong>
                  </div>
                </div>

                <div className="v-recess hp-window">
                  <span className="hp-time">{r.time}</span>
                  <span className={"hp-cd" + (isActive ? " active" : "")}>
                    {isActive ? "有效入场" : r.status || "已结束"}
                  </span>
                </div>

                <div className="hp-foot">
                  <button type="button" className="hp-detail-btn" onClick={() => setDetailOrder(r)}>
                    预约详情与二维码 →
                  </button>
                  {r.cancel_key ? (
                    cancelling ? (
                      <div className="hp-confirm-row">
                        <button type="button" className="btn-keep" onClick={() => setCancelIdx(null)}>保留</button>
                        <button
                          type="button"
                          className="btn-kill"
                          disabled={busy || s.monitoring || s.busy || s.submitting || s.login_pending}
                          onClick={() => {
                            setCancelIdx(null);
                            run("order_cancel", { key: r.cancel_key });
                          }}
                        >
                          确认取消
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className="btn-cancel-soft"
                        disabled={busy || s.monitoring || s.busy || s.submitting || s.login_pending}
                        onClick={() => setCancelIdx(i)}
                      >
                        取消预约
                      </button>
                    )
                  ) : (
                    <span className="hp-sync">{dateStr}</span>
                  )}
                </div>
              </article>
            );
          })
        )}
      </div>

      {(o.total || 0) > 20 && (
        <div className="orders-pager">
          <button aria-label="上一页" disabled={busy || (o.page || 1) <= 1} onClick={() => run("orders_page", { amount: -1 })}>
            <ChevronLeft size={14} />
          </button>
          <span>第 {o.page || 1} 页 · 共 {o.total} 条</span>
          <button aria-label="下一页" disabled={busy || (o.page || 1) * 20 >= (o.total || 0)} onClick={() => run("orders_page", { amount: 1 })}>
            <ChevronRight size={14} />
          </button>
        </div>
      )}

      {selectedOrder && (
        <div className="drawer-backdrop" onClick={() => setDetailOrder(null)}>
          <div className="slide-drawer" style={{ width: "min(380px, 94vw)" }} role="dialog" aria-label="官方预约回执核对" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-head">
              <div>
                <h3>官方预约回执核对</h3>
                <p>{selectedOrder.venue || "健身房"} · {selectedOrder.status}</p>
              </div>
              <button aria-label="关闭详情" onClick={() => setDetailOrder(null)}><X size={15} /></button>
            </div>
            <div className="drawer-body">
              <div className="v-recess receipt-box">
                <div><span>场馆</span><b>{selectedOrder.venue || "健身房"}</b></div>
                <div><span>日期与时段</span><b className="mono">{selectedOrder.date} {selectedOrder.time}</b></div>
                <div><span>当前状态</span><b className="ok">{selectedOrder.status}</b></div>
                <div><span>校区</span><b>{selectedOrder.campus || "—"}</b></div>
              </div>
              <div className="receipt-qr" aria-label="预约入场二维码">
                <h4>预约二维码</h4>
                {!o.loading && selectedOrder.qr_payload ? (
                  <>
                    <QRCodeSVG value={selectedOrder.qr_payload} size={224} level="M" marginSize={4} title="本场次预约入场二维码" />
                    <p>到场后凭此二维码入场，请勿转发。</p>
                  </>
                ) : (
                  <p>{o.loading ? "正在同步官方记录，请稍候查看二维码。" : /有效|成功/.test(selectedOrder.status || "") ? "官方暂未提供此场次二维码，请刷新官方记录或使用学校官方小程序。" : "此预约当前无可用入场二维码。"}</p>
                )}
              </div>
              {selectedOrder.details && <div className="v-recess receipt-raw">{selectedOrder.details}</div>}
              <p className="receipt-note">
                二维码依据最近同步的官方场次生成。状态变化后请刷新官方记录，改签请使用官方小程序。
              </p>
            </div>
            <div className="drawer-foot">
              <button className="v-reactor" onClick={() => setDetailOrder(null)}>关闭详情</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/* ---------- PAGE 5: STATS (Quantum Crosshair Heatmap + Retention Controls) ---------- */
function Statistics({ s, run, send, busy }) {
  const st = s.stats || {};
  const [days, setDays] = useState(st.days || 7);
  const [retention, setRetention] = useState(String(st.retention || 30));
  const scope = courtScopeKey(s.court);
  useEffect(() => {
    if (s.has_session && !s.verify) send("stats_refresh", { days });
  }, [scope, s.orders?.scope_key, s.has_session]);
  useEffect(() => { if (st.retention) setRetention(String(st.retention)); }, [st.retention]);
  const hasSamples = st.text && st.text !== "无样本";
  const parsed = parseStats(hasSamples ? st.text : "");
  const ringC = 163.3;
  const ringOffset = ringC * (1 - parsed.pct / 100);

  return (
    <div className="stats-grid">
      <div className="stats-left">
        <section className="v-glass hud-corners stats-metric-card" aria-label="统计概览">
          <span className="c-tl" aria-hidden="true" />
          <span className="c-br" aria-hidden="true" />
          <div className="stats-controls">
            <div className="v-recess pill-seg" role="group" aria-label="统计时间范围">
              {[7, 30].map((d) => (
                <button
                  key={d}
                  className={days === d ? "on" : ""}
                  aria-pressed={days === d}
                  disabled={busy}
                  onClick={() => { setDays(d); run("stats_refresh", { days: d }); }}
                >
                  近 {d} 天
                </button>
              ))}
            </div>
            <button className="btn-icon" aria-label="刷新统计" title="刷新统计" disabled={busy} onClick={() => run("stats_refresh", { days })}>
              <RefreshCw size={13} />
            </button>
          </div>
          <div className="stats-ring-row">
            <svg className="stats-ring" viewBox="0 0 64 64" aria-hidden="true">
              <circle cx="32" cy="32" r="26" fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="5" />
              <circle
                cx="32" cy="32" r="26" fill="none" stroke="#5df2b8" strokeWidth="5" strokeLinecap="round"
                strokeDasharray={ringC} strokeDashoffset={ringOffset}
              />
            </svg>
            <div>
              <div className="stats-kicker">任务成功率</div>
              <div className="stats-rate">{parsed.rate}</div>
              <div className="stats-sub">确认 {parsed.confirmed} / {parsed.authorized} · 未知 {parsed.unknown}</div>
            </div>
          </div>
        </section>

        <section className="v-glass stats-retention-card" aria-label="数据保留与隐私">
          <div className="ret-top">
            <h3>数据保留与隐私</h3>
            <p>统计数据独立存储，清空不会解除预约防重保护。</p>
            <div className="ret-input-row">
              <input
                className="v-recess mono"
                aria-label="保留天数"
                type="number"
                min="1"
                max="365"
                value={retention}
                onChange={(e) => setRetention(e.target.value)}
              />
              <span>天自动保留</span>
            </div>
          </div>
          <div className="ret-btns">
            <button className="btn-violet-soft" disabled={busy} onClick={() => run("stats_retention", { days: Number(retention) })}>
              保存天数
            </button>
            <button className="btn-cancel-soft" disabled={busy} onClick={() => run("stats_clear")}>
              清空统计
            </button>
          </div>
        </section>
      </div>

      <div className="stats-right">
        {hasSamples ? (
          <Insights text={st.text} venue={formatCourtLabel(s.court)} />
        ) : (
          <section className="v-glass hud-corners heatmap-card">
            <span className="c-tl" aria-hidden="true" />
            <span className="c-br" aria-hidden="true" />
            <div className="empty-box bare">
              <BarChart3 size={28} />
              <h3>还没有观察样本</h3>
              <p>在系统设置中开启「记录余量统计」后，正常查询的空位分布热力图会实时显示在这里。</p>
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

/* ---------- PAGE 7: SETTINGS (Exact Compact 2-Column Locked-Frame Tabs) ---------- */
function SecretInput({ field, label, configured, value, onChange, run, busy, resetKey, placeholder }) {
  const [shown, setShown] = useState(false);
  const [revealed, setRevealed] = useState(null);
  const [loading, setLoading] = useState(false);
  const sequence = useRef(0), alive = useRef(true), shownRef = useRef(false);
  shownRef.current = shown;

  function conceal() {
    sequence.current++;
    setShown(false);
    setRevealed(null);
    setLoading(false);
  }
  useEffect(() => { alive.current = true; return () => { alive.current = false; sequence.current++; }; }, []);
  useEffect(() => { conceal(); }, [resetKey, configured]);
  useEffect(() => {
    const hide = () => { if (shownRef.current) conceal(); };
    const visibility = () => { if (document.hidden) hide(); };
    window.addEventListener("blur", hide);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      window.removeEventListener("blur", hide);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, []);
  useEffect(() => {
    if (!shown) return;
    const timer = setTimeout(conceal, 30000);
    return () => clearTimeout(timer);
  }, [shown]);

  const stored = configured && !value;
  async function toggle() {
    if (shown) { conceal(); return; }
    if (!stored) { setShown(true); return; }
    const request = ++sequence.current;
    setLoading(true);
    try {
      const result = await run("secret_reveal", { field });
      for (let attempt = 0; attempt < 6 && !document.hasFocus(); attempt++) {
        if (!alive.current || request !== sequence.current || document.hidden) return;
        await new Promise((r) => setTimeout(r, 50));
      }
      if (!alive.current || request !== sequence.current) return;
      if (result && typeof result.value === "string" && result.value && !document.hidden && document.hasFocus()) {
        setRevealed(result.value);
        setShown(true);
      }
    } finally {
      if (alive.current && request === sequence.current) setLoading(false);
    }
  }

  return (
    <div className="secret-field" data-secret-field={field}>
      <span className="sec-label">{label}</span>
      <div className="v-recess p-secret">
        <input
          type={shown ? "text" : "password"}
          aria-label={label}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          readOnly={revealed !== null}
          disabled={busy && !loading}
          value={revealed !== null ? revealed : value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={configured ? "●●●●●●●●●●●●●●●●●●●●" : placeholder}
        />
        <button
          type="button"
          className="p-secret-eye"
          disabled={loading || (busy && !shown)}
          aria-label={loading ? `正在读取${label}` : `${shown ? "隐藏" : "显示"}${label}`}
          aria-pressed={shown}
          title={shown ? "隐藏密钥" : "主动读取单项密钥"}
          onClick={toggle}
        >
          {shown ? <EyeOff size={14} /> : <Eye size={14} />}
        </button>
      </div>
    </div>
  );
}

function PolicySettings({ settings, run, busy, active, slots, times }) {
  const keys = ["prewarm", "stats_enabled", "continuous", "tomorrow_first", "shared_times", "auto_resume", "ordered", "cutoff", "activated"];
  const [v, set, reset, dirty] = useDraft(
    Object.fromEntries(keys.map((k) => [k, settings[k] ?? (["ordered", "activated"].includes(k) ? "" : k === "cutoff" ? "0" : false)])),
  );
  const toggles = [
    ["prewarm", "提前加载验证码模型", "使用本地 ONNX OCR，缩短首次提交准备时间", false],
    ["stats_enabled", "记录余量统计", "复用正常查询，不为统计增加额外请求", false],
    ["continuous", "跨午夜持续监控", "开启后滚动今天与明天，默认固定任务日期", true],
    ["tomorrow_first", "优先预约明日", "双日模式优先尝试明日有余量时段", true],
    ["shared_times", "两日共用时段与排序", "勾选任意一天自动同步到另一天", true],
    ["auto_resume", "重启后复核并恢复任务", "恢复前自动检查账号、期限与手动停止状态", true],
  ];
  return (
    <div className="set-grid-2">
      <section className="v-glass set-card">
        <div className="set-scroll no-scrollbar">
          <div className="set-card-head">
            <h3>核心预约策略开关</h3>
            <button type="button" className="inline-link" disabled={busy || active} onClick={() => run("plan_restore")}>
              核对并恢复中断任务
            </button>
          </div>
          <div className="set-toggles">
            {toggles.map(([k, title, help, lockWhenActive]) => (
              <label key={k} className="set-toggle-row">
                <div>
                  <strong>{title}</strong>
                  <small>{help}</small>
                </div>
                <input
                  type="checkbox"
                  role="switch"
                  className="v-switch"
                  checked={!!v[k]}
                  disabled={lockWhenActive && (busy || active)}
                  onChange={(e) => set(k, e.target.checked)}
                />
              </label>
            ))}
          </div>
          {settings.recovery_status && <p className="set-status">{settings.recovery_status}</p>}
        </div>
        <button
          type="button"
          className="v-reactor set-full-btn"
          disabled={busy || active}
          onClick={async () => { if (await run("settings_save", { values: v })) reset(); }}
        >
          保存策略{dirty ? " · 未保存" : ""}
        </button>
      </section>

      <section className="v-glass set-card">
        <div className="set-scroll no-scrollbar">
          <SlotRules v={v} set={set} disabled={active || busy} slots={slots} times={times} />
        </div>
      </section>
    </div>
  );
}

function Notifications({ settings, run, busy, visible, systemName }) {
  const [v, set, reset] = useDraft(settings.channels || {});
  const { status: reminderStatus, ...config } = settings.reminders || {};
  const [rem, change, resetRem] = useDraft({ minutes: 30, ...config });
  const missingChannel = rem.enabled && ![rem.desktop, rem.feishu, rem.wechat, rem.system, rem.email, rem.serverchan].some(Boolean);
  const [channel, selectChannel] = useState("feishu");
  const [ev, setEv, resetEv] = useDraft(settings.events || {});
  const [fs, setFs, resetFs] = useDraft({ notifications: !!settings.notifications });
  const [token, setToken] = useState("");
  const [smtpPassword, setSmtpPassword] = useState("");
  const [sendkey, setSendkey] = useState("");
  useEffect(() => { if (!visible) { setSmtpPassword(""); setSendkey(""); } }, [visible]);
  const smtpField = (key, value) => {
    const smtp = { ...v.smtp, [key]: value };
    if (key === "security" && [465, 587].includes(Number(v.smtp?.port ?? 465))) smtp.port = value === "starttls" ? 587 : 465;
    set("smtp", smtp);
  };
  const extraNames = {email: "邮件", serverchan: "Server 酱"};
  const providerStatus = c => settings.channels?.[c] ? "已启用" : (c === "email" ? settings.channels?.smtp_password_configured : settings.channels?.sendkey_configured) ? "未启用" : "未配置";
  const saveExtra = async (c) => {
    const values = { [c]: !!v[c], categories: v.categories, events: v.events };
    if (c === "email") values.smtp = { ...v.smtp, password: smtpPassword };
    else values.sendkey = sendkey;
    if (await run("channels_save", { values })) { if (c === "email") setSmtpPassword(""); else setSendkey(""); }
  };
  const [hook, setHook] = useState("");
  const [secret, setSecret] = useState("");
  const [secretReset, setSecretReset] = useState(0);

  const nested = (name, key, channel, value) =>
    set(name, { ...v[name], [key]: { ...v[name]?.[key], [channel]: value } });

  return (
    <div className="set-grid-2">
      {/* Left: Feishu + Masked Secrets + Event Grid */}
      <section className="v-glass set-card">
        <div className="set-scroll no-scrollbar">
          <div className="set-card-head">
            <h3>飞书机器人（本地加密凭据）</h3>
            <input
              type="checkbox"
              role="switch"
              className="v-switch"
              aria-label="启用飞书渠道"
              checked={!!fs.notifications}
              onChange={(e) => setFs("notifications", e.target.checked)}
            />
          </div>
          <SecretInput
            field="hook"
            label="机器人 Webhook"
            configured={settings.hook_configured}
            value={hook}
            onChange={setHook}
            run={run}
            busy={busy}
            resetKey={`${secretReset}:${visible}`}
            placeholder="填写机器人 Webhook 地址"
          />
          <SecretInput
            field="secret"
            label="签名密钥（可选）"
            configured={settings.secret_configured}
            value={secret}
            onChange={setSecret}
            run={run}
            busy={busy}
            resetKey={`${secretReset}:${visible}`}
            placeholder="填写签名密钥（可选）"
          />
          <div className="ev-section">
            <div className="ev-head">
              <span>飞书异常提醒事件</span>
              <button
                type="button"
                className="inline-link"
                disabled={busy}
                onClick={async () => {
                  if (await run("settings_save", { values: { clear_hook: true, clear_secret: true, notifications: false } })) {
                    setHook(""); setSecret(""); setSecretReset((x) => x + 1);
                  }
                }}
              >
                清除凭据
              </button>
            </div>
            <div className="ev-grid">
              {Object.entries(EVENTS).map(([k, lbl]) => (
                <label key={k} className="v-recess ev-item">
                  <span>{lbl}</span>
                  <input type="checkbox" checked={!!ev[k]} onChange={(e) => setEv(k, e.target.checked)} />
                </label>
              ))}
            </div>
          </div>
        </div>
        <div className="set-btn-row">
          <button type="button" className="btn-ghost" disabled={busy} onClick={() => run("notification_test", { channel: "feishu" })}>
            测试飞书
          </button>
          <button
            type="button"
            className="v-reactor"
            disabled={busy}
            onClick={async () => {
              const ok1 = await run("settings_save", { values: { notifications: !!fs.notifications, hook, secret } });
              const ok2 = settings.events ? await run("events_save", { values: ev }) : true;
              if (ok1) { setHook(""); setSecret(""); setSecretReset((x) => x + 1); resetFs(); }
              if (ok2) resetEv();
            }}
          >
            保存飞书
          </button>
        </div>
      </section>

      {/* Channel configuration and delivery controls */}
      <section className="v-glass set-card">
        <div className="set-scroll no-scrollbar">
          <div className="set-card-head">
            <h3>微信、系统、邮件与 Server 酱</h3>
            <button
              type="button"
              className="inline-link"
              disabled={busy}
              onClick={async () => { if (await run("channels_clear_token")) { setToken(""); setSecretReset((x) => x + 1); } }}
            >
              清除 Token
            </button>
          </div>
          <div className="mini-switch-3">
            <label className="v-recess">
              <span>微信通知</span>
              <input type="checkbox" role="switch" className="v-switch" checked={!!v.pushplus} onChange={(e) => set("pushplus", e.target.checked)} />
            </label>
            <label className="v-recess">
              <span>系统通知</span>
              <input type="checkbox" role="switch" className="v-switch" checked={!!v.windows} onChange={(e) => set("windows", e.target.checked)} />
            </label>
            <label className="v-recess">
              <span>提示音</span>
              <input type="checkbox" role="switch" className="v-switch" checked={!!v.sound} onChange={(e) => set("sound", e.target.checked)} />
            </label>
          </div>
          <SecretInput
            field="token"
            label="PushPlus Token"
            configured={settings.channels?.token_configured}
            value={token}
            onChange={setToken}
            run={run}
            busy={busy}
            resetKey={`${secretReset}:${visible}`}
            placeholder="填写 PushPlus Token"
          />
          <details className="v-recess plan-subbox notification-provider" data-provider="email">
            <summary>邮件（SMTP）<span className="notification-provider-status">{providerStatus("email")}</span></summary>
            <label className="set-toggle-row compact">启用邮件通知
              <input className="v-switch" type="checkbox" role="switch" checked={!!v.email} onChange={e => set("email", e.target.checked)} />
            </label>
            <div className="notification-fields">
              <label>SMTP 服务器<input className="v-recess" aria-label="SMTP 服务器" value={v.smtp?.host || ""} autoComplete="off" onChange={e => smtpField("host", e.target.value)} placeholder="smtp.example.com" /></label>
              <label>端口<input className="v-recess" aria-label="SMTP 端口" type="number" min="1" max="65535" value={v.smtp?.port ?? 465} onChange={e => smtpField("port", e.target.value)} /></label>
              <label>加密方式<select className="v-recess" aria-label="SMTP 加密方式" value={v.smtp?.security || "ssl"} onChange={e => smtpField("security", e.target.value)}><option value="ssl">SSL / TLS</option><option value="starttls">STARTTLS</option></select></label>
              <label>登录账号<input className="v-recess" aria-label="SMTP 登录账号" autoComplete="off" value={v.smtp?.username || ""} onChange={e => smtpField("username", e.target.value)} /></label>
              <label>发件地址<input className="v-recess" aria-label="发件地址" type="email" value={v.smtp?.sender || ""} onChange={e => smtpField("sender", e.target.value)} /></label>
              <label>收件地址<input className="v-recess" aria-label="收件地址" type="email" value={v.smtp?.recipient || ""} onChange={e => smtpField("recipient", e.target.value)} /></label>
              <label className="notification-wide">密码或授权码<input className="v-recess" aria-label="SMTP 密码或授权码" disabled={busy} type="password" autoComplete="new-password" value={smtpPassword} onChange={e => setSmtpPassword(e.target.value)} placeholder={settings.channels?.smtp_password_configured ? "已保存，留空保留" : "填写邮箱授权码"} /></label>
            </div>
            <p className="set-status">使用邮箱提供的 SMTP 授权码。修改服务器、端口、账号或发件和收件地址时需重新填写。测试使用已保存配置。</p>
            <div className="notification-actions">
              <button className="inline-link" disabled={busy} onClick={() => saveExtra("email")}>保存邮件</button>
              <button className="inline-link" disabled={busy || !settings.channels?.email} onClick={() => run("notification_test", {channel: "email"})}>测试邮件</button>
              <button className="inline-link" disabled={busy} onClick={async () => { if (await run("notification_clear_credentials", {channel: "email"})) { setSmtpPassword(""); set("email", false); } }}>清除邮件凭据</button>
            </div>
          </details>
          <details className="v-recess plan-subbox notification-provider" data-provider="serverchan">
            <summary>Server 酱<span className="notification-provider-status">{providerStatus("serverchan")}</span></summary>
            <label className="set-toggle-row compact">启用 Server 酱
              <input className="v-switch" type="checkbox" role="switch" checked={!!v.serverchan} onChange={e => set("serverchan", e.target.checked)} />
            </label>
            <label className="notification-secret">SendKey<input className="v-recess" aria-label="Server 酱 SendKey" disabled={busy} type="password" autoComplete="new-password" value={sendkey} onChange={e => setSendkey(e.target.value)} placeholder={settings.channels?.sendkey_configured ? "已保存，留空保留" : "填写 SCT 或 sctp 开头的 SendKey"} /></label>
            <p className="set-status">支持 Turbo 和 Server 酱³，保存后可测试。接口接收情况显示在渠道状态中。</p>
            <div className="notification-actions">
              <button className="inline-link" disabled={busy} onClick={() => saveExtra("serverchan")}>保存 Server 酱</button>
              <button className="inline-link" disabled={busy || !settings.channels?.serverchan} onClick={() => run("notification_test", {channel: "serverchan"})}>测试 Server 酱</button>
              <button className="inline-link" disabled={busy} onClick={async () => { if (await run("notification_clear_credentials", {channel: "serverchan"})) { setSendkey(""); set("serverchan", false); } }}>清除 Server 酱凭据</button>
            </div>
          </details>
          <div className="v-recess matrix-box notification-matrix" role="group" aria-label="通知类型矩阵">
            <div className="mx-row mx-head"><span>通知类型</span><span>微信</span><span>系统</span><span>邮件</span><span>Server 酱</span></div>
            {[["booking_success", "预约成功"], ["events", "异常事件"], ["preflight_failed", "预检失败"], ["fitness_reminder", "入场提醒"]].map(([key, lbl]) => (
              <div key={key} className="mx-row"><span>{lbl}</span>
                {["pushplus", "windows", "email", "serverchan"].map(c => (
                  <div key={c} className="mx-cell"><input type="checkbox" aria-label={`${lbl} ${c === "pushplus" ? "微信" : c === "windows" ? systemName : extraNames[c]}`} checked={!!v.categories?.[key]?.[c]} onChange={e => nested("categories", key, c, e.target.checked)} /></div>
                ))}
              </div>
            ))}
          </div>
          <p className="set-status">预检失败单独控制。异常事件按已有事件选择发送。入场提醒还需开启下方提醒设置。</p>
          <details className="v-recess plan-subbox">
            <summary>入场前提醒与待发通知</summary>
            {Object.entries({ enabled: "开启入场提醒", desktop: "桌面弹窗", feishu: "飞书", wechat: "微信", system: systemName, email: "邮件", serverchan: "Server 酱" }).map(([key, label]) => (
              <label key={key} className="set-toggle-row compact">{label}
                <input className="v-switch" type="checkbox" role="switch" checked={!!rem[key]} onChange={e => change(key, e.target.checked)} />
              </label>
            ))}
            <label>提前分钟 <input className="v-recess" type="number" min="1" max="1440" value={rem.minutes ?? 30} onChange={e => change("minutes", e.target.value)} /></label>
            <button className="inline-link" disabled={busy || missingChannel || !Number.isInteger(+rem.minutes) || +rem.minutes < 1 || +rem.minutes > 1440} onClick={async () => {
              if (await run("reminders_save", { values: { ...rem, minutes: +rem.minutes } })) resetRem();
            }}>保存提醒</button>
            <p className="set-status">{missingChannel ? "请至少开启一种提醒方式" : reminderStatus}</p>
            <div className="ex-controls">
              <select aria-label="待发通知渠道" value={channel} onChange={e => selectChannel(e.target.value)}>
                <option value="feishu">飞书</option><option value="pushplus">微信</option><option value="windows">{systemName}</option><option value="email">邮件</option><option value="serverchan">Server 酱</option>
              </select>
              <button className="inline-link" disabled={busy} onClick={() => run("notification_retry", { channel })}>重试通知</button>
              <button className="inline-link" disabled={busy} onClick={() => run("notification_clear", { channel })}>清除待发</button>
            </div>
          </details>
          {["pushplus", "windows", "email", "serverchan"].map(c => settings.channels?.status?.[c] && <p key={c} className="set-status">{c === "pushplus" ? "微信" : c === "windows" ? systemName : extraNames[c]} · {settings.channels.status[c]}</p>)}
        </div>
        <div className="set-btn-row">
          <button type="button" className="btn-ghost" disabled={busy} onClick={() => run("notification_test", { channel: "windows" })}>
            测试系统通知
          </button>
          <button
            type="button"
            className="v-reactor"
            disabled={busy}
            onClick={async () => {
              if (
                await run("channels_save", {
                  values: {
                    pushplus: !!v.pushplus,
                    windows: !!v.windows,
                    sound: !!v.sound,
                    email: !!v.email,
                    serverchan: !!v.serverchan,
                    smtp: { ...v.smtp, password: smtpPassword },
                    sendkey,
                    token,
                    categories: v.categories,
                    events: v.events,
                  },
                })
              ) {
                setToken("");
                setSmtpPassword("");
                setSendkey("");
                setSecretReset((x) => x + 1);
                reset();
              }
            }}
          >
            保存设置
          </button>
        </div>
      </section>
    </div>
  );
}

function Account({ s, settings, runtime, run, send, busy, browserMode }) {
  const [id, setId, resetId] = useDraft(settings.identity || {});
  const [account, setAccount] = useState("");
  const [diagOpen, setDiagOpen] = useState(false);
  const [diagCopied, setDiagCopied] = useState(false);
  const [rt, setRt, resetRt] = useDraft({
    ...runtime,
    auto_book_on_launch: runtime?.auto_book_on_launch ?? true,
  });
  const sys = runtime?.platform === "darwin" ? "macOS" : "Windows";
  const diag = s.diagnostics || { running: false, records: [] };
  const stateLabel = {
    connected: ["已连通", "ok"],
    timeout: ["连接超时", "warn"],
    dns_error: ["DNS 失败", "err"],
    connection_error: ["连接异常", "err"],
    unknown: ["未知", "warn"],
  };

  useEffect(() => {
    if (!diagOpen) return;
    const onKey = (e) => { if (e.key === "Escape") setDiagOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [diagOpen]);

  return (
    <div className="set-grid-2">
      {/* Left: School CAS Account Session */}
      <section className="v-glass set-card">
        <div className="set-scroll no-scrollbar">
          <div className="set-card-head">
            <h3>学校 CAS 会话认证</h3>
            <span className={"acc-pill" + (s.has_session ? " ok" : "")}>
              {s.has_session ? "会话有效" : "未登录"}
            </span>
          </div>
          <label className="mini-field">
            <span>账号备注（仅保存于本机）</span>
            <input
              className="v-recess"
              autoComplete="off"
              value={account}
              placeholder={s.account || "输入账号备注"}
              onChange={(e) => setAccount(e.target.value)}
            />
          </label>
          <div className="set-toggles">
            <label className="set-toggle-row compact">
              <strong>记住账号</strong>
              <input type="checkbox" role="switch" className="v-switch" checked={!!id.remember_account} onChange={(e) => setId("remember_account", e.target.checked)} />
            </label>
            <label className="set-toggle-row compact">
              <strong>允许已签发会话自动续期</strong>
              <input type="checkbox" role="switch" className="v-switch" checked={!!id.auto_login} onChange={(e) => setId("auto_login", e.target.checked)} />
            </label>
          </div>
          <div className="acc-util-links">
            <button type="button" className="inline-link" disabled={busy} onClick={() => run("validate_login")}>验证登录</button>
            <button type="button" className="inline-link" disabled={busy} onClick={() => run("identity_official")}>官方认证窗口</button>
            <button
              type="button"
              className="inline-link"
              disabled={busy}
              onClick={() => {
                setDiagOpen(true);
                if (!diag.running) run("diagnostics_start");
              }}
            >
              连接诊断
            </button>
            <button
              type="button"
              className="inline-link"
              disabled={busy}
              onClick={async () => {
                if (await run("identity_save", { values: { ...(account ? { account } : {}), remember_account: !!id.remember_account, auto_login: !!id.auto_login } })) {
                  setAccount(""); resetId();
                }
              }}
            >
              保存偏好
            </button>
          </div>
          {settings.identity?.status && <p className="set-status"><LiveText text={settings.identity.status} /></p>}
        </div>
        <div className="set-btn-row">
          <button type="button" className="v-reactor" disabled={busy} onClick={() => run("login")}>
            扫码登录 / 刷新会话
          </button>
          <button type="button" className="btn-cancel-soft" disabled={busy} onClick={() => run("identity_clear")}>
            退出登录
          </button>
        </div>
      </section>

      {/* Right: Windows Background Runtime & Software Update */}
      <section className="v-glass set-card">
        <div className="set-scroll no-scrollbar">
          <div className="set-card-head">
            <h3>{sys} 后台运行与系统更新</h3>
            <button
              type="button"
              className="inline-link"
              disabled={busy}
              onClick={async () => {
                if (
                  await run("runtime_save", {
                    values: Object.fromEntries(
                      ["auto_book_on_launch", "close_to_tray", "startup", "minimized", "prevent_sleep"].map((k) => [k, !!rt[k]]),
                    ),
                  })
                )
                  resetRt();
              }}
            >
              保存后台设置
            </button>
          </div>
          <div className="set-toggles">
            {[
              ["close_to_tray", sys === "macOS" ? "关闭窗口时收至菜单栏" : "关闭窗口时最小化到系统托盘"],
              ["startup", "开机自动启动助手"],
              ["minimized", "启动时最小化到后台"],
              ["auto_book_on_launch", "启动时自动开始预约"],
              ["prevent_sleep", "活动任务期间防止系统休眠"],
            ].map(([k, lbl]) => (
              <label key={k} className="set-toggle-row compact">
                <strong>{lbl}</strong>
                <input type="checkbox" role="switch" className="v-switch" checked={!!rt[k]} onChange={(e) => setRt(k, e.target.checked)} />
              </label>
            ))}
          </div>

          <div className="v-recess update-card">
            <div>
              <strong>软件版本 {settings.version || "v1.1.4"}</strong>
              <small><LiveText text={settings.update?.message || "默认支持 GitHub Release 自动在线更新，也可直接前往发布页手动下载"} /></small>
            </div>
            <div className="update-actions">
              {settings.update?.ready ? (
                <button type="button" className="btn-ghost" disabled={busy} onClick={() => run("update_install")}>
                  立即安装 v{settings.update.ready}
                </button>
              ) : settings.update?.available ? (
                <button type="button" className="btn-ghost" disabled={busy} onClick={() => run("update_online")}>
                  在线更新 v{settings.update.available}
                </button>
              ) : (
                <button type="button" className="btn-ghost" disabled={busy || settings.update?.checking} onClick={() => run("update_check")}>
                  <LiveText text={settings.update?.checking ? "检查中…" : "在线检查更新"} />
                </button>
              )}
              <button type="button" className="btn-ghost" disabled={busy || s.offline} onClick={() => run("update_releases")}>
                GitHub 发布页
              </button>
            </div>
          </div>
        </div>
        {!browserMode && (
          <button type="button" className="btn-ghost set-full-btn" disabled={s.offline} onClick={() => send("web_open")}>
            <Globe size={14} />
            打开共享本地网页版
          </button>
        )}
      </section>

      {diagOpen && (
        <div className="drawer-backdrop" onClick={() => setDiagOpen(false)}>
          <div className="slide-drawer" style={{ width: "min(460px, 94vw)" }} role="dialog" aria-label="学校连接诊断" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-head">
              <div>
                <h3>学校连接诊断 · 主动探测</h3>
                <p>仅探测学校 DNS/TCP（ids / xdty），不读取微信流量或登录态</p>
              </div>
              <button aria-label="关闭诊断抽屉" onClick={() => setDiagOpen(false)}><X size={15} /></button>
            </div>

            <div className="diag-bar">
              <span className={"acc-pill" + (diag.running ? " ok" : "")}>
                {diag.running ? "正在探测（60s 自动停止）" : "已停止 / 待探测"}
              </span>
              <div className="diag-ops">
                {diag.running ? (
                  <button type="button" className="btn-cancel-soft" disabled={busy} onClick={() => run("diagnostics_stop")}>停止</button>
                ) : (
                  <button type="button" className="btn-violet-soft" disabled={busy || s.offline} onClick={() => run("diagnostics_start")}>开始探测</button>
                )}
                <button type="button" className="btn-ghost" disabled={busy || !diag.records.length} onClick={() => run("diagnostics_clear")}>清空</button>
              </div>
            </div>

            <div className="drawer-body no-scrollbar">
              <div className="v-recess diag-table">
                <div className="diag-row diag-head">
                  <span>时间</span><span>学校域名</span><span className="r">耗时</span><span className="r">状态</span>
                </div>
                {diag.records.length ? [...diag.records].reverse().map((r, idx) => {
                  const [lbl, cls] = stateLabel[r.state] || [r.state, "warn"];
                  return (
                    <div key={`${r.time}-${r.host}-${idx}`} className="diag-row">
                      <span className="mono muted">{r.time}</span>
                      <span className="mono">{r.host}</span>
                      <span className="mono r">{r.elapsed_ms}ms</span>
                      <span className={"r diag-st " + cls}>{lbl}</span>
                    </div>
                  );
                }) : (
                  <p className="diag-empty"><LiveText text={diag.running ? "正在探测 ids.xmu.edu.cn 与 xdty.xmu.edu.cn…" : "点击「开始探测」检测学校服务器连通性"} /></p>
                )}
              </div>
            </div>

            <div className="drawer-foot">
              <button
                type="button"
                className="btn-ghost"
                disabled={!diag.records.length}
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(JSON.stringify(diag.records, null, 2));
                    setDiagCopied(true);
                    setTimeout(() => setDiagCopied(false), 1800);
                  } catch {}
                }}
              >
                {diagCopied ? "已复制 JSON" : "复制脱敏结果"}
              </button>
              <button type="button" className="v-reactor" onClick={() => setDiagOpen(false)}>关闭</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function Settings({ s, run, send, busy, browserMode }) {
  const [tab, setTab] = useState(s.initialTab || "policy");
  const settings = s.settings || {};
  const systemName = s.runtime?.platform === "darwin" ? "macOS" : "Windows";
  const currentTab = s.verify && ["policy", "notifications", "account", "agreement"].includes(s.verifyTab) ? s.verifyTab : tab;

  return (
    <div className="settings-wrap">
      <div className="settings-top">
        <div className="v-glass set-tabs" role="tablist" aria-label="设置分类">
          {[
            ["policy", "预约策略"],
            ["notifications", "通知渠道"],
            ["account", "账号与系统"],
            ["agreement", "使用协议"],
          ].map(([k, lbl]) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={currentTab === k}
              className={currentTab === k ? "on" : ""}
              onClick={() => setTab(k)}
            >
              {lbl}
            </button>
          ))}
        </div>
        <TestMode s={s} send={run} busy={busy} />
      </div>

      <div className="settings-body">
        {currentTab === "policy" ? (
          <PolicySettings
            slots={s.slots || []}
            times={s.times || []}
            settings={settings}
            run={run}
            busy={busy || s.busy || s.login_pending}
            active={s.monitoring || s.submitting}
          />
        ) : currentTab === "notifications" ? (
          <Notifications systemName={systemName} settings={settings} run={run} busy={busy} visible={currentTab === "notifications"} />
        ) : currentTab === "agreement" ? (
          <div className="agreement-settings v-glass"><AgreementDocument /></div>
        ) : (
          <Account
            s={s}
            settings={settings}
            runtime={{ ...s.runtime?.settings, status: s.runtime?.status, platform: s.runtime?.platform }}
            run={run}
            send={send}
            busy={busy}
            browserMode={browserMode}
          />
        )}
      </div>
    </div>
  );
}

export default function Pages({ page, s = {}, send, browserMode, go }) {
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const toastTimer = useRef(null);

  async function run(action, extra = {}) {
    if (pending) return false;
    setPending(true);
    setMessage("");
    clearTimeout(toastTimer.current);
    try {
      const result = await send(action, extra);
      if (!result || result.error || result.closed) {
        setMessage(result?.error || "未收到成功回执，请检查本机服务");
        toastTimer.current = setTimeout(() => setMessage(""), 2800);
        return false;
      }
      if (action === "secret_reveal") return result || false;
      if (action !== "orders_open") {
        setMessage(action.endsWith("_save") || action === "day_rule" ? "已同步保存" : "请求已处理，请查看当前状态");
        toastTimer.current = setTimeout(() => setMessage(""), 2000);
      }
      return true;
    } catch {
      setMessage("操作未完成，请检查本机服务状态后重试");
      toastTimer.current = setTimeout(() => setMessage(""), 2800);
      return false;
    } finally {
      setPending(false);
    }
  }

  const props = { s, run, send, busy: pending, browserMode, go };
  return (
    <div className="p-pages">
      {page === "plan" ? (
        <Plan {...props} />
      ) : page === "orders" ? (
        <Orders {...props} />
      ) : page === "stats" ? (
        <Statistics {...props} />
      ) : (
        <Settings {...props} />
      )}
      {(message || pending) && (
        <div className="v-toast" role="status" aria-live="polite">
          <i className="toast-dot" style={{ background: pending ? "#a980ff" : "#5df2b8" }} aria-hidden="true" />
          <span><LiveText text={pending ? "正在同步…" : message} /></span>
        </div>
      )}
    </div>
  );
}
