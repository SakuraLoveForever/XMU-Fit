import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Activity, CircleCheck, CircleX, TriangleAlert, Clock3, CircleMinus, Check, RotateCcw, ChevronRight, Copy, Search, LoaderCircle } from "lucide-react";
import "./logs.css";

const types = {
  已取消: [RotateCcw, "purple"], 预约成功: [CircleCheck, "green"], 等待中: [Clock3, "blue"],
  无余量: [CircleMinus, "neutral"], 已同步: [Check, "teal"], 失败: [CircleX, "red"],
  限流: [TriangleAlert, "amber"], 已送达: [Check, "green"], 已登录: [CircleCheck, "teal"],
  已接收: [Check, "teal"], 已启动: [Activity, "purple"], 请求成功: [Check, "teal"], 进行中: [LoaderCircle, "blue"],
  已停止: [CircleMinus, "neutral"], 警告: [TriangleAlert, "amber"], 信息: [Activity, "neutral"],
};

// Older controllers can still supply plain logs. Unknown lines remain readable in full.
export function fallbackRows(text = "") {
  return text.split("\n").filter(Boolean).map(raw => {
    const time = raw.match(/(?:T|\s)(\d{2}:\d{2}:\d{2}(?:[.,]\d+)?)/)?.[1] || "";
    const http = raw.match(/(?:status=|HTTP\s+)([1-5]\d{2})\b/)?.[1] || "";
    const ms = raw.match(/elapsed_ms=([\d.]+)|查询\s+([\d.]+)ms/);
    let status = /(?:429|限流|频繁|BACKOFF)/.test(raw) ? "限流" : /(?:ERROR|失败|拒绝)/.test(raw) ? "失败" : /(?:WARNING|警告)/.test(raw) ? "警告" : /(?:预约成功|BOOKED)/.test(raw) ? "预约成功" : /(?:CANCELLED|已确认取消)/.test(raw) ? "已取消" : /(?:available False|无符合|无余量|available=0)/.test(raw) ? "无余量" : http === "200" ? "请求成功" : "信息";
    const module = /(?:poll |场次|余量|getInterval)/.test(raw) ? "场次" : /(?:取消|CANCELLED)/.test(raw) ? "取消" : /(?:HTTP|网络)/.test(raw) ? "网络" : /(?:登录|认证)/.test(raw) ? "登录" : /(?:订单|核对)/.test(raw) ? "订单" : /(?:飞书|通知)/.test(raw) ? "通知" : /(?:预约|BOOKED)/.test(raw) ? "预约" : "系统";
    return {time, module, status, message: raw.replace(/^.*?\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:\+\d{2}:\d{2})?\s*(?:INFO |WARNING |ERROR )?/, ""), http, duration: ms ? `${ms[1] || ms[2]} ms` : "", interval: raw.match(/启动间隔 ([\d.]+s)/)?.[1] || "", raw};
  });
}

