import React, { useEffect, useState } from "react";
import "./wake-preview.css";

const GLYPHS = "0123456789ABCDEF/+:#";

function useDecodeText(target, runKey, active) {
  const [text, setText] = useState(target);
  useEffect(() => {
    if (!active) {
      setText(target);
      return;
    }
    let raf = 0;
    const start = performance.now();
    const duration = 220;
    const step = (now) => {
      const p = Math.min(1, (now - start) / duration);
      if (p >= 1) {
        setText(target);
        return;
      }
      const locked = Math.floor(p * target.length);
      let out = "";
      for (let i = 0; i < target.length; i++) {
        const ch = target[i];
        if (i < locked || ch === " " || ch === "·" || ch === "×") {
          out += ch;
        } else {
          out += GLYPHS[(i * 7 + Math.floor(now / 26)) % GLYPHS.length];
        }
      }
      setText(out);
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [target, runKey, active]);
  return text;
}

export const WAKE_MODES = [
  ["ac", "A+C 光学快门"],
  ["b", "B 线框扫描"],
  ["c", "C 黑耀石"],
];

export function WakeOverlay({ mode, runKey, live, page }) {
  const statusWord = live ? "SCANNING" : "STANDBY";
  const label = mode === "b" ? `BLUEPRINT · ${statusWord} · ${page}` : `LOCK · 1180×680 · ${statusWord}`;
  const decoded = useDecodeText(label, runKey, mode === "ac" || mode === "b");

  if (!runKey) return null;

  if (mode === "c") {
    return (
      <div key={runKey} className={"wake-ov wake-ov-c" + (live ? " is-live" : "")} aria-hidden="true">
        <div className="wake-c-glint" />
      </div>
    );
  }

  if (mode === "b") {
    return (
      <div key={runKey} className={"wake-ov wake-ov-b" + (live ? " is-live" : "")} aria-hidden="true">
        <svg className="wake-bp" viewBox="0 0 1180 680" preserveAspectRatio="none">
          <rect className="bp-line" pathLength="1" x="1" y="1" width="1178" height="678" rx="14" />
          <line className="bp-line bp-d1" pathLength="1" x1="0" y1="42" x2="1180" y2="42" />
          <rect className="bp-line bp-d1" pathLength="1" x="430" y="9" width="320" height="24" rx="12" />
          <line className="bp-line bp-d1" pathLength="1" x1="58" y1="42" x2="58" y2="680" />
          <rect className="bp-line bp-d2" pathLength="1" x="72" y="56" width="1094" height="72" rx="12" />
          <rect className="bp-line bp-d2" pathLength="1" x="72" y="142" width="386" height="524" rx="14" />
          <rect className="bp-line bp-d2" pathLength="1" x="472" y="142" width="386" height="524" rx="14" />
          <rect className="bp-line bp-d2" pathLength="1" x="872" y="142" width="294" height="524" rx="14" />
          <line className="bp-sub" pathLength="1" x1="88" y1="210" x2="442" y2="210" />
          <line className="bp-sub" pathLength="1" x1="88" y1="278" x2="442" y2="278" />
          <line className="bp-sub" pathLength="1" x1="88" y1="346" x2="442" y2="346" />
          <line className="bp-sub" pathLength="1" x1="488" y1="210" x2="842" y2="210" />
          <line className="bp-sub" pathLength="1" x1="488" y1="278" x2="842" y2="278" />
          <line className="bp-sub" pathLength="1" x1="488" y1="346" x2="842" y2="346" />
          <circle className="bp-line bp-d2" pathLength="1" cx="1019" cy="276" r="64" />
          <circle className="bp-sub" pathLength="1" cx="1019" cy="276" r="46" />
          <line className="bp-sub" pathLength="1" x1="590" y1="0" x2="590" y2="680" />
        </svg>
        <div className="wake-laser" />
        <div className="wake-bp-tag">{decoded}</div>
      </div>
    );
  }

  return (
    <div key={runKey} className={"wake-ov wake-ov-ac" + (live ? " is-live" : "")} aria-hidden="true">
      <div className="wake-ac-edge" />
      <div className="wake-ac-slit wake-ac-slit-t" />
      <div className="wake-ac-slit wake-ac-slit-b" />
      <div className="wake-brackets">
        <i className="wb-tl" />
        <i className="wb-tr" />
        <i className="wb-bl" />
        <i className="wb-br" />
      </div>
      <div className="wake-reticle">
        <svg viewBox="0 0 120 120">
          <circle cx="60" cy="60" r="46" fill="none" stroke="currentColor" strokeOpacity="0.22" strokeWidth="1" strokeDasharray="2 6" />
          <circle className="wr-arc" cx="60" cy="60" r="38" fill="none" stroke="currentColor" strokeWidth="1.25" strokeDasharray="48 192" strokeLinecap="round" />
          <line x1="60" y1="4" x2="60" y2="16" stroke="currentColor" strokeWidth="1" strokeOpacity="0.65" />
          <line x1="60" y1="104" x2="60" y2="116" stroke="currentColor" strokeWidth="1" strokeOpacity="0.65" />
          <line x1="4" y1="60" x2="16" y2="60" stroke="currentColor" strokeWidth="1" strokeOpacity="0.65" />
          <line x1="104" y1="60" x2="116" y2="60" stroke="currentColor" strokeWidth="1" strokeOpacity="0.65" />
        </svg>
        <span className="wake-reticle-tag">{decoded}</span>
      </div>
    </div>
  );
}
