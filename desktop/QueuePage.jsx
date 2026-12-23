import React, { useEffect, useState } from "react";
import { ArrowDown, ArrowUp, Check, Pause, Play, Plus, Save, Square, Trash2, X } from "lucide-react";
import { ExceptionPicker } from "./PlanPickers";
import { beijingMinute, shifted, toggleTime } from "./policy";
import { queueSlotState, taskScope } from "./queueSlots";
import "./queue.css";

const days = [..."一二三四五六日"];
const states = {
  waiting: "等待中",
  running: "执行中",
  retry: "等待执行",
  failed: "失败",
  success: "成功",
  unknown: "待核对",
  skipped: "已跳过",
  cancelled: "已取消",
  recorded: "执行记录",
};

function allowsAdjacent(t) {
  return typeof t.supports_adjacent_times === "boolean" ? t.supports_adjacent_times :
    String(t.court?.category_id) === "3" &&
    t.court?.badminton_mode !== "court" && !t.any_time;
}

function newTask(preset, defaultTime = "07:00", defaultAdvance = 1) {
  return {
    id: "",
    preset: preset.id,
    title: preset.title,
    detail: preset.detail,
    court: preset.court,
    enabled: true,
    mode: "weekly",
    date: "",
    weekdays: [0, 1, 2, 3, 4, 5, 6],
    skip: [],
    time: defaultTime || "07:00",
    advance: defaultAdvance,
    times: preset.times || [],
    priority: preset.priority || "latest",
    any_time: !!preset.any_time,
    daily_limit: preset.daily_limit,
    fallback: false,
    adjacent_times: false,
  };
}

function nextRollingOccurrence(t, nowMs) {
  if (t.display_date && t.display_start) {
    return {startDate: t.display_start.slice(0, 10), entryDate: t.display_date};
  }
  if (t.mode !== "weekly" || !(t.weekdays || []).length || !t.time) return null;
  const nowBj = beijingMinute(new Date(nowMs).toISOString()); // YYYY-MM-DDTHH:MM
  const [todayStr, nowClock] = nowBj.split("T");
  const baseMs = Date.parse(todayStr + "T00:00:00Z");
  const skipSet = new Set(t.skip || []);
  for (let offset = 0; offset <= 14; offset++) {
    const entryMs = baseMs + offset * 86400000;
    const entryDate = new Date(entryMs).toISOString().slice(0, 10);
    const wd = (new Date(entryMs).getUTCDay() + 6) % 7;
    if (!t.weekdays.includes(wd) || skipSet.has(entryDate)) continue;
    const startMs = entryMs - (t.advance ? 86400000 : 0);
    const startDate = new Date(startMs).toISOString().slice(0, 10);
    const startStamp = startDate + "T" + t.time;
    // Allow 5-minute active execution window before rolling to next day.
    const [hh, mm] = t.time.split(":").map(Number);
    const endMin = hh * 60 + mm + 5;
    const endDate = new Date(startMs + (endMin >= 1440 ? 86400000 : 0)).toISOString().slice(0, 10);
    const endClock = `${String(Math.floor((endMin % 1440) / 60)).padStart(2, "0")}:${String(endMin % 60).padStart(2, "0")}`;
    const endStamp = endDate + "T" + endClock;
    if (nowBj < endStamp) {
      return { startDate, entryDate, active: nowBj >= startStamp && nowClock >= t.time };
    }
  }
  return null;
}

function issue(t) {
  if (t.mode === "once" && !t.date) return "请选择入场日期";
  if (t.mode === "weekly" && !(t.weekdays || []).length) return "请选择入场星期";
  if (!t.time) return "请设置启动时间";
  if (!t.any_time && !(t.times || []).length) return "请至少指定一个入场时段";
  return "";
}

function summary(t, nowMs) {
  const allDays = t.mode === "weekly" && (t.weekdays || []).length === 7;
  const skipNote = (t.skip || []).length ? `（跳过 ${t.skip.length} 天）` : "";
  const next = nextRollingOccurrence(t, nowMs);
  const schedule = t.mode === "once"
    ? `${t.date} 入场 · ${t.advance ? "前一天 " : "当天 "}${t.time} 启动`
    : [
        (allDays ? `每天自动预约${t.advance ? "后一天" : "当天"}` : "每周" + (t.weekdays || []).map((i) => days[i]).join("、")) + skipNote,
        next
          ? `下次 ${next.startDate.slice(5)} ${t.time} 预约 ${next.entryDate.slice(5)} 入场`
          : `${t.advance ? "前一天 " : "当天 "}${t.time} 启动`,
      ].join(" · ");
  return [
    schedule,
    t.priority === "earliest" ? "早场优先" : "晚场优先",
    t.daily_limit === false ? "允许多场" : t.daily_limit ? "每日一场" : "",
    allowsAdjacent(t) && t.adjacent_times ? "可选前后各 1 个时段 · 任意场地" : "",
  ].filter(Boolean).join(" · ");
}

