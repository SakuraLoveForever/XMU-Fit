import React, {useState} from "react";


const validDate = value => /^\d{4}-\d{2}-\d{2}$/.test(value);
const validTime = value => /^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$/.test(value);
const serialize = rows => rows.map(([day, enabled])=>day+"="+enabled).join(",");
const datesOf = value => String(value || "").split(",").filter(Boolean).map(row=>row.split("="))
  .filter(([day, enabled])=>validDate(day) && ["0","1"].includes(enabled));

export function DateCalendar({label, selected, marker, blocked, onPick, focusDate}) {
  const today = new Date(Date.now() + 8 * 3600000).toISOString().slice(0,10);
  const [month, setMonth] = useState(today.slice(0,7));
  const [year, m] = month.split("-").map(Number);
  const first = new Date(Date.UTC(year, m-1, 1));
  const count = new Date(Date.UTC(year, m, 0)).getUTCDate();
  function move(delta) {
    setMonth(new Date(Date.UTC(year, m-1+delta, 1)).toISOString().slice(0,7));
  }
  const grid = React.useRef(null);
  React.useEffect(()=>{
    if (focusDate) setMonth(focusDate.slice(0,7));
  },[focusDate]);
  React.useEffect(()=>{
    if (focusDate?.startsWith(month)) grid.current?.querySelector(`[aria-label="${focusDate}"]`)?.focus();
  },[focusDate,month]);
  return (
      <div className="rest-calendar">
        <div className="rest-head">
          <button type="button" aria-label="上个月" disabled={month <= today.slice(0,7)} onClick={()=>move(-1)}>‹</button>
          <strong aria-live="polite">{year} 年 {m} 月</strong>
          <button type="button" aria-label="下个月" onClick={()=>move(1)}>›</button>
        </div>
        <div ref={grid} className={focusDate===undefined ? "rest-grid" : "special-grid"} role="group" aria-label={label}>
          {[..."一二三四五六日"].map(d=><span key={d}>{d}</span>)}
          {Array.from({length:count}, (_,i)=>{
            const date = `${month}-${String(i+1).padStart(2,"0")}`;
            const tag = marker(date);
            return <button type="button" key={date} aria-pressed={selected(date)} aria-label={date}
              aria-current={date===today ? "date" : undefined} disabled={date<today || blocked?.(date)}
              style={i===0 ? {gridColumnStart: (first.getUTCDay()+6)%7+1} : undefined}
              onClick={()=>onPick(date)}>{i+1}{tag && <small>{tag}</small>}</button>;
          })}
        </div>
      </div>
  );
}

export function ExceptionPicker({value, onChange, disabled, dayRules={}}) {
  const today = new Date(Date.now() + 8 * 3600000).toISOString().slice(0,10);
  const rows = new Map(datesOf(value));
  const upcoming = [...rows].filter(([date]) => date >= today).sort();
  function toggle(date, remove=false) {
    if (remove || rows.get(date) === "0") rows.delete(date);
    else rows.set(date, "0");
    onChange(serialize([...rows].sort()));
  }
  return <fieldset className="plan-picker plan-exceptions" disabled={disabled}>
    <legend>不预约日期（可多选）</legend>
    <p className="p-note">点选或取消，保存周计划后生效。</p>
    <div className="rest-layout">
      <DateCalendar label="跳过入场日" onPick={toggle} blocked={date=>!!dayRules[date]}
        selected={date=>rows.get(date)==="0" || !!dayRules[date]?.rest}
        marker={date=>rows.get(date)==="0" || dayRules[date]?.rest ? "休" : ""}/>
      <div className="rest-summary">
        <strong aria-live="polite">已选 {upcoming.filter(([,flag])=>flag==="0").length} 天不预约</strong>
        {upcoming.map(([date, flag])=><button type="button" key={date} aria-label={"移除日期例外 "+date}
          onClick={()=>toggle(date,true)}>{flag==="1" ? "原计划启用 " : ""}{date} ×</button>)}
        {Object.keys(dayRules).some(d=>d.includes("-")) && <p className="p-note">如需跳过已有特殊安排的日期，请先在「特殊日期安排」删除该日安排，再回到日历选择。</p>}
      </div>
    </div>
  </fieldset>;
}

export function RuleTimePicker({value, onChange, slots=[], disabled, rest}) {
  const selected=String(value || "").split(",").filter(validTime);
  const available=[...new Set(slots.filter(row=>row.paid!==true && validTime(row.time)).map(row=>row.time))].sort();
  const options=[...new Set([...available,...selected])].sort();
  return <fieldset className="plan-picker rule-time-picker" disabled={disabled || rest}>
    <legend>明确允许的时段</legend>
    <p className="p-note">{rest ? "已选择休息，该日不执行预约。" : "点选可接受的时段，可多选。未选时段时无法保存执行规则。"}</p>
    <div className="plan-time-options" role="group" aria-label="规则允许时段">
      {options.map(time=><button key={time} type="button" aria-pressed={selected.includes(time)}
        disabled={!available.includes(time) && !selected.includes(time)}
        className={selected.includes(time) ? "selected" : ""}
        onClick={()=>onChange((selected.includes(time) ? selected.filter(t=>t!==time) : [...selected,time]).sort().join(","))}>
        {time}{!available.includes(time) ? " · 已选" : ""}
      </button>)}
    </div>
    {!options.length && <p className="p-note" role="status">请先选择场馆并刷新场次。</p>}
  </fieldset>;
}
