import React from "react";
import {ArrowUp, ArrowDown, X, Clock3} from "lucide-react";
import {pad, beijingMinute, rowsOf, shifted, toggleTime, rulesOf, updateRule} from "./policy";

const range = n => Array.from({length:n},(_,i)=>i);
function TimePart({label, length, value, onChange, disabled}) {
  return <select aria-label={label} value={value} disabled={disabled}
    onChange={e=>onChange(e.target.value)}>
    {range(length).map(pad).map(n=><option key={n}>{n}</option>)}
  </select>;
}

export default function SlotRules({v, set, disabled, slots, times}) {
  const rows = rowsOf(v.ordered), rules = rulesOf(v.activated);
  const options = [...new Set([...slots.map(s=>s.time), ...times,
    ...rows, ...Object.keys(rules)])].sort();
  const available = options.filter(t=>!rules[t]);
  const cutoffs = [...new Set([...range(61),90,120,180,240,360,720,1440,Number(v.cutoff)])].sort((a,b)=>a-b);
  const write = list => set("ordered",list.join(","));
  const edit = (time,stamp) => set("activated",updateRule(rules,time,stamp));
  function move(i,step) {
    write(shifted(rows,i,step));
  }
  return <div className="slot-rules">
    <section aria-label="时段顺序">
      <div className="rule-heading">
        <strong>时段顺序</strong>
        {rows.length>0 && <button className="clear-order" disabled={disabled}
          onClick={()=>write([])}>清空顺序</button>}
      </div>
      <p>依次点选，先选的优先。再次点选可移除，留空沿用早晚优先。</p>
      <div className="time-choices">
        {options.map(t=>{
          const rank = rows.indexOf(t);
          return <button key={t} disabled={disabled} aria-pressed={rank>=0}
            onClick={()=>write(toggleTime(rows,t))}>
            <span>{rank<0 ? "+" : rank+1}</span>{t}
          </button>;
        })}
      </div>
      {!options.length && <p>请先在预约大厅刷新场次。</p>}
      {rows.length>0 && <ol className="order-list" aria-label="优先顺序">
        {rows.map((t,i)=><li key={t} onKeyDown={e=>{
          if (!disabled && e.altKey && ["ArrowUp","ArrowDown"].includes(e.key)) {
            e.preventDefault();
            move(i,e.key==="ArrowUp"?-1:1);
          }
        }}>
          <b>{i+1}</b><span>{t}</span>
          <button aria-label={t+" 上移"} title="上移 · Alt + ↑" disabled={disabled||!i}
            onClick={()=>move(i,-1)}><ArrowUp size={15}/></button>
          <button aria-label={t+" 下移"} title="下移 · Alt + ↓" disabled={disabled||i===rows.length-1}
            onClick={()=>move(i,1)}><ArrowDown size={15}/></button>
          <button aria-label={"移除优先时段 "+t} disabled={disabled}
            onClick={()=>write(toggleTime(rows,t))}><X size={15}/></button>
        </li>)}
      </ol>}
    </section>
    <label className="p-field">
      <span>开场前停止尝试</span>
      <select aria-label="开场前停止尝试" value={String(v.cutoff)} disabled={disabled}
        onChange={e=>set("cutoff",e.target.value)}>
        {cutoffs.map(n=><option key={n} value={n}>{n ? "提前 "+n+" 分钟" : "开场时停止（0 分钟）"}</option>)}
      </select>
      <small>已开场的时段不再尝试。</small>
    </label>
    <section aria-label="备选时段启用时间">
      <strong>备选时段启用时间</strong>
      <p>选择时段，再选开始尝试的日期和时间（北京时间）。未设置的时段立即参与。</p>
      {Object.entries(rules).map(([t,raw])=>{
        const stamp=beijingMinute(raw), date=stamp.slice(0,10), h=stamp.slice(11,13), m=stamp.slice(14,16);
        return <div className="activation" key={t}>
          <div className="activation-title"><Clock3 size={15}/>{t}</div>
          <input type="date" aria-label={t+" 启用日期"} value={date} disabled={disabled}
            onClick={e=>e.currentTarget.showPicker?.()}
            onChange={e=>{if(e.target.value) edit(t,e.target.value+"T"+h+":"+m)}}/>
          <div className="rule-clock">
            <TimePart label={t+" 启用小时"} length={24} value={h} disabled={disabled}
              onChange={x=>edit(t,date+"T"+x+":"+m)}/><span>:</span>
            <TimePart label={t+" 启用分钟"} length={60} value={m} disabled={disabled}
              onChange={x=>edit(t,date+"T"+h+":"+x)}/>
          </div>
          <button disabled={disabled} aria-label={"移除启用时间 "+t} onClick={()=>edit(t,null)}><X size={16}/></button>
        </div>;
      })}
      <select aria-label="添加备选时段" value="" disabled={disabled||!available.length}
        onChange={e=>edit(e.target.value,beijingMinute())}>
        <option value="" disabled>{available.length ? "＋ 选择备选时段" : options.length ? "所有时段均已设置" : "请先刷新场次"}</option>
        {available.map(t=><option key={t}>{t}</option>)}
      </select>
    </section>
  </div>;
}
