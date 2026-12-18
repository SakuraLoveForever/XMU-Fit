import React, { useEffect, useState } from "react";
import { FlaskConical } from "lucide-react";

export default function TestMode({ s, send, busy }) {
  const minutes = s.test_minutes || 1;
  const [value, setValue] = useState(String(minutes));
  useEffect(() => setValue(String(minutes)), [minutes]);
  const disabled = busy || s.monitoring || s.submitting || s.busy || s.draining || s.login_pending;
  const valid = /^\d+$/.test(value) && Number(value) >= 1 && Number(value) <= 1440;
  const save = (enabled) => send("test_mode_set", { enabled, minutes: Number(value) });
  return (
    <section
      id="booking-test-mode"
      className={`v-glass booking-test-mode${s.test_mode ? " active" : ""}`}
      aria-label="预约测试模式"
      title="开启后所有新增成功预约都会登记为测试订单，到时尝试取消。重启默认关闭。"
      tabIndex={-1}
    >
      <span className="test-mode-title">
        <FlaskConical size={13} aria-hidden="true" />
        预约测试模式
      </span>
      <span className="test-mode-muted">成功后</span>
      <input
        id="test-mode-minutes"
        className="v-recess test-min-input"
        type="number"
        min="1"
        max="1440"
        step="1"
        inputMode="numeric"
        aria-label="自动取消分钟数"
        value={value}
        disabled={disabled}
        onChange={(e) => setValue(e.target.value)}
        onBlur={(e) => { if (e.relatedTarget?.id !== "test-mode-toggle" && valid && !disabled && Number(value) !== minutes) save(!!s.test_mode); }}
        onKeyDown={(e) => { if (e.key === "Enter" && valid && !disabled) save(!!s.test_mode); }}
      />
      <span className="test-mode-muted">分钟自动取消</span>
      <input
        id="test-mode-toggle"
        className="v-switch"
        type="checkbox"
        role="switch"
        aria-label="开启测试模式"
        checked={!!s.test_mode}
        disabled={disabled || !valid}
        onChange={(e) => save(e.target.checked)}
      />
      {s.test_status && <span className="test-mode-muted" role="status">{s.test_status}</span>}
    </section>
  );
}
