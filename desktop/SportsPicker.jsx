import React, {useEffect, useRef, useState} from "react";
import {MapPin, ChevronDown, RefreshCw, ArrowRight} from "lucide-react";
import "./sports.css";

const text = value => String(value ?? "");

export default function SportsPicker({s, send}) {
  const catalog = s.catalog || {}, court = s.court || {};
  const [open, setOpen] = useState(false), [campus, setCampus] = useState("");
  const [area, setArea] = useState(""), [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const [mode, setMode] = useState(court.badminton_mode === "court" ? "court" : "time");
  const [overwrite, setOverwrite] = useState(null);
  const requested = useRef(false);
  const categories = catalog.categories || [], stadiums = catalog.stadiums || [];
  const venues = catalog.venues || [], areas = catalog.areas || [];
  const locked = s.monitoring || s.submitting || s.busy || s.draining ||
    s.login_pending || !s.has_session;
  const loading = pending || catalog.loading;
  const disabled = locked || loading;
  const campuses = [...new Set(stadiums.map(row=>row.campus).filter(Boolean))];
  const filtered = stadiums.filter(row=>!campus || row.campus===campus);
  const inCampus = filtered.some(r=>text(r.stadium_id)===text(catalog.stadium_id));
  const selectedArea = inCampus && areas.find(row=>text(row.area_id)===area);
  const freeArea = selectedArea?.has_free_slots === true;
  const badminton = text(catalog.category_id) === "3" ||
    categories.find(row=>text(row.category_id)===text(catalog.category_id))?.name === "羽毛球";
  const anyCourt = badminton && mode === "time";
  const canApply = anyCourt ? inCampus && !!catalog.venue_id && areas.some(row=>row.has_free_slots === true) : freeArea;
  const currentBadminton = text(court.category_id) === "3" || !!court.badminton_mode;
  const reason = !s.has_session ? "请先登录后选择场馆。" :
    s.submitting ? "请等待当前预约结果返回后再切换。" :
    s.monitoring ? "请先停止自动预约，再切换场馆。" :
    s.busy || s.draining || s.login_pending ? "当前操作结束后可切换场馆。" :
    "切换场馆或模式后，请确认日期与预约范围。";

  async function request(action, values={}) {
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
  useEffect(()=>{setCampus(""); setArea("");},[catalog.category_id]);
  useEffect(()=>setArea(""),[catalog.stadium_id,catalog.venue_id]);
  useEffect(()=>setMode(court.badminton_mode === "court" ? "court" : "time"),
    [catalog.category_id,court.badminton_mode,court.venue_id]);
  useEffect(()=>{
    if (open && !locked && !loading && !categories.length && !requested.current) {
      requested.current=true;
      request("catalog_home");
    }
  },[open,locked,loading,categories.length]);

  return <details className="sports-picker" open={open}
    onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>
      <span className="sports-icon"><MapPin size={17}/></span>
      <span className="sports-summary">
        <strong>运动与场馆</strong>
        <span>{[court.campus,court.project_name,currentBadminton && court.badminton_mode !== "court" ? "任意场地" : court.name].filter(Boolean).join(" · ") || "当前场馆"}</span>
        {currentBadminton && <span>{court.badminton_mode === "court" ? "指定场地 · 任意时段" : "指定时段 · 任意场地"}</span>}
      </span>
      <span className="sports-change">切换<ChevronDown size={15}/></span>
    </summary>
    <div className="sports-body" aria-busy={!!loading}>
      <p className="sports-help">{reason}</p>
      {s.plan?.enabled && <p className="sports-help" role="status">计划执行时使用当前场馆和预约设置。</p>}
      <section className="sports-presets" aria-label="保存的配置">
        <p className="sports-help">配置保存当前已应用的场馆、模式、日期、时段和查询间隔。</p>
        {[0,1,2].map(index=>{
          const preset = s.presets?.[index];
          return <div className="sports-preset" key={index}>
            <button className="sports-preset-load" disabled={disabled || !preset}
              aria-label={`加载配置 ${index+1}`}
              onClick={async()=>{
                const result=await request("preset_load",{index});
                if(result && !result.error){setArea("");setCampus("");setOverwrite(null);requested.current=false;}
              }}>
              <strong>配置 {index+1}{preset ? ` · ${preset.title}` : " · 未保存"}</strong>
              <span>{preset?.detail || "保存当前已应用参数后可直接加载"}</span>
            </button>
            <button className="sports-preset-save" disabled={disabled}
              aria-label={`保存配置 ${index+1}`}
              onClick={async()=>{
                if(preset){setOverwrite(index);return;}
                await request("preset_save",{index});
              }}>{preset ? "覆盖" : "保存"}</button>
          </div>;
        })}
        {overwrite !== null && <div className="sports-preset-confirm" role="group" aria-label="确认覆盖配置">
          <span>用当前已应用参数覆盖配置 {overwrite+1}？</span>
          <button disabled={disabled} onClick={async()=>{
            const result=await request("preset_save",{index:overwrite});
            if(result && !result.error)setOverwrite(null);
          }}>确认覆盖</button>
          <button onClick={()=>setOverwrite(null)}>取消</button>
        </div>}
      </section>
      <div className="sports-grid">
        <label><span>运动项目</span>
          <select aria-label="运动项目" value={text(catalog.category_id)} disabled={disabled || !categories.length}
            onChange={event=>request("catalog_category",{category_id:event.target.value})}>
            <option value="" disabled>选择运动项目</option>
            {categories.map(row=><option key={row.category_id} value={text(row.category_id)}>{row.name}</option>)}
          </select>
        </label>
        <label><span>校区</span>
          <select aria-label="校区" value={campus} disabled={disabled || !stadiums.length}
            onChange={event=>{setCampus(event.target.value);setArea("");}}>
            <option value="">全部校区</option>
            {campuses.map(name=><option key={name}>{name}</option>)}
          </select>
        </label>
        <label className="sports-wide"><span>场馆</span>
          <select aria-label="场馆" value={filtered.some(row=>text(row.stadium_id)===text(catalog.stadium_id)) ? text(catalog.stadium_id) : ""}
            disabled={disabled || !filtered.length}
            onChange={event=>request("catalog_stadium",{stadium_id:event.target.value})}>
            <option value="" disabled>{stadiums.length ? "选择场馆" : "先选择运动项目"}</option>
            {filtered.map(row=><option key={row.stadium_id} value={text(row.stadium_id)}>{row.name}</option>)}
          </select>
        </label>
        <label><span>场馆内项目</span>
          <select aria-label="场馆内项目" value={text(catalog.venue_id)} disabled={disabled || !inCampus || !venues.length}
            onChange={event=>request("catalog_venue",{venue_id:event.target.value})}>
            <option value="" disabled>选择场馆内项目</option>
            {venues.map(row=><option key={row.venue_id} value={text(row.venue_id)}>{row.project_name}</option>)}
          </select>
        </label>
        {badminton && <fieldset className="sports-mode sports-wide" disabled={disabled}>
          <legend>羽毛球监控方式</legend>
          <label><input type="radio" name="badminton-mode" value="time"
            checked={mode==="time"} onChange={()=>setMode("time")}/>
            <span><strong>指定时段，任意场地</strong><small>默认 · 勾选时段后，监控当前馆内任意免费场地</small></span>
          </label>
          <label><input type="radio" name="badminton-mode" value="court"
            checked={mode==="court"} onChange={()=>setMode("court")}/>
            <span><strong>指定场地，任意时段</strong><small>选定场地后，监控所选日期的全部可预约时段</small></span>
          </label>
          <p>预约数量以大厅的「每天约到一场后停止」开关为准。关闭后可预约多个时段。</p>
        </fieldset>}
        {!anyCourt && <label><span>具体场地</span>
          <select aria-label="具体场地" value={area} disabled={disabled || !inCampus || !areas.length}
            onChange={event=>setArea(event.target.value)}>
            <option value="" disabled>选择具体场地</option>
            {areas.map(row=><option key={row.area_id} value={text(row.area_id)} disabled={row.has_free_slots!==true}>
              {row.name}{row.has_free_slots===true ? "" : " · 暂无免费场次"}
            </option>)}
          </select>
        </label>}
      </div>
      <div className="sports-actions">
        <button className="sports-refresh" disabled={disabled} onClick={()=>request("catalog_home")}>
          <RefreshCw size={14} className={loading ? "spin" : ""}/>{loading ? "读取目录中" : "刷新目录"}
        </button>
        <button className="primary sports-apply" disabled={disabled || !canApply}
          onClick={async()=>{
            const result=await request("catalog_apply",{area_id:anyCourt ? "" : area,
              ...(badminton ? {badminton_mode:mode} : {})});
            if (result && !result.error) {setArea("");setOpen(false);}
          }}>{badminton ? "应用预约范围" : "使用此场地"}<ArrowRight size={15}/></button>
      </div>
      {(message || catalog.error) && <p className="sports-error" role="alert">{message || catalog.error}</p>}
      {!loading && categories.length>0 && catalog.category_id && !stadiums.length &&
        <p className="sports-help" role="status">学校暂未返回该运动的可选场馆。</p>}
    </div>
  </details>;
}