export default function Logs({ s, follow, setFollow, kind, set }) {
  const output = useRef(null);
  const [module, setModule] = useState("");
  const [status, setStatus] = useState("");
  const [query, setQuery] = useState("");
  const [copied, setCopied] = useState("");
  const rows = useMemo(() => (Array.isArray(s.log_rows?.[kind]) ? s.log_rows[kind] : fallbackRows(s.logs?.[kind])).slice(-100), [s.log_rows, s.logs, kind]);
  const visible = rows.filter(r => (!module || r.module === module) && (!status || r.status === status) && Object.values(r).join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const signature = visible.map(r => r.raw).join("\n");
  const previous = useRef(null);
  useLayoutEffect(() => {
    const box = output.current;
    const changed = previous.current !== signature;
    if (follow && changed) box.scrollTop = box.scrollHeight;
    previous.current = signature;
  }, [signature, kind, follow]);
  useLayoutEffect(() => {
    if (!follow) return;
    const box = output.current;
    box.scrollTop = box.scrollHeight;
    const resize = new ResizeObserver(() => { box.scrollTop = box.scrollHeight; });
    resize.observe(box);
    return () => resize.disconnect();
  }, [follow]);
  useEffect(() => { setModule(""); setStatus(""); }, [kind]);
  async function copy() {
    try {
      await navigator.clipboard.writeText(visible.map(r => r.raw).join("\n"));
      setCopied("已复制筛选结果");
    } catch { setCopied("复制失败，可展开原文后选择复制"); }
  }
  return <section className="logs structured-logs" aria-label="运行日志明细">
    <div className="toolbar">
      <div className="segments">{Object.entries({all: "全部", success: "预约成功", error: "异常"}).map(([k, label]) => <button key={k} aria-pressed={kind === k} onClick={() => set(k)}>{label}</button>)}</div>
      <label className="log-follow">自动滚动<input type="checkbox" role="switch" checked={follow} onChange={e => setFollow(e.target.checked)} /></label>
      <button onClick={copy} aria-label="复制当前日志"><Copy size={15} />复制</button>
    </div>
    <div className="log-filters">
      <select aria-label="日志模块" value={module} onChange={e => setModule(e.target.value)}><option value="">全部模块</option>{[...new Set(rows.map(r => r.module))].map(m => <option key={m}>{m}</option>)}</select>
      <select aria-label="日志状态" value={status} onChange={e => setStatus(e.target.value)}><option value="">全部状态</option>{[...new Set(rows.map(r => r.status))].map(m => <option key={m}>{m}</option>)}</select>
      <label className="log-search"><Search size={15} /><input aria-label="搜索日志" placeholder="搜索事件、运动或状态码" value={query} onChange={e => setQuery(e.target.value)} /></label>
      <span className="log-count">{visible.length} / {rows.length} 条 · 最近 100 条</span>
    </div>
    <div className="log-table" ref={output} tabIndex={0} aria-label="日志内容">
      <div className="log-grid log-heading" aria-hidden="true"><span>时间</span><span className="log-module">模块</span><span>业务状态</span><span>事件</span><span className="log-http">HTTP</span><span className="log-duration">耗时</span><span className="log-interval">间隔</span><span /></div>
      {visible.length ? visible.map((r, i) => {
        const [Icon, tone] = types[r.status] || types.信息;
        const durationMs = parseFloat(r.duration) * (/ms/.test(r.duration) ? 1 : 1000);
        const durationTone = durationMs >= 3000 ? "log-red" : durationMs >= 1000 ? "log-amber" : "";
        return <details className="log-entry" key={`${r.raw}-${i}`} data-raw={r.raw} onToggle={e => {
            if (follow && e.currentTarget.open && i === visible.length - 1) requestAnimationFrame(() => {
              if (output.current) output.current.scrollTop = output.current.scrollHeight;
            });
          }}>
          <summary className="log-grid">
            <time className="log-time" title={r.time}>{r.time || "—"}</time><span className="log-module">{r.module}</span>
            <span className={`log-badge log-${tone}`}><Icon size={14} aria-hidden="true" />{r.status}</span>
            <span className="log-message">{r.message || r.raw}<small className="log-mobile-meta">{r.module} · HTTP {r.http || "—"} · 耗时 {r.duration || "—"} · 间隔 {r.interval || "—"}</small></span>
            <span className={`log-http ${r.http === "429" ? "log-amber" : ""}`}>{r.http || "—"}</span><span className={`log-duration ${durationTone}`}>{r.duration || "—"}</span><span className="log-interval">{r.interval || "—"}</span><ChevronRight className="log-chevron" size={14} aria-hidden="true" />
          </summary>
          <div className="log-detail"><span>日志原文</span><pre tabIndex={0}>{r.raw}</pre></div>
        </details>;
      }) : <p className="log-empty">{rows.length ? "没有符合筛选条件的日志" : "暂无日志"}</p>}
    </div>
    <div className="log-caption"><span role="status">{copied || "HTTP 表示请求状态，业务结果请查看状态列。"}</span><span>点击事件展开原文 · 按时间从早到晚</span></div>
  </section>;
}
