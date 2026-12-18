import React from "react";
import { X } from "lucide-react";
import { pad, beijingMinute, rowsOf, toggleTime, rulesOf, updateRule } from "./policy";

const range = (n) => Array.from({ length: n }, (_, i) => i);

function TimePart({ label, length, value, onChange, disabled }) {
  return (
    <select aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      {range(length).map(pad).map((n) => <option key={n}>{n}</option>)}
    </select>
  );
}

export default function SlotRules({ v, set, disabled, slots, times }) {
  const rows = rowsOf(v.ordered);
  const rules = rulesOf(v.activated);
  const options = [...new Set([...slots.map((s) => s.time), ...times, ...rows, ...Object.keys(rules)])].sort();
  const available = options.filter((t) => !rules[t]);
  const cutoffs = [...new Set([0, 5, 10, 15, 30, 60, 90, 120, Number(v.cutoff) || 0])].sort((a, b) => a - b);
  const write = (list) => set("ordered", list.join(","));
  const edit = (time, stamp) => set("activated", updateRule(rules, time, stamp));

  return (
    <div className="slot-rules">
      <div className="sr-block">
        <div className="sr-head">
          <span className="sr-title">时段顺序与截单规则</span>
          {rows.length > 0 && (
            <button type="button" className="sr-clear" disabled={disabled} onClick={() => write([])}>
              清空顺序
            </button>
          )}
        </div>
        <div className="sr-chips">
          {options.length ? options.map((t) => {
            const idx = rows.indexOf(t);
            return (
              <button
                key={t}
                type="button"
                disabled={disabled}
                className={"sr-chip" + (idx >= 0 ? " on" : " v-recess")}
                aria-pressed={idx >= 0}
                onClick={() => write(toggleTime(rows, t))}
              >
                {idx >= 0 ? `#${idx + 1} ` : "+ "}
                {t.replace("-", " - ")}
              </button>
            );
          }) : <span className="sr-empty">请先在预约大厅刷新场次</span>}
        </div>
      </div>

      <label className="sr-field">
        <span>开场前停止尝试</span>
        <select
          className="v-recess"
          aria-label="开场前停止尝试"
          value={String(v.cutoff)}
          disabled={disabled}
          onChange={(e) => set("cutoff", e.target.value)}
        >
          {cutoffs.map((n) => (
            <option key={n} value={n}>
              {n ? `提前 ${n} 分钟停止尝试` : "开场时停止（0 分钟）"}
            </option>
          ))}
        </select>
      </label>

      <div className="v-recess sr-fallback">
        <div className="sr-fallback-title">备选时段启用时间（北京时间）</div>
        <div className="sr-fallback-list">
          {Object.entries(rules).map(([t, raw]) => {
            const stamp = beijingMinute(raw);
            const date = stamp.slice(0, 10);
            const h = stamp.slice(11, 13);
            const m = stamp.slice(14, 16);
            return (
              <div className="sr-rule-row" key={t}>
                <span className="sr-rule-slot">{t.replace("-", " - ")}</span>
                <input
                  type="date"
                  aria-label={t + " 启用日期"}
                  value={date}
                  disabled={disabled}
                  onChange={(e) => { if (e.target.value) edit(t, `${e.target.value}T${h}:${m}`); }}
                />
                <div className="sr-clock">
                  <TimePart label={t + " 启用小时"} length={24} value={h} disabled={disabled} onChange={(x) => edit(t, `${date}T${x}:${m}`)} />
                  <span>:</span>
                  <TimePart label={t + " 启用分钟"} length={60} value={m} disabled={disabled} onChange={(x) => edit(t, `${date}T${h}:${x}`)} />
                </div>
                <button type="button" className="sr-del" disabled={disabled} aria-label={"移除 " + t} onClick={() => edit(t, null)}>
                  <X size={13} />
                </button>
              </div>
            );
          })}
        </div>
        <select
          className="sr-add-select"
          aria-label="添加备选时段"
          value=""
          disabled={disabled || !available.length}
          onChange={(e) => edit(e.target.value, beijingMinute())}
        >
          <option value="" disabled>
            {available.length ? "+ 添加备选时段规则" : options.length ? "所有时段均已设置" : "请先刷新场次"}
          </option>
          {available.map((t) => <option key={t}>{t}</option>)}
        </select>
      </div>
    </div>
  );
}
