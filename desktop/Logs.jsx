import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Copy, Search } from "lucide-react";
import "./logs.css";
import { beijingMinute } from "./policy";

const todayInBeijing = () => beijingMinute().slice(0, 10);

const tones = {
  预约成功: "green", 已送达: "green",
  已同步: "teal", 已登录: "teal", 已接收: "teal", 请求成功: "teal",
  等待中: "blue", 进行中: "blue",
  限流: "amber", 警告: "amber", 失败: "red",
  已启动: "purple", 已取消: "purple",
  无余量: "neutral", 已停止: "neutral", 信息: "neutral",
};

export function fallbackRows(text = "") {
  return text.split("\n").filter(Boolean).map((raw) => {
    const time = raw.match(/(?:T|\s)(\d{2}:\d{2}:\d{2}(?:[.,]\d+)?)/)?.[1] || "";
    const http = raw.match(/(?:status=|HTTP\s+)([1-5]\d{2})\b/)?.[1] || "";
    const ms = raw.match(/elapsed_ms=([\d.]+)|查询\s+([\d.]+)ms/);
    const status = /(?:429|限流|频繁|BACKOFF)/.test(raw) ? "限流"
      : /(?:ERROR|失败|拒绝)/.test(raw) ? "失败"
      : /(?:WARNING|警告)/.test(raw) ? "警告"
      : /(?:预约成功|BOOKED)/.test(raw) ? "预约成功"
      : /(?:CANCELLED|已确认取消)/.test(raw) ? "已取消"
      : /(?:available False|无符合|无余量|available=0)/.test(raw) ? "无余量"
      : http === "200" ? "请求成功" : "信息";
    const module = /(?:poll |场次|余量|getInterval)/.test(raw) ? "场次"
      : /(?:取消|CANCELLED)/.test(raw) ? "取消"
      : /(?:HTTP|网络)/.test(raw) ? "网络"
      : /(?:登录|认证)/.test(raw) ? "认证"
      : /(?:订单|核对)/.test(raw) ? "订单"
      : /(?:飞书|通知)/.test(raw) ? "通知"
      : /(?:预约|BOOKED)/.test(raw) ? "预约" : "系统";
    return {
      time,
      module,
      status,
      message: raw.replace(/^.*?\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:\+\d{2}:\d{2})?\s*(?:INFO |WARNING |ERROR )?/, ""),
      http,
      duration: ms ? `${ms[1] || ms[2]}ms` : "",
      interval: raw.match(/启动间隔 ([\d.]+s)/)?.[1] || "",
      raw,
    };
  });
}

