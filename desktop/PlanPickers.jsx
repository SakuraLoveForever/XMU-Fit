import React, {useState} from "react";

const weekdays = ["一", "二", "三", "四", "五", "六", "日"];
const validDate = value => /^\d{4}-\d{2}-\d{2}$/.test(value);
const validTime = value => /^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$/.test(value);
const serialize = rows => rows.map(([day, enabled])=>day+"="+enabled).join(",");
const datesOf = value => String(value || "").split(",").filter(Boolean).map(row=>row.split("="))
  .filter(([day, enabled])=>validDate(day) && ["0","1"].includes(enabled));

export function RuleDayPicker({value, onChange, disabled}) {
  const [mode, setMode] = useState(/^[1-7]$/.test(value) ? "weekday" : "date");
  const [weekday, setWeekday] = useState(/^[1-7]$/.test(value) ? value : "1");
  const [date, setDate] = useState(validDate(value) ? value : "");
  function changeMode(next) {
    setMode(next);
    const chosen = next === "weekday" ? weekday : date;
    onChange(chosen);
  }
  return <fieldset className="plan-picker rule-day-picker" disabled={disabled}>
    <legend>星期或日期</legend>
    <div className="plan-picker-tabs" role="group" aria-label="规则日期类型">
      <button type="button" aria-pressed={mode==="weekday"} onClick={()=>changeMode("weekday")}>按星期</button>
      <button type="button" aria-pressed={mode==="date"} onClick={()=>changeMode("date")}>指定日期</button>
    </div>
    {mode==="weekday" ? <div className="p-weekdays" role="group" aria-label="规则星期">
      {weekdays.map((day,i)=><button key={day} type="button" aria-label={"规则星期"+day}
        aria-pressed={value===String(i+1)} className={value===String(i+1) ? "selected" : ""}
        onClick={()=>{const next=String(i+1);setWeekday(next);onChange(next);}}>{day}</button>)}
    </div> : <label className="plan-picker-date"><span>规则日期</span>
      <input type="date" aria-label="规则日期" value={date}
        onChange={e=>{setDate(e.target.value);onChange(e.target.value);}}/>
    </label>}
  </fieldset>;
}

export function ExceptionPicker({value, onChange, disabled, blockedDates=[]}) {
  const rows=datesOf(value);
  const [day,setDay]=useState(""), [enabled,setEnabled]=useState("0");
  const duplicate=rows.some(row=>row[0]===day);
  const blocked=blockedDates.includes(day);
  function add() {
    if (!validDate(day) || duplicate || blocked) return;
    onChange(serialize([...rows,[day,enabled]].sort(([a],[b])=>a.localeCompare(b))));
    setDay("");
  }
  return <fieldset className="plan-picker plan-exceptions" disabled={disabled}>
    <legend>日期例外</legend>
    <p className="p-note">选择日期，并指定当天休息或启用。已有日期可直接修改状态。</p>
    <div className="plan-exception-add">
      <label><span>例外日期</span><input type="date" aria-label="例外日期" value={day}
        onChange={e=>setDay(e.target.value)}/></label>
      <label><span>执行安排</span><select aria-label="新例外安排" value={enabled} onChange={e=>setEnabled(e.target.value)}>
        <option value="0">休息</option><option value="1">启用</option>
      </select></label>
      <button type="button" disabled={!validDate(day) || duplicate || blocked} onClick={add}>添加日期</button>
    </div>
    {blocked && <p className="p-note" role="status">该日期已有具体时段规则，请在下方修改该日规则。</p>}
    {duplicate && <p className="p-note" role="status">该日期已添加，请在下方修改安排。</p>}
    {rows.length>0 ? <ul className="plan-exception-list" aria-label="已保存的日期例外">
      {rows.map(([date, flag],i)=><li key={date}>
        <time dateTime={date}>{date}</time>
        <select aria-label={date+" 例外安排"} value={flag} onChange={e=>
          onChange(serialize(rows.map((row,j)=>j===i ? [date,e.target.value] : row)))}>
          <option value="0">休息</option><option value="1">启用</option>
        </select>
        <button type="button" aria-label={"移除日期例外 "+date}
          onClick={()=>onChange(serialize(rows.filter((_,j)=>j!==i)))}>移除</button>
      </li>)}
    </ul> : <p className="p-note">尚未设置日期例外。</p>}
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
    {!options.length && <p className="p-note" role="status">请先在预约大厅选择场馆并刷新场次。</p>}
  </fieldset>;
}
