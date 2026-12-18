import React, { useEffect, useState } from "react";
import { FlaskConical, ArrowUpRight, Timer, TriangleAlert } from "lucide-react";

export function TestModeNotice({ s, onLocate }) {
  const pending = Number(s.test_pending) || 0;
  if (!s.test_mode && !pending && !s.test_status) return null;
  return (
    <button className="test-mode-notice" onClick={onLocate} aria-label="查看预约测试模式设置">
      <TriangleAlert size={20} aria-hidden="true" />
      <span>
        <strong>{s.test_mode ? "测试模式已开启" : pending ? "测试订单等待自动取消" : "测试订单状态"}</strong>
        <span>{pending ? `${pending} 笔待处理 · ` : ""}
          {s.test_status || `真实预约成功后 ${s.test_minutes || 3} 分钟自动取消`}</span>
      </span>
      <span className="test-mode-locate">查看设置 <ArrowUpRight size={16} aria-hidden="true" /></span>
    </button>
  );
}

export default function TestMode({ s, send }) {
  const minutes = s.test_minutes || 3;
  const [value, setValue] = useState(String(minutes));
  useEffect(() => setValue(String(minutes)), [minutes]);
  const disabled = s.monitoring || s.submitting || s.busy || s.draining || s.login_pending;
  const valid = /^\d+$/.test(value) && Number(value) >= 1 && Number(value) <= 1440;
  const save = enabled => send("test_mode_set", { enabled, minutes: Number(value) });
  return (
    <section id="booking-test-mode" className={`booking-test-mode${s.test_mode ? " enabled" : ""}`}
      aria-labelledby="test-mode-heading" tabIndex={-1}>
      <div className="test-mode-heading">
        <FlaskConical size={20} aria-hidden="true" />
        <div><h3 id="test-mode-heading">预约测试模式</h3><p>仅对接下来手动启动的新预约生效</p></div>
        <label className="test-mode-toggle">
          <input id="test-mode-toggle" type="checkbox" checked={!!s.test_mode} disabled={disabled || !valid}
            onChange={event => save(event.target.checked)} aria-describedby="test-mode-help" />
          <span>开启测试模式</span>
        </label>
      </div>
      <form onSubmit={event => { event.preventDefault(); if (valid && !disabled) save(!!s.test_mode); }}>
        <label htmlFor="test-mode-minutes"><Timer size={16} aria-hidden="true" />成功后等待</label>
        <input id="test-mode-minutes" type="number" min="1" max="1440" step="1" inputMode="numeric"
          value={value} disabled={disabled} required onChange={event => setValue(event.target.value)}
          aria-describedby="test-mode-help" />
        <span>分钟再自动取消</span>
        <button type="submit" disabled={disabled || !valid || Number(value) === minutes}>保存时间</button>
      </form>
      <p id="test-mode-help">会产生真实预约。默认关闭，每次启动软件需重新开启。关闭模式或停止预约后，已登记的测试订单仍会按时取消。取消结果以学校确认为准。</p>
      {disabled && <p>任务执行期间无法修改，停止后可调整。</p>}
      {(s.test_pending > 0 || s.test_status) && <p className="test-mode-status" role="status">
        {s.test_pending > 0 ? `${s.test_pending} 笔待处理 · ` : ""}{s.test_status || "等待自动取消"}
      </p>}
    </section>
  );
}
