import React, { useEffect, useRef, useState } from "react";
import { MapPin, Plus, Check, RefreshCw, ArrowRight, X, SlidersHorizontal } from "lucide-react";
import LiveText from "./LiveText";
import "./sports.css";

const text = (value) => String(value ?? "");

export default function SportsPicker({ s, send, compact = false }) {
  const catalog = s.catalog || {}, court = s.court || {};
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [tab, setTab] = useState("catalog"); // catalog | manage | create | edit | copy | delete
  const [campus, setCampus] = useState("");
  const [area, setArea] = useState("");
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const [mode, setMode] = useState(court.badminton_mode === "court" ? "court" : "time");
  const [target, setTarget] = useState(null);
  const [title, setTitle] = useState("");
  const [switching, setSwitching] = useState(false);
  const [picks, setPicks] = useState([]);
  const [order, setOrder] = useState("latest");
  const [limit, setLimit] = useState(true);
  const [editMode, setEditMode] = useState("");
  const [draft, setDraft] = useState("");
  const requested = useRef(false);

  const templates = (s.presets || []).filter(Boolean);
  const current = [
    court.campus,
    court.stadium_name,
    court.project_name,
    court.badminton_mode === "time" ? "任意场地" : court.name,
  ].filter(Boolean).join(" · ");

  const categories = catalog.categories || [], stadiums = catalog.stadiums || [];
  const venues = catalog.venues || [], areas = catalog.areas || [];
  const locked = s.monitoring || s.submitting || s.busy || s.draining || s.login_pending || !s.has_session;
  const loading = pending || catalog.loading;
  const disabled = locked || loading;
  const campuses = [...new Set(stadiums.map((row) => row.campus).filter(Boolean))];
  const filtered = stadiums.filter((row) => !campus || row.campus === campus);
  const inCampus = filtered.some((r) => text(r.stadium_id) === text(catalog.stadium_id));
  const selectedArea = inCampus && areas.find((row) => text(row.area_id) === area);
  const freeArea = selectedArea?.has_free_slots === true;
  const badminton = text(catalog.category_id) === "3" ||
    categories.find((row) => text(row.category_id) === text(catalog.category_id))?.name === "羽毛球";
  const anyCourt = badminton && mode === "time";
  const canApply = anyCourt ? inCampus && !!catalog.venue_id && areas.some((row) => row.has_free_slots === true) : freeArea;

  const reason = !s.has_session ? "请先登录后选择场馆。" :
    s.submitting ? "请等待当前预约结果返回后再切换。" :
    s.monitoring ? "请先停止自动预约，再切换场馆。" :
    s.busy || s.draining || s.login_pending ? "当前操作结束后可切换场馆。" :
    "";

  function openDrawer(kind = "catalog", row = null) {
    setMessage("");
    setSwitching(false);
    setTarget(row);
    setTab(kind);
    setTitle(kind === "copy" ? `${row.title.slice(0, 28)} 副本` : row?.title || "");
    if (kind === "edit" && row) {
      setPicks(row.times || []);
      setOrder(row.priority || "latest");
      setLimit(row.daily_limit !== false);
      setEditMode(row.court?.badminton_mode || "");
    }
    setDrawerOpen(true);
  }

  function closeDrawer() {
    setDrawerOpen(false);
    setMessage("");
  }

  async function request(action, values = {}) {
    if (disabled) return;
    setPending(true);
    setMessage("");
    try {
      const result = await send(action, values);
      if (result?.error) setMessage(result.error);
      return result;
    } catch {
      setMessage("场馆信息暂不可用，请稍后刷新目录。");
    } finally {
      setPending(false);
    }
  }

  async function saveTemplate() {
    const values = { id: target?.id, title };
    if (tab === "edit") {
      const choice = switching
        ? {
            category_id: catalog.category_id,
            stadium_id: catalog.stadium_id,
            venue_id: catalog.venue_id,
            area_id: anyCourt ? "" : area,
            badminton_mode: mode,
          }
        : originalMode !== editMode && originalMode
          ? { badminton_mode: editMode }
          : null;
      Object.assign(values, {
        times: unrestricted ? [] : picks,
        priority: order,
        daily_limit: limit,
        court: choice,
      });
    }
    const result = await request(`template_${tab}`, values);
    if (result && !result.error) {
      if (tab === "create") closeDrawer();
      else openDrawer("manage");
    }
  }

  useEffect(() => { setCampus(""); setArea(""); }, [catalog.category_id]);
  useEffect(() => setArea(""), [catalog.stadium_id, catalog.venue_id]);
  useEffect(
    () => setMode(court.badminton_mode === "court" ? "court" : "time"),
    [catalog.category_id, court.badminton_mode, court.venue_id],
  );
  useEffect(() => {
    if (drawerOpen && tab === "catalog" && !locked && !loading && !categories.length && !requested.current) {
      requested.current = true;
      request("catalog_home");
    }
  }, [drawerOpen, tab, locked, loading, categories.length]);
  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e) => { if (e.key === "Escape") closeDrawer(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawerOpen]);

  const suggested = [
    venues.find((v) => v.venue_id === catalog.venue_id)?.project_name,
    stadiums.find((st) => st.stadium_id === catalog.stadium_id)?.name,
    anyCourt ? "任意场地" : selectedArea?.name,
  ].filter(Boolean).join(" · ").slice(0, 32);

  const originalMode = target?.court?.badminton_mode;
  const unrestricted = switching ? badminton && mode === "court" : editMode === "court";
  const preview = catalog.preview?.id === target?.id ? catalog.preview : null;
  const available = switching
    ? (anyCourt ? areas : [selectedArea]).flatMap((a) => a?.times || [])
    : preview?.times || [];
  const options = [...new Set([...(target?.times || []), ...picks, ...available])].sort();

  function refreshTimes() {
    return request("catalog_template_times", { id: target.id });
  }
  useEffect(() => {
    if (drawerOpen && tab === "edit" && !switching && !unrestricted && target?.id) refreshTimes();
  }, [drawerOpen, tab, target?.id, switching, unrestricted]);

  function renderDirectory(editing) {
    return (
      <div className="sports-grid">
        <label>
          <span>运动项目</span>
          <select aria-label="运动项目" value={text(catalog.category_id)} disabled={disabled || !categories.length}
            onChange={(e) => request("catalog_category", { category_id: e.target.value })}>
            <option value="" disabled>选择运动项目</option>
            {categories.map((row) => <option key={row.category_id} value={text(row.category_id)}>{row.name}</option>)}
          </select>
        </label>
        <label>
          <span>校区</span>
          <select aria-label="校区" value={campus} disabled={disabled || !stadiums.length}
            onChange={(e) => { setCampus(e.target.value); setArea(""); }}>
            <option value="">全部校区</option>
            {campuses.map((name) => <option key={name}>{name}</option>)}
          </select>
        </label>
        <label className="sports-wide">
          <span>场馆</span>
          <select aria-label="场馆" value={filtered.some((row) => text(row.stadium_id) === text(catalog.stadium_id)) ? text(catalog.stadium_id) : ""}
            disabled={disabled || !filtered.length}
            onChange={(e) => request("catalog_stadium", { stadium_id: e.target.value })}>
            <option value="" disabled>{stadiums.length ? "选择场馆" : "先选择运动项目"}</option>
            {filtered.map((row) => <option key={row.stadium_id} value={text(row.stadium_id)}>{row.name}</option>)}
          </select>
        </label>
        <label className="sports-wide">
          <span>场馆内项目</span>
          <select aria-label="场馆内项目" value={text(catalog.venue_id)} disabled={disabled || !inCampus || !venues.length}
            onChange={(e) => request("catalog_venue", { venue_id: e.target.value })}>
            <option value="" disabled>选择场馆内项目</option>
            {venues.map((row) => <option key={row.venue_id} value={text(row.venue_id)}>{row.project_name}</option>)}
          </select>
        </label>
        {badminton && (
          <fieldset className="sports-mode sports-wide" disabled={disabled}>
            <legend>羽毛球监控方式</legend>
            <label>
              <input type="radio" name={editing ? "template-mode" : "badminton-mode"} value="time"
                checked={mode === "time"} onChange={() => setMode("time")} />
              <span><strong>指定时段，任意场地</strong><small>勾选时段后，监控当前馆内任意免费场地</small></span>
            </label>
            <label>
              <input type="radio" name={editing ? "template-mode" : "badminton-mode"} value="court"
                checked={mode === "court"} onChange={() => setMode("court")} />
              <span><strong>指定场地，任意时段</strong><small>选定场地后，自动监控全部可预约时段</small></span>
            </label>
          </fieldset>
        )}
        {!anyCourt && (
          <label className="sports-wide">
            <span>具体场地</span>
            <select aria-label="具体场地" value={area} disabled={disabled || !inCampus || !areas.length}
              onChange={(e) => setArea(e.target.value)}>
              <option value="" disabled>选择具体场地</option>
              {areas.map((row) => (
                <option key={row.area_id} value={text(row.area_id)} disabled={row.has_free_slots !== true}>
                  {row.name}{row.has_free_slots === true ? "" : " · 暂无免费场次"}
                </option>
              ))}
            </select>
          </label>
        )}
        {!editing && (
          <label className="sports-wide">
            <span>保存为模板名称</span>
            <input maxLength={32} placeholder={suggested || "选择场馆后自动命名"} value={draft} onChange={(e) => setDraft(e.target.value)} />
          </label>
        )}
      </div>
    );
  }

  return (
    <section className={"sports-picker" + (compact ? " sports-compact" : "")} aria-label="运动与场馆">
      {!compact && (
        <div className="sports-head">
          <span className="sports-icon"><MapPin size={15} /></span>
          <div className="sports-summary"><strong>当前场馆</strong><span>{current || "请选择场馆"}</span></div>
        </div>
      )}
      <div className="sports-body" aria-busy={!!loading}>
        <div className="sports-presets" aria-label="常用预约模板">
          {templates.map((row) => (
            <button
              key={row.id}
              disabled={disabled}
              className="sports-preset-load"
              aria-pressed={!!row.active}
              title={`${row.detail} · ${row.summary}`}
              onClick={async () => {
                const result = await request("template_load", { id: row.id });
                if (result && !result.error) { setArea(""); setDraft(""); requested.current = false; }
              }}
            >
              <strong>{row.active && <Check size={12} />}{row.title}</strong>
            </button>
          ))}
          <button
            className="sports-open-drawer"
            disabled={disabled}
            onClick={() => openDrawer("catalog")}
            title={reason || "添加场馆或管理常用模板"}
          >
            <Plus size={13} />场馆 / 模板
          </button>
        </div>
        {!drawerOpen && message && <p className="sports-error" role="alert">{message}</p>}
      </div>

      {drawerOpen && (
        <div className="drawer-backdrop" onClick={closeDrawer}>
          <div className="slide-drawer" role="dialog" aria-label="运动场馆目录与常用模板" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-head">
              <div>
                <h3>{{ catalog: "运动场馆目录与常用模板", manage: "管理常用模板", create: "保存当前选择", edit: "编辑模板", copy: "复制模板", delete: "删除模板" }[tab]}</h3>
                <p>{s.plan?.enabled ? "计划执行时使用当前场馆和预约设置。" : (current || "选择运动与场馆，一键保存为常用预设")}</p>
              </div>
              <button aria-label="关闭抽屉" onClick={closeDrawer}><X size={16} /></button>
            </div>

            {(tab === "catalog" || tab === "manage") && (
              <div className="drawer-tabs" role="tablist">
                <button role="tab" aria-selected={tab === "catalog"} className={tab === "catalog" ? "active" : ""} onClick={() => setTab("catalog")}>
                  <Plus size={13} />添加运动与场馆
                </button>
                <button role="tab" aria-selected={tab === "manage"} className={tab === "manage" ? "active" : ""} onClick={() => setTab("manage")}>
                  <SlidersHorizontal size={13} />管理模板 ({templates.length})
                </button>
              </div>
            )}

            <div className="drawer-body">
              {reason && <p className="sports-help">{reason}</p>}
              {tab === "catalog" ? (
                <>
                  {renderDirectory(false)}
                  {catalog.error && <p className="sports-error" role="alert">{catalog.error}</p>}
                  {!loading && categories.length > 0 && catalog.category_id && !stadiums.length && (
                    <p className="sports-help" role="status">学校暂未返回该运动的可选场馆。</p>
                  )}
                </>
              ) : tab === "manage" ? (
                <div className="drawer-list">
                  {templates.length ? templates.map((row) => (
                    <div className="sports-manage-row" key={row.id}>
                      <div className="manage-meta">
                        <strong>{row.title}{row.active && <small className="manage-active">当前</small>}</strong>
                        <span>{row.detail}</span>
                        <span>{row.summary}</span>
                      </div>
                      <div className="manage-ops">
                        <button disabled={disabled} onClick={() => openDrawer("edit", row)}>编辑</button>
                        <button onClick={() => openDrawer("copy", row)}>复制</button>
                        <button className="p-danger" onClick={() => openDrawer("delete", row)}>删除</button>
                      </div>
                    </div>
                  )) : <p className="sports-help">暂无已保存模板，可将当前场馆保存为模板。</p>}
                </div>
              ) : (
                <div className="template-editor">
                  <p className="sports-help">
                    {tab === "delete"
                      ? `删除「${target?.title}」？不影响当前场馆和已预约订单。`
                      : (target?.detail || current)}
                  </p>
                  {tab !== "delete" && (
                    <label>
                      <span>模板名称</span>
                      <input maxLength={32} placeholder="例如：晚间健身" value={title} onChange={(e) => setTitle(e.target.value)} />
                    </label>
                  )}
                  {tab === "edit" && (
                    <>
                      <button className="template-switch" aria-pressed={switching} disabled={disabled} onClick={() => {
                        setSwitching(!switching); setArea(""); setCampus("");
                        if (!switching && !categories.length) request("catalog_home");
                      }}>
                        {switching ? "保留原场馆" : "更换运动与场馆"}
                      </button>
                      {switching ? (
                        <>
                          {renderDirectory(true)}
                          <button disabled={disabled} onClick={() => request("catalog_home")}><LiveText text={loading ? "读取中…" : "刷新目录"} /></button>
                          {catalog.error && <p className="sports-error" role="alert">{catalog.error}</p>}
                        </>
                      ) : originalMode && (
                        <label>
                          <span>羽毛球预约方式</span>
                          <select name="template-mode" value={editMode} onChange={(e) => setEditMode(e.target.value)}>
                            <option value="time">指定时段，任意场地</option>
                            <option value="court">指定场地，任意时段 · {target.court.name}</option>
                          </select>
                        </label>
                      )}
                      {!unrestricted && (
                        <>
                          <strong className="editor-label">入场时段 · 已选 {picks.length}</strong>
                          <div className="template-times">
                            {options.map((t) => (
                              <button key={t} aria-pressed={picks.includes(t)}
                                onClick={() => setPicks(picks.includes(t) ? picks.filter((x) => x !== t) : [...picks, t])}>
                                {t}
                              </button>
                            ))}
                          </div>
                          {!switching && (
                            <div className="sports-help" role="status">
                              <LiveText text={loading ? "正在读取场馆时段…" : catalog.error || (!available.length ? "场馆暂无免费时段。" : "")} />
                              <button type="button" disabled={disabled} onClick={refreshTimes}>刷新时段</button>
                            </div>
                          )}
                        </>
                      )}
                      <label className="template-priority">
                        <span>时段优先级</span>
                        <select value={order} onChange={(e) => setOrder(e.target.value)}>
                          <option value="earliest">早场优先</option>
                          <option value="latest">晚场优先</option>
                        </select>
                      </label>
                      <label className="template-limit">
                        <input type="checkbox" checked={limit} onChange={(e) => setLimit(e.target.checked)} />
                        <span>同一运动每天约到一场后停止</span>
                      </label>
                    </>
                  )}
                </div>
              )}
              {message && <p className="sports-error" role="alert">{message}</p>}
            </div>

            <div className="drawer-foot">
              {tab === "catalog" ? (
                <>
                  <button className="sports-refresh" disabled={disabled} onClick={() => request("catalog_home")}>
                    <RefreshCw size={14} className={loading ? "spin" : ""} />{loading ? "读取中" : "刷新目录"}
                  </button>
                  <button className="primary sports-apply" disabled={disabled || !canApply} onClick={async () => {
                    const result = await request("catalog_apply", {
                      title: draft.trim() || suggested,
                      area_id: anyCourt ? "" : area,
                      ...(badminton ? { badminton_mode: mode } : {}),
                    });
                    if (result && !result.error) { setArea(""); setDraft(""); requested.current = false; closeDrawer(); }
                  }}>
                    添加并使用<ArrowRight size={14} />
                  </button>
                </>
              ) : tab === "manage" ? (
                <button className="primary sports-save-current" disabled={disabled || !current} onClick={() => openDrawer("create")}>
                  <Plus size={14} />保存当前选择为新模板
                </button>
              ) : (
                <>
                  <button onClick={() => tab === "create" ? closeDrawer() : openDrawer("manage")}>取消</button>
                  <button className="primary" disabled={disabled || (switching && !canApply) || (tab !== "delete" && !title.trim())} onClick={saveTemplate}>
                    {tab === "delete" ? "确认删除" : tab === "edit" ? "保存修改" : "保存新模板"}
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
