import { useState } from "react";

const DAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

function dayIndex(raw) {
  const n = Number(raw);
  if (n >= 1 && n <= 7) return n - 1;
  return "一二三四五六日".indexOf(raw);
}

function heatLevel(count, max) {
  if (!count || !max) return 0;
  const ratio = count / max;
  if (ratio >= 0.85) return 6;
  if (ratio >= 0.65) return 5;
  if (ratio >= 0.45) return 4;
  if (ratio >= 0.25) return 3;
  if (ratio >= 0.12) return 2;
  return 1;
}

function levelLabel(lvl) {
  if (lvl <= 0) return "暂无采样";
  if (lvl <= 1) return "拥挤 · 极少空位";
  if (lvl <= 2) return "偏紧 · 偶有空位";
  if (lvl <= 4) return "适中 · 可关注";
  if (lvl === 5) return "宽松 · 较多空位";
  return "空闲 · 极易捡漏";
}

export function parseStats(text = "") {
  const result = /任务成功率 (\S+?)，确认 (\d+) \/ 已授权目标日 (\d+).*?；未知 (\d+)/.exec(text);
  const parsed = [...text.matchAll(/^星期(\S+) (\d{2}:\d{2})：(\d+)$/gm)].map(([, day, hour, count]) => ({
    dayIdx: dayIndex(day),
    dayLabel: "周" + (" 一二三四五六日"[Number(day)] || day),
    hour,
    count: Number(count),
  }));
  return {
    rate: result ? result[1] : "—",
    pct: result ? Math.max(0, Math.min(100, parseFloat(result[1]) || 0)) : 0,
    confirmed: result ? result[2] : "0",
    authorized: result ? result[3] : "0",
    unknown: result ? result[4] : "0",
    parsed,
  };
}

export default function Insights({ text, venue }) {
  const [hover, setHover] = useState(null);
  const [showRaw, setShowRaw] = useState(false);
  const { parsed } = parseStats(text);
  const hours = [...new Set(parsed.map((p) => p.hour))].sort();
  const maxCount = parsed.reduce((m, p) => Math.max(m, p.count), 0);
  const gridMap = new Map(parsed.map((p) => [`${p.dayIdx}-${p.hour}`, p.count]));

  const hoverText = hover
    ? `${DAYS[hover.c]} ${hover.hour} · 观测到 ${hover.count} 段空位（${levelLabel(hover.lvl)}）`
    : venue ? `当前场馆 · ${venue}` : "悬停查看空位频次，无采样不表示没有空位";

  if (!hours.length) {
    return (
      <section className="v-glass hud-corners heatmap-card" aria-label="完整统计报告">
        <span className="c-tl" aria-hidden="true" />
        <span className="c-br" aria-hidden="true" />
        <div className="heatmap-top">
          <div>
            <h2>观察到空位的时段 · 空位分布热力图</h2>
            <p className="heatmap-readout">当前暂无时段分布采样，开启统计并运行查询后将生成热力矩阵。</p>
          </div>
        </div>
        <pre className="v-recess heatmap-raw no-scrollbar">{text}</pre>
      </section>
    );
  }

  return (
    <section className="v-glass hud-corners heatmap-card" aria-label="空位分布热力图">
      <span className="c-tl" aria-hidden="true" />
      <span className="c-br" aria-hidden="true" />
      <div className="heatmap-top">
        <div>
          <h2>观察到空位的时段 · 空位分布热力图</h2>
          <p className={hover ? "heatmap-readout active" : "heatmap-readout"}>{hoverText}</p>
        </div>
        <button type="button" className="heatmap-toggle" onClick={() => setShowRaw((v) => !v)}>
          {showRaw ? "返回热力图" : "完整原始统计报告"}
        </button>
      </div>

      {showRaw ? (
        <pre className="v-recess heatmap-raw no-scrollbar">{text}</pre>
      ) : (
        <>
          <div className="heatmap-grid">
            <span aria-hidden="true" />
            {DAYS.map((d, ci) => (
              <span key={d} className={"heatmap-col" + (hover?.c === ci ? " active" : "")}>{d}</span>
            ))}
            {hours.map((hour) => (
              <div className="heatmap-row" key={hour}>
                <span className={"heatmap-hour" + (hover?.hour === hour ? " active" : "")}>{hour}</span>
                {DAYS.map((d, ci) => {
                  const count = gridMap.get(`${ci}-${hour}`) || 0;
                  const lvl = heatLevel(count, maxCount);
                  const cross = hover && (hover.c === ci || hover.hour === hour);
                  return (
                    <button
                      type="button"
                      key={d}
                      className={`heatmap-cell heat-${lvl}` + (cross ? " cross" : "")}
                      aria-label={`${d} ${hour} 观测空位 ${count} 段 ${levelLabel(lvl)}`}
                      onMouseEnter={() => setHover({ c: ci, hour, count, lvl })}
                      onMouseLeave={() => setHover(null)}
                      onFocus={() => setHover({ c: ci, hour, count, lvl })}
                      onBlur={() => setHover(null)}
                    >
                      {count || "0"}
                    </button>
                  );
                })}
              </div>
            ))}
          </div>

          <div className="v-recess heatmap-legend" aria-label="热力图例">
            <span>图例（数字 = 观测到空位的段数）</span>
            <div className="heatmap-legend-items">
              <span><i className="heat-1" aria-hidden="true" />拥挤 / 极少空位</span>
              <span><i className="heat-3" aria-hidden="true" />适中 / 偶有余量</span>
              <span className="legend-loose"><i className="heat-5" aria-hidden="true" />宽松 / 较多空位</span>
              <span className="legend-peak"><i className="heat-6" aria-hidden="true" />空闲 / 极易捡漏</span>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
