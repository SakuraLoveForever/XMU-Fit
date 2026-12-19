import React, { useEffect, useState } from "react";
import "./tray-wake.css";

export default function TrayWake({
  pageName,
  liveLabel,
  isLive,
  reduce,
  onDone,
}) {
  const [exiting, setExiting] = useState(false);

  useEffect(() => {
    const exitAt = reduce ? 140 : 660;
    const doneAt = reduce ? 300 : 980;
    const t1 = setTimeout(() => setExiting(true), exitAt);
    const t2 = setTimeout(() => onDone?.(), doneAt);
    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
    };
  }, [reduce]);

  useEffect(() => {
    const onKey = () => {
      setExiting(true);
      setTimeout(() => onDone?.(), 180);
    };
    window.addEventListener("keydown", onKey, { once: true });
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const dismiss = () => {
    if (exiting) return;
    setExiting(true);
    setTimeout(() => onDone?.(), 180);
  };

  return (
    <div
      className={
        "tray-wake" +
        (exiting ? " is-exit" : "") +
        (isLive ? " is-live" : "") +
        (reduce ? " is-reduce" : "")
      }
      aria-hidden="true"
      onClick={dismiss}
    >
      {/* Translucent frosted optical shutter halves */}
      <div className="tw-curtain tw-curtain-top" />
      <div className="tw-curtain tw-curtain-bottom" />

      {/* Center prism horizon light blade + expanding iris rings */}
      <div className="tw-horizon" />
      <div className="tw-iris tw-iris-a" />
      <div className="tw-iris tw-iris-b" />

      {/* Floating holographic wake HUD pill */}
      <div className="tw-hud">
        <div className="tw-prism">
          <svg viewBox="0 0 28 28" className="tw-prism-svg">
            <polygon
              points="14,2 25,14 14,26 3,14"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
              opacity="0.65"
            />
            <path
              d="M10 10 L18 18 M18 10 L10 18"
              stroke="#ffffff"
              strokeWidth="2.1"
              strokeLinecap="round"
            />
          </svg>
        </div>
        <div className="tw-copy">
          <div className="tw-kicker">
            <i className="tw-dot" />
            <span>TRAY WAKE · {liveLabel}</span>
          </div>
          <div className="tw-target">
            <strong>XMU FIT</strong>
            <span className="tw-arrow">/</span>
            <span>{pageName || "预约大厅"}</span>
          </div>
        </div>
      </div>
    </div>
  );
}
