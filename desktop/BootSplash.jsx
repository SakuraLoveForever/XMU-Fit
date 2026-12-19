import React, { useEffect, useState } from "react";
import { LiveDots } from "./LiveText";
import "./boot.css";

export default function BootSplash({
  ready,
  version,
  fatal,
  browserMode,
  reduce,
  onDone,
  onDrag,
}) {
  const [stage, setStage] = useState(0);
  const [exiting, setExiting] = useState(false);

  useEffect(() => {
    if (fatal || !ready) return;
    if (reduce) {
      setStage(3);
      const t1 = setTimeout(() => setExiting(true), 220);
      const t2 = setTimeout(() => onDone?.(), 440);
      return () => {
        clearTimeout(t1);
        clearTimeout(t2);
      };
    }
    setStage(1);
    const t1 = setTimeout(() => setStage(2), 520);
    const t2 = setTimeout(() => setStage(3), 1020);
    const t3 = setTimeout(() => setExiting(true), 1380);
    const t4 = setTimeout(() => onDone?.(), 1760);
    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
      clearTimeout(t3);
      clearTimeout(t4);
    };
  }, [ready, fatal, reduce]);

  useEffect(() => {
    if (!ready || fatal) return;
    const onKey = (e) => {
      if (e.key === "Escape" || e.key === " " || e.key === "Enter") {
        setExiting(true);
        setTimeout(() => onDone?.(), reduce ? 80 : 280);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [ready, fatal, reduce]);

  const skip = () => {
    if (!ready || fatal || exiting) return;
    setExiting(true);
    setTimeout(() => onDone?.(), reduce ? 80 : 280);
  };

  const progress = fatal ? 0 : stage === 0 ? 26 : stage === 1 ? 62 : stage === 2 ? 91 : 100;
  const stageLabel = fatal
    ? browserMode
      ? fatal
      : "本机服务连接中断，请关闭窗口并重新启动。"
    : stage === 0
      ? "正在连接本机预约服务"
      : stage === 1
        ? "正在初始化场馆引擎与本地防重"
        : stage === 2
          ? "正在同步会话凭证与场次余量"
          : "预约驾驶舱已就绪";
  const inProgress = !fatal && stage < 3;

  return (
    <div
      className={"boot-splash" + (exiting ? " is-exit" : "") + (reduce ? " is-reduce" : "") + (fatal ? " is-fatal" : "")}
      role="status"
      aria-live="polite"
      onMouseDown={onDrag}
      onClick={skip}
    >
      <div className="boot-aurora" aria-hidden="true" />
      <div className="boot-grid" aria-hidden="true" />
      <div className="boot-scanline" aria-hidden="true" />

      <div className="boot-stage">
        <div className="boot-emblem-wrap" aria-hidden="true">
          <div className="boot-halo" />
          <svg className="boot-orbit-svg" viewBox="0 0 164 164">
            <defs>
              <linearGradient id="boot-ring-a" x1="0%" y1="0%" x2="100%" y2="100%">
                <stop offset="0%" stopColor="#a980ff" stopOpacity="0.95" />
                <stop offset="55%" stopColor="#6c4ef2" stopOpacity="0.2" />
                <stop offset="100%" stopColor="#5df2b8" stopOpacity="0.9" />
              </linearGradient>
              <linearGradient id="boot-ring-b" x1="100%" y1="0%" x2="0%" y2="100%">
                <stop offset="0%" stopColor="#5df2b8" stopOpacity="0.85" />
                <stop offset="60%" stopColor="#a980ff" stopOpacity="0.12" />
                <stop offset="100%" stopColor="#d6c8ff" stopOpacity="0.7" />
              </linearGradient>
            </defs>
            <circle cx="82" cy="82" r="74" fill="none" stroke="rgba(176,152,255,0.12)" strokeWidth="1" strokeDasharray="2 7" />
            <g className="boot-ring-cw">
              <circle
                cx="82"
                cy="82"
                r="67"
                fill="none"
                stroke="url(#boot-ring-a)"
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeDasharray="116 305"
              />
              <circle cx="149" cy="82" r="2.6" fill="#5df2b8" />
            </g>
            <g className="boot-ring-ccw">
              <circle
                cx="82"
                cy="82"
                r="55"
                fill="none"
                stroke="url(#boot-ring-b)"
                strokeWidth="1.2"
                strokeLinecap="round"
                strokeDasharray="78 268"
              />
              <circle cx="27" cy="82" r="2.1" fill="#c3adff" />
            </g>
          </svg>

          <div className={"boot-core" + (stage === 3 ? " is-ready" : "")}>
            <i className="boot-sheen" />
            <svg className="boot-x-mark" viewBox="0 0 40 40">
              <defs>
                <linearGradient id="boot-x-g1" x1="0%" y1="0%" x2="100%" y2="100%">
                  <stop offset="0%" stopColor="#ffffff" />
                  <stop offset="100%" stopColor="#c4b5fd" />
                </linearGradient>
                <linearGradient id="boot-x-g2" x1="100%" y1="0%" x2="0%" y2="100%">
                  <stop offset="0%" stopColor="#5df2b8" />
                  <stop offset="55%" stopColor="#ffffff" />
                  <stop offset="100%" stopColor="#a980ff" />
                </linearGradient>
              </defs>
              <path className="boot-x-s1" d="M11 10.5 L29 29.5" stroke="url(#boot-x-g1)" strokeWidth="3.6" strokeLinecap="round" fill="none" />
              <path className="boot-x-s2" d="M29 10.5 L11 29.5" stroke="url(#boot-x-g2)" strokeWidth="3.6" strokeLinecap="round" fill="none" />
            </svg>
          </div>
        </div>

        <div className="boot-brand">
          <div className="boot-title">XMU FIT</div>
          <div className="boot-sub">XIAMEN UNIVERSITY · SPORTS BOOKING COCKPIT</div>
          <div className="boot-chip">
            <i className={"boot-led" + (stage === 3 ? " is-ready" : fatal ? " is-err" : "")} />
            <span>{version ? `${version}` : "v1.1.4"}</span>
            <span className="boot-sep">·</span>
            <span>ATOMIC ENGINE</span>
          </div>
        </div>

        <div className="boot-telemetry">
          {!fatal && (
            <div className="boot-track" aria-hidden="true">
              <div
                className={"boot-beam" + (stage === 3 ? " is-ready" : "")}
                style={{ width: `${progress}%` }}
              />
            </div>
          )}
          <div className={"boot-status" + (stage === 3 ? " is-ready" : fatal ? " is-err" : "")}>
            <span>
              {stageLabel}
              {inProgress && <LiveDots />}
            </span>
          </div>
        </div>
      </div>

      {ready && !fatal && <div className="boot-hint">点击任意处或按 Esc 快速进入</div>}
    </div>
  );
}