function Editor({ task: t, change, slotState, refreshTimes, canRefresh }) {
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const { options } = slotState;
  const range = start + "-" + end;
  return (
    <div className="q-editor">
      <div className="q-fields">
        <label>
          <span>入场安排</span>
          <select value={t.mode} onChange={(e) => {
            if (e.target.value === "once") {
              const tomorrow = beijingMinute(new Date(Date.now() + 86400000).toISOString()).slice(0, 10);
              change({ mode: "once", date: t.date || tomorrow, skip: [] });
            } else {
              change({ mode: "weekly", date: "", weekdays: (t.weekdays || []).length ? t.weekdays : [0, 1, 2, 3, 4, 5, 6] });
            }
          }}>
            <option value="weekly">每天 / 按周自动顺延</option>
            <option value="once">仅单次指定日期</option>
          </select>
        </label>
        {t.mode === "once" && (
          <label>
            <span>入场日期</span>
            <input type="date" value={t.date} onChange={(e) => change({ date: e.target.value })} />
          </label>
        )}
        <label>
          <span>启动日期</span>
          <select value={t.advance} onChange={(e) => change({ advance: Number(e.target.value) })}>
            <option value={1}>入场前一天</option>
            <option value={0}>入场当天</option>
          </select>
        </label>
        <label>
          <span>启动时间</span>
          <input type="time" value={t.time} onChange={(e) => change({ time: e.target.value })} />
        </label>
        <label>
          <span>时段优先级</span>
          <select value={t.priority} onChange={(e) => change({ priority: e.target.value })}>
            <option value="latest">晚场优先</option>
            <option value="earliest">早场优先</option>
          </select>
        </label>
      </div>

      {t.mode === "weekly" && (
        <>
          <div className="q-weekdays" role="group" aria-label="入场星期">
            <span>入场星期</span>
            <div className="q-day-pills">
              <button type="button" aria-pressed={(t.weekdays || []).length === 7}
                onClick={() => change({ weekdays: [0, 1, 2, 3, 4, 5, 6] })}>
                每天
              </button>
              {days.map((day, i) => (
                <button key={day} type="button" aria-pressed={t.weekdays.includes(i)}
                  onClick={() => change({ weekdays: toggleTime(t.weekdays, i).sort() })}>
                  周{day}
                </button>
              ))}
            </div>
          </div>
          <ExceptionPicker
            value={t.skip.map((d) => d + "=0").join(",")}
            onChange={(v) => change({ skip: v.split(",").filter(Boolean).map((x) => x.slice(0, 10)) })}
          />
        </>
      )}

      <div className="q-fallback-row">
        <label>
          <span>设为备用兜底任务</span>
          <input className="q-switch" type="checkbox" checked={t.fallback} onChange={(e) => change({ fallback: e.target.checked })} />
        </label>
        {t.any_time && <small>该模板不限时段</small>}
      </div>

      {!t.any_time && (
        <>
          {allowsAdjacent(t) && (
            <div className="q-adjacent">
              <label>
                <input className="q-switch" type="checkbox" checked={!!t.adjacent_times}
                  onChange={(e) => change({ adjacent_times: e.target.checked })} />
                <span>自动选取附近时段（任意场地）</span>
              </label>
              <p className="q-sub">优先所选时段，无匹配时尝试同馆前后各 1 个时段的任意场地，仍按早场或晚场优先。默认关闭。</p>
            </div>
          )}
          <p className="q-sub">允许的入场时段 · 已选 {t.times.length} 个</p>
          <div className="q-slot-validation" role="status">
            <p className={slotState.missing.length ? "q-slot-warning" : "q-sub"}>{slotState.note}</p>
            <button type="button" disabled={!canRefresh || slotState.loading} onClick={refreshTimes}>核对场馆时段</button>
          </div>
          <div className="q-slot-chips ux u019" role="group" aria-label="允许的时段">
            {options.map((x) => (
              <button key={x} type="button" className={"u019-chip" + (slotState.missing.includes(x) ? " q-slot-unverified" : "")} aria-pressed={t.times.includes(x)}
                title={slotState.missing.includes(x) ? "该日官方免费时段表未包含此时段，请核对" : undefined}
                onClick={() => change({ times: toggleTime(t.times, x).sort() })}>
                <i><Check size={14} /></i>{x}
              </button>
            ))}
          </div>
          <div className="q-row q-add-time">
            <input type="time" aria-label="时段开始" value={start} onChange={(e) => setStart(e.target.value)} />
            <span>至</span>
            <input type="time" aria-label="时段结束" value={end} onChange={(e) => setEnd(e.target.value)} />
            <button type="button" disabled={!start || start >= end || t.times.includes(range)} onClick={() => {
              change({ times: [...t.times, range].sort() }); setStart(""); setEnd("");
            }}>
              <Plus size={14} />添加
            </button>
          </div>
        </>
      )}
    </div>
  );
}