export default function Logs({ s, send, follow, setFollow, kind, set }) {
  const output = useRef(null);
  const [module, setModule] = useState("");
  const [query, setQuery] = useState("");
  const [copied, setCopied] = useState("");
  const [selectedIdx, setSelectedIdx] = useState(-1);
  const [history, setHistory] = useState(false);
  const [timeline, setTimeline] = useState(false);
  const [archive, setArchive] = useState(null);
  const [day, setDay] = useState(todayInBeijing);
  const [followToday, setFollowToday] = useState(true);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [page, setPage] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(false);
  const [clearing, setClearing] = useState(true);
  const [historyError, setHistoryError] = useState("");
  const filterKey = useRef("");
  const preserveScroll = useRef(false);
  const running = !!(s.monitoring || s.submitting || s.queue?.running || s.queue?.busy);
  const wasRunning = useRef(running);

  useEffect(() => { set("all"); }, []);

  useEffect(() => {
    if (!followToday) return;
    const timer = setInterval(() => setDay(todayInBeijing()), 30000);
    return () => clearInterval(timer);
  }, [followToday]);

  useEffect(() => {
    const finished = wasRunning.current && !running;
    wasRunning.current = running;
    if (!history || !timeline || day !== todayInBeijing()) return;
    if (finished) setRefresh(v => v + 1);
    if (!running) return;
    const timer = setInterval(() => setRefresh(v => v + 1), 10000);
    return () => clearInterval(timer);
  }, [history, timeline, day, running]);

  useEffect(() => {
    if (!history) { filterKey.current = ""; return; }
    let active = true;
    const key = JSON.stringify([day, start, end, query, module, kind, page, timeline]);
    const background = filterKey.current === key;
    filterKey.current = key;
    preserveScroll.current = background;
    setClearing(!background);
    setLoading(true);
    const timer = setTimeout(async () => {
      let result;
      try {
        result = await send("log_history", { day, start, end, query, module, kind, page, timeline });
        const job = result?.history_job;
        while (active && job && result && !result.history && !result.error) {
          await new Promise(resolve => setTimeout(resolve, 250));
          if (!active) return;
          result = await send("log_history_result", { job });
        }
        if (!active) return;
        setLoading(false);
        setHistoryError(result?.error || (!result?.history ? "历史日志读取失败" : ""));
        if (result?.history) { setArchive(result.history); if (!background) setSelectedIdx(-1); }
      } catch {
        if (active) { setLoading(false); setHistoryError("历史日志读取失败，请重试"); }
      }
    }, 250);
    return () => { active = false; clearTimeout(timer); };
  }, [history, day, start, end, query, module, kind, page, refresh, timeline]);

  useEffect(() => { setPage(0); }, [day, start, end, query, module, kind, timeline]);

  const rows = useMemo(
    () => history ? archive?.rows || [] : (Array.isArray(s.log_rows?.[kind]) ? s.log_rows[kind] : fallbackRows(s.logs?.[kind])).slice(-500),
    [s.log_rows, s.logs, kind, history, archive],
  );
  const visible = history ? ((loading && clearing) || historyError ? [] : rows) : rows.filter(
    (r) =>
      (!module || r.module === module) &&
      Object.values(r).join(" ").toLowerCase().includes(query.trim().toLowerCase()),
  );
  const signature = visible.map((r) => r.raw).join("\n");
  const previous = useRef(null);
  const inspected = selectedIdx >= 0 && selectedIdx < visible.length
    ? visible[selectedIdx]
    : visible[visible.length - 1] || null;

  useLayoutEffect(() => {
    const box = output.current;
    const changed = previous.current !== signature;
    if (follow && !history && changed) box.scrollTop = box.scrollHeight;
    else if (history && changed && !preserveScroll.current) box.scrollTop = 0;
    previous.current = signature;
  }, [signature, kind, follow, history]);

  useLayoutEffect(() => {
    if (!follow || history) return;
    const box = output.current;
    box.scrollTop = box.scrollHeight;
    const resize = new ResizeObserver(() => { box.scrollTop = box.scrollHeight; });
    resize.observe(box);
    return () => resize.disconnect();
  }, [follow, history]);

  useEffect(() => { setModule(""); setSelectedIdx(-1); }, [kind]);

  async function copy(textValue, label) {
    try {
      await navigator.clipboard.writeText(textValue);
      setCopied(label);
      setTimeout(() => setCopied(""), 1800);
    } catch {
      setCopied("复制失败");
    }
  }

  function openTimeline() {
    setDay(todayInBeijing());
    setFollowToday(true);
    setStart(""); setEnd(""); setQuery(""); setModule(""); set("all");
    setPage(0); setSelectedIdx(-1); setTimeline(true); setHistory(true);
    setRefresh(v => v + 1);
  }

  return (
    <section className="logs structured-logs" aria-label="运行日志明细">
      <div className="v-glass log-topbar">
        <div className="v-recess segments">
          {Object.entries({ all: "全部", success: "预约成功", error: "异常" }).map(([k, label]) => (
            <button key={k} aria-pressed={kind === k} onClick={() => set(k)}>{label}</button>
          ))}
        </div>
        <select className="v-recess" aria-label="日志模块" value={module} onChange={(e) => { setModule(e.target.value); setSelectedIdx(-1); }}>
          <option value="">全部模块</option>
          {(history ? archive?.modules || [] : [...new Set(rows.map((r) => r.module))]).map((m) => <option key={m}>{m}</option>)}
        </select>
        <label className="v-recess log-search">
          <Search size={13} />
          <input aria-label="搜索日志" placeholder="搜索日志关键词 / HTTP 状态码..." value={query} onChange={(e) => { setQuery(e.target.value); setSelectedIdx(-1); }} />
        </label>
        <label className="log-follow">
          <input type="checkbox" role="switch" className="v-switch" checked={follow && !history} disabled={history} onChange={(e) => setFollow(e.target.checked)} />
          <span>自动跟随</span>
        </label>
        <button className="log-copy-btn" onClick={() => copy(visible.map((r) => r.raw).join("\n"), `已复制 ${visible.length} 条日志`)}>
          <Copy size={12} />复制
        </button>
        <button className="log-copy-btn" aria-pressed={history} onClick={() => { setHistory(!history); setTimeline(false); setModule(""); setSelectedIdx(-1); }}>{history ? "返回实时" : "历史日志"}</button>
        <button className="log-copy-btn" aria-pressed={history && timeline && day === todayInBeijing()} onClick={openTimeline}>今日预约时间线</button>
      </div>

      {history && <div className="v-glass log-topbar log-history" aria-label="历史日志筛选">
        <label>日期<input className="v-recess" type="date" aria-label="日志日期" value={day} onChange={e => { setFollowToday(false); setDay(e.target.value); }} /></label>
        <label><input type="checkbox" checked={timeline} onChange={e => setTimeline(e.target.checked)} />仅预约执行事件</label>
        <label>从<input className="v-recess" type="time" step="1" aria-label="日志开始时间" value={start} onChange={e => setStart(e.target.value)} /></label>
        <label>至<input className="v-recess" type="time" step="1" aria-label="日志结束时间" value={end} onChange={e => setEnd(e.target.value)} /></label>
        <button className="log-copy-btn" onClick={() => setRefresh(v => v + 1)}>查询刷新</button>
        <button className="log-copy-btn" disabled={loading || !archive?.page} onClick={() => setPage(archive.page - 1)}>上一页</button>
        <span role="status">{loading ? "读取中…" : historyError || `共 ${archive?.total || 0} 条 · 第 ${archive?.pages ? archive.page + 1 : 0}/${archive?.pages || 0} 页`}</span>
        <button className="log-copy-btn" disabled={loading || !archive || archive.page + 1 >= archive.pages} onClick={() => setPage(archive.page + 1)}>下一页</button>
        <small>{archive?.note || "从首条记录开始，每页 100 条，可翻页查看全部"}{timeline && running && day === todayInBeijing() ? " · 执行期间每 10 秒自动刷新" : ""}</small>
      </div>}
      {!history && <small className="log-retention-note">实时仅显示最近 500 条，早前记录可查看历史日志或今日预约时间线。</small>}

      <div className="logs-split">
        <div className="v-glass log-table-card">
          <div className="log-grid log-heading" aria-hidden="true">
            <span>TIME</span>
            <span>模块</span>
            <span>状态</span>
            <span>详情</span>
            <span>HTTP</span>
            <span className="r">耗时</span>
          </div>
          <div className="log-rows no-scrollbar" ref={output} tabIndex={0} aria-label="日志内容">
            {visible.length ? visible.map((r, i) => {
              const tone = tones[r.status] || "blue";
              const msVal = parseFloat(r.duration) * (/ms/.test(r.duration) ? 1 : 1000);
              const isSelected = inspected === r;
              return (
                <div
                  key={`${r.raw}-${i}`}
                  data-raw={r.raw}
                  className={"log-grid log-row" + (isSelected ? " is-selected" : "")}
                  role="button"
                  tabIndex={0}
                  aria-label={`查看日志详情 ${r.time}`}
                  onClick={() => setSelectedIdx(i)}
                  onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSelectedIdx(i); } }}
                >
                  <span className="log-time">{r.time || "—"}</span>
                  <span className="log-module">{r.module}</span>
                  <span><span className={`log-badge log-${tone}`}>{r.status}</span></span>
                  <span className="log-message">{r.message || r.raw}</span>
                  <span className={`log-http ${r.http === "429" ? "log-amber" : ""}`}>{r.http || "—"}</span>
                  <span className={`log-duration ${msVal > 180 ? "log-amber" : "log-green"}`}>{r.duration || "—"}</span>
                  {isSelected && <pre className="log-mobile-details">{r.raw}</pre>}
                </div>
              );
            }) : <p className="log-empty">{rows.length ? "无匹配日志" : "暂无日志"}</p>}
          </div>
        </div>

        <section className="v-glass hud-corners log-inspector" aria-label="报文检查器">
          <span className="c-tl" aria-hidden="true" />
          <span className="c-br" aria-hidden="true" />
          {inspected ? (
            <>
              <div className="ins-body no-scrollbar">
                <div className="inspector-head">PACKET INSPECTOR</div>
                <div className="v-recess inspector-meta">
                  <div><span>时间</span><b>{inspected.time || "—"}</b></div>
                  <div><span>模块 / 状态</span><b>{inspected.module} · {inspected.status}</b></div>
                  <div><span>HTTP / 耗时</span><b className="mint">{inspected.http || "—"} · {inspected.duration || "—"}</b></div>
                  <div><span>采样间隔</span><b>{inspected.interval || "—"}</b></div>
                </div>
                <div className="inspector-raw">
                  <span>原始报文摘录</span>
                  <pre className="v-recess">{inspected.raw}</pre>
                </div>
              </div>
              <button className="inspector-copy" onClick={() => copy(inspected.raw, "已复制单条原始日志")}>
                <Copy size={12} />{copied || "复制单条详情"}
              </button>
            </>
          ) : (
            <div className="log-empty">无匹配日志</div>
          )}
        </section>
      </div>
    </section>
  );
}
