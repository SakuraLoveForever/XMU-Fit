// Counter-rotating holographic orbital core matching Layout A prototype.
export default function Strength({ monitoring = false, seconds = 10 }) {
  return (
    <div className="orbital-core-wrap" aria-hidden="true">
      <svg viewBox="0 0 80 80" className={"strength orbital-core" + (monitoring ? " is-live" : "")}>
        <defs>
          <linearGradient id="og1" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor={monitoring ? "#5df2b8" : "#a980ff"} />
            <stop offset="100%" stopColor="#6c4ef2" stopOpacity="0.12" />
          </linearGradient>
          <linearGradient id="og2" x1="1" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#dcff8d" />
            <stop offset="100%" stopColor="#8c6eff" stopOpacity="0.15" />
          </linearGradient>
        </defs>
        <circle cx="40" cy="40" r="35" fill="none" stroke="rgba(186,162,255,0.12)" strokeWidth="1" />
        <g className="orb-cw">
          <circle cx="40" cy="40" r="32" fill="none" stroke="url(#og1)" strokeWidth="2.4" strokeDasharray="68 140" strokeLinecap="round" />
          <circle cx="40" cy="8" r="2.2" fill={monitoring ? "#5df2b8" : "#d6c8ff"} />
        </g>
        <g className="orb-ccw">
          <circle cx="40" cy="40" r="24" fill="none" stroke="url(#og2)" strokeWidth="1.6" strokeDasharray="36 120" strokeLinecap="round" />
        </g>
      </svg>
      <div className="orbital-core-label">
        <strong>{seconds}s</strong>
        <span className={monitoring ? "is-live" : ""}>{monitoring ? "LIVE" : "CORE"}</span>
      </div>
    </div>
  );
}