export default function QueuePage(props) {
  // Saving changes the version and resets the editor. Keep controls locked through start.
  const [pending, setPending] = useState(false);
  return <QueueEditor key={props.s.queue?.version} {...props} pending={pending} setPending={setPending} />;
}

function QueueEditor({ s, send, go, pending, setPending }) {
  const queue = s.queue || {};
  const [draft, setDraft] = useState(null);
  const [selected, setSelected] = useState([]);
  const [editingIdx, setEditingIdx] = useState(-1);
  const [defaultTime, setDefaultTime] = useState(
    () => localStorage.getItem("queue_default_time") || s.monitor_start || "07:00",
  );
  const [defaultAdvance, setDefaultAdvance] = useState(
    () => (localStorage.getItem("queue_default_advance") === "0" ? 0 : 1),
  );
  const [clockMs, setClockMs] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setClockMs(Date.now()), 15000);
    return () => clearInterval(id);
  }, []);

  function saveDefaultTime(val) {
    if (!val) return;
    setDefaultTime(val);
    try { localStorage.setItem("queue_default_time", val); } catch {}
  }

  function saveDefaultAdvance(val) {
    const n = Number(val) ? 1 : 0;
    setDefaultAdvance(n);
    try { localStorage.setItem("queue_default_advance", String(n)); } catch {}
  }

  function applyDefaultToAll() {
    if (locked || !tasks.length) return;
    setDraft(tasks.map((row) => ({ ...row, time: defaultTime, advance: defaultAdvance })));
  }

  const presets = s.presets || [];
  const picked = presets.filter((p) => selected.includes(p.id));
  const active = queue.running || queue.paused;
  const locked = active || queue.busy || pending || s.offline || !s.has_session;
  const tasks = (draft ? draft.map(({display_date, display_start, ...task}) => task) : queue.tasks ?? []).map((task) => ({
    ...task, adjacent_times: allowsAdjacent(task) && !!task.adjacent_times,
  }));
  const enabled = tasks.filter((t) => t.enabled).length;
  const invalidDraft = !!draft && tasks.some(issue);
  const conflict = s.plan?.enabled ? "预约计划已启用（与队列互斥）" : s.monitoring ? "大厅自动监控正在运行" : "";
  const editingTask = editingIdx >= 0 ? tasks[editingIdx] : null;
  const editingScopeKey = editingTask ? JSON.stringify([editingTask.id, editingTask.preset, taskScope(editingTask)]) : "";
  function slotStateFor(task) {
    return queueSlotState({ ...task, display_date: task.display_date || nextRollingOccurrence(task, clockMs)?.entryDate }, s);
  }

  function refreshTimes(task) {
    return send("queue_slot_times", { id: task.id, preset: task.preset, version: queue.version });
  }

  useEffect(() => {
    if (editingTask && !editingTask.any_time && !locked && !s.busy && !s.plan?.enabled) refreshTimes(editingTask);
  }, [editingScopeKey]);

  useEffect(() => {
    if (editingIdx < 0) return;
    const onKey = (e) => { if (e.key === "Escape") setEditingIdx(-1); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [editingIdx]);

  async function run(action) {
    setPending(true);
    try {
      let version = queue.version;
      if (action === "queue_save" || (action === "queue_start" && draft)) {
        const result = await send("queue_save", { tasks: tasks.map(({supports_adjacent_times, ...task}) => task), version });
        if (!result || result.error || result.queue?.version !== version + 1) return;
        setDraft(null);
        if (action === "queue_save") return;
        version = result.queue.version;
      }
      await send(action, { version });
    } finally {
      setPending(false);
    }
  }

  function move(i, delta) {
    setDraft(shifted(tasks, i, delta));
    if (editingIdx === i) setEditingIdx(i + delta);
    else if (editingIdx === i + delta) setEditingIdx(i);
  }

  function add() {
    setDraft([...tasks, ...picked.map((p) => newTask(p, defaultTime, defaultAdvance))]);
    setEditingIdx(-1);
    setSelected([]);
  }

  function updateTask(i, patch) {
    setDraft(tasks.map((row, j) => (i === j ? { ...row, ...patch } : row)));
  }

  return (
    <div className="queue-page">
      <section className="v-glass q-topbar" aria-label="队列控制">
        <div className="q-row">
          <h2>光纤多任务预约队列</h2>
          <strong className="q-status" data-live={queue.running || undefined} role="status">
            {queue.paused ? "已暂停" : queue.running ? "队列运行中" : queue.busy ? "收尾中" : draft ? "有未保存修改" : "已停止"}
          </strong>
          {!active && conflict && (
            <div className="q-conflict">
              <span>{conflict}</span>
              {go && <button onClick={() => go(s.plan?.enabled ? "plan" : "home")}>前往解除</button>}
            </div>
          )}
        </div>
        <div className="q-row">
          {active ? (
            <>
              {queue.paused
                ? <button disabled={pending || queue.busy} onClick={() => run("queue_resume")}><Play size={14} />继续</button>
                : <button disabled={pending} onClick={() => run("queue_pause")}><Pause size={14} />暂停</button>}
              <button disabled={pending} className="halt" onClick={() => run("queue_stop")}><Square size={13} />停止队列</button>
            </>
          ) : (
            <>
              {draft && <button disabled={locked} onClick={() => { setDraft(null); setEditingIdx(-1); }}>撤销修改</button>}
              <button disabled={locked || !draft || invalidDraft} onClick={() => run("queue_save")}><Save size={14} />保存队列</button>
              <button
                className="primary q-primary"
                title={draft ? "先保存当前修改，再开始队列" : undefined}
                disabled={locked || invalidDraft || !tasks.some((t) => t.enabled && !t.fallback) || !!conflict || s.busy || s.submitting || s.draining || s.login_pending}
                onClick={() => run("queue_start")}
              >
                <Play size={14} fill="currentColor" />开始队列
              </button>
            </>
          )}
        </div>
        {!s.has_session && <p className="q-banner-msg">请先登录学校账号，再添加或启动任务。</p>}
        {queue.message && <p className="q-banner-msg" role="status">{queue.message}</p>}
        {tasks.some((t) => slotStateFor(t).missing.length) && (
          <p className="q-slot-warning q-banner-msg" role="status">部分已选时段未出现在对应入场日的场馆时段表中，请打开任务核对。原选择保留，保存不会自动替换时段。</p>
        )}
        {tasks.some((t) => t.status === "unknown") && (
          <p className="q-danger q-banner-msg">存在结果待核对的任务，请先核对官方订单，避免重复预约。</p>
        )}
      </section>

      <div className={"q-split" + (active ? " q-split-single" : "")}>
        {!active && (
          <section className="v-glass q-panel q-dock" aria-label="从模板添加">
            <div className="q-between">
              <h3>从模板添加</h3>
              {presets.length > 0 && (
                <button className="q-link-btn" disabled={locked} onClick={() => setSelected(picked.length === presets.length ? [] : presets.map((p) => p.id))}>
                  {picked.length === presets.length ? "取消全选" : "全选"}
                </button>
              )}
            </div>
            {presets.length ? (
              <>
                <div className="q-presets">
                  {presets.map((p) => (
                    <label key={p.id}>
                      <input type="checkbox" disabled={locked} checked={selected.includes(p.id)} onChange={() => setSelected(toggleTime(selected, p.id))} />
                      <span><b>{p.title}</b><small>{p.detail || p.summary}</small></span>
                    </label>
                  ))}
                </div>
                <div className="v-recess q-default-time">
                  <div className="q-between">
                    <span>默认启动</span>
                    {tasks.length > 0 && (
                      <button type="button" className="q-link-btn" disabled={locked} onClick={applyDefaultToAll}>
                        应用到全部
                      </button>
                    )}
                  </div>
                  <div className="q-default-inputs">
                    <select aria-label="默认启动日期" disabled={locked} value={defaultAdvance} onChange={(e) => saveDefaultAdvance(e.target.value)}>
                      <option value={1}>前一天</option>
                      <option value={0}>当天</option>
                    </select>
                    <input aria-label="默认启动时间" type="time" disabled={locked} value={defaultTime} onChange={(e) => saveDefaultTime(e.target.value)} />
                  </div>
                </div>
                <button className="q-add-btn" disabled={locked || !picked.length} onClick={add}>
                  <Plus size={15} />添加到队列（{picked.length}）
                </button>
              </>
            ) : (
              <div className="q-empty">
                <p>暂无模板，请先在预约大厅保存场馆模板。</p>
                {go && <button onClick={() => go("home")}>前往预约大厅</button>}
              </div>
            )}
          </section>
        )}

        <section className="v-glass hud-corners q-panel q-pipeline" aria-label="任务执行顺序">
          <span className="c-tl" aria-hidden="true" />
          <span className="c-br" aria-hidden="true" />
          <div className="q-between">
            <h3>任务执行顺序 · 已启用 {enabled} / {tasks.length}</h3>
            <span className="q-hint">主任务依次尝试，全部失败时触发虚线兜底节点</span>
          </div>
          {!tasks.length && <p className="q-empty">队列为空，请在左侧勾选模板并添加到队列。</p>}
          <div className="q-task-list">
            {tasks.map((t, i) => (
              <article key={t.id || "new" + i} className={"q-task" + (t.fallback ? " is-fallback" : "")}>
                <div className="q-between">
                  <div className="q-row">
                    <span className={"q-rank" + (t.fallback ? " fallback" : "")}>
                      {t.fallback ? "备用" : String(i + 1).padStart(2, "0")}
                    </span>
                    <b>{t.title}</b>
                    <strong className="q-state-pill" data-state={t.status}>
                      {!t.enabled ? "未启用" : states[t.status] || t.status || "待启动"}
                    </strong>
                  </div>
                  <div className="q-row">
                    <label className="q-enable-toggle">
                      <input className="q-switch" type="checkbox" aria-label={`启用任务 ${i + 1}`} checked={t.enabled} disabled={locked} onChange={(e) => updateTask(i, { enabled: e.target.checked })} />
                    </label>
                    <button aria-label={"上移任务 " + (i + 1)} disabled={locked || !i} onClick={() => move(i, -1)}><ArrowUp size={14} /></button>
                    <button aria-label={"下移任务 " + (i + 1)} disabled={locked || i === tasks.length - 1} onClick={() => move(i, 1)}><ArrowDown size={14} /></button>
                    <button onClick={() => setEditingIdx(i)}>{active ? "查看" : "编辑"}</button>
                    <button className="q-danger" aria-label={"删除任务 " + (i + 1)} disabled={locked} onClick={() => {
                      setDraft(tasks.filter((_, j) => i !== j));
                      if (editingIdx === i) setEditingIdx(-1);
                    }}><Trash2 size={14} /></button>
                  </div>
                </div>
                <div className="q-task-meta">
                  <span>{t.detail} · {summary(t, clockMs)}</span>
                  <div className="q-task-slots">
                    {t.any_time
                      ? <span className="q-slot-tag">全部可约时段</span>
                      : (t.times || []).map((slot) => <span key={slot} className="q-slot-tag">{slot}</span>)}
                  </div>
                </div>
                {t.message && <p data-state={t.status}>{t.message}</p>}
                {issue(t) && <p className="q-danger">{issue(t)}</p>}
                {!t.any_time && <p className={slotStateFor(t).missing.length ? "q-slot-warning" : "q-sub"}>{slotStateFor(t).note}</p>}
              </article>
            ))}
          </div>
        </section>
      </div>

      {editingTask && (
        <div className="drawer-backdrop" onClick={() => setEditingIdx(-1)}>
          <div className="slide-drawer" role="dialog" aria-label={`编辑队列任务 ${editingTask.title}`} onClick={(e) => e.stopPropagation()}>
            <div className="drawer-head">
              <div>
                <h3>编辑队列任务 · {editingTask.title}</h3>
                <p>修改后关闭抽屉，点击顶部「保存队列」生效</p>
              </div>
              <button aria-label="关闭编辑抽屉" onClick={() => setEditingIdx(-1)}><X size={16} /></button>
            </div>
            <div className="drawer-body">
              <fieldset className="q-drawer-fieldset" disabled={locked}>
                <Editor task={editingTask} change={(patch) => updateTask(editingIdx, patch)}
                  slotState={slotStateFor(editingTask)} refreshTimes={() => refreshTimes(editingTask)}
                  canRefresh={!locked && !s.busy} />
              </fieldset>
            </div>
            <div className="drawer-foot">
              <button className="primary" onClick={() => setEditingIdx(-1)}>完成编辑</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
