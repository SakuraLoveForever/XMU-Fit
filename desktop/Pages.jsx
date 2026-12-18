import React, { useEffect, useRef, useState } from "react";
import {
  CalendarClock,
  ArrowRight,
  RefreshCw,
  CalendarDays,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock3,
  Settings2,
  Bell,
  ShieldCheck,
  Monitor,
  SlidersHorizontal,
  BarChart3,
  Inbox,
  Save,
  Eye,
  EyeOff,
} from "lucide-react";
import "./pages.css";
import SlotRules from "./SlotRules";
import {RuleDayPicker, ExceptionPicker, RuleTimePicker} from "./PlanPickers";
import Insights from "./Insights";

const EVENTS = {
  login_expired: "登录失效",
  result_unknown: "预约结果未知",
  booking_failed: "预约未成功",
  missed_plan: "错过预约计划",
  task_stopped: "任务停止",
  network_down: "学校网络异常",
  network_recovered: "学校网络恢复",
};
function useDraft(source = {}) {
  const [value, setValue] = useState(source),
    [dirty, setDirty] = useState(false);
  const serialized = JSON.stringify(source);
  useEffect(() => {
    if (!dirty) setValue(JSON.parse(serialized));
  }, [serialized, dirty]);
  return [
    value,
    (key, val) => {
      setDirty(true);
      setValue((x) => ({ ...x, [key]: val }));
    },
    () => setDirty(false),
    dirty,
  ];
}
function Field({ label, help, children }) {
  return (
    <label className="p-field">
      <span>{label}</span>
      {children}
      {help && <small>{help}</small>}
    </label>
  );
}
function Toggle({ label, help, checked, onChange, disabled }) {
  return (
    <label className="p-toggle">
      <span>
        <strong>{label}</strong>
        {help && <small>{help}</small>}
      </span>
      <input
        type="checkbox"
        role="switch"
        checked={!!checked}
        onChange={(e) => onChange(e.target.checked)}
        disabled={disabled}
      />
    </label>
  );
}
function Card({
  title,
  subtitle,
  icon: Icon = Settings2,
  children,
  className = "",
}) {
  return (
    <section className={`p-card ${className}`}>
      <div className="p-card-heading">
        <span className="p-icon">
          <Icon size={19} />
        </span>
        <div>
          <h2>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
      </div>
      {children}
    </section>
  );
}
function Empty({ title, children, icon: Icon = Inbox }) {
  return (
    <div className="p-empty">
      <span>
        <Icon size={29} strokeWidth={1.4} />
      </span>
      <h3>{title}</h3>
      <p>{children}</p>
    </div>
  );
}
function Actions({ children }) {
  return <div className="p-actions">{children}</div>;
}

function Plan({ s, run, busy }) {
  const p = s.plan || {},
    [v, set, reset, dirty] = useDraft(
      Object.fromEntries(
        [
          "mode",
          "once",
          "open_time",
          "weekdays",
          "offset",
          "window",
          "preflight",
          "exceptions",
        ].map((k) => [k, p[k] ?? ""]),
      ),
    );
  const [r, rule] = useDraft({
    rule_day: "1",
    rule_times: (p.day_rules?.["1"]?.times || []).join(","),
    rule_priority: p.day_rules?.["1"]?.priority || "latest",
    rule_rest: !!p.day_rules?.["1"]?.rest,
  });
  function selectRuleDay(day) {
    if (day === r.rule_day) return;
    const saved = p.day_rules?.[day];
    rule("rule_day", day);
    rule("rule_times", (saved?.times || []).join(","));
    rule("rule_priority", saved?.priority || "latest");
    rule("rule_rest", !!saved?.rest);
  }
  const ruleHasException = String(v.exceptions || "").split(",").some(row => row.split("=")[0] === r.rule_day);
  const canSaveRule = !!r.rule_day && !ruleHasException && (r.rule_rest || !!r.rule_times);
  const field = (key, label, type = "text", help) => (
    <Field label={label} help={help}>
      <input
        type={type}
        value={v[key] ?? ""}
        onChange={(e) => set(key, e.target.value)}
        required={key !== "exceptions"}
      />
    </Field>
  );
  const commit = async (action) => {
    if ((await run(action, { values: v })) && action === "plan_save") reset();
  };
  return (
    <div className="p-stack">
      <div className="p-banner">
        <span className="p-icon">
          <CalendarClock size={22} />
        </span>
        <div>
          <strong>把时间留给训练</strong>
          <p>按你的节奏安排预约。所有计划使用北京时间，程序运行期间执行。</p>
        </div>
        <span className={`p-pill ${p.enabled ? "green" : ""}`}>
          {p.enabled ? "计划已启用" : "计划未启用"}
        </span>
      </div>
      <Card
        title="预约时间"
        subtitle="选择一次执行，或建立每周规律"
        icon={CalendarClock}
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            commit("plan_save");
          }}
        >
          <div className="p-choice" role="group" aria-label="计划类型">
            {[
              ["once", "一次定时", "为下一次训练提前安排"],
              ["weekly", "每周重复", "建立属于你的训练节奏"],
            ].map(([key, title, sub]) => (
              <button
                type="button"
                key={key}
                className={v.mode === key ? "selected" : ""}
                onClick={() => set("mode", key)}
                aria-pressed={v.mode === key}
              >
                <CalendarDays size={21} />
                <span>
                  <strong>{title}</strong>
                  <small>{sub}</small>
                </span>
                {v.mode === key && <Check size={17} />}
              </button>
            ))}
          </div>
          <div className="p-form-grid">
            {v.mode === "once"
              ? field("once", "开始预约时间", "datetime-local")
              : field("open_time", "每周开始预约时间", "time")}
            <Field label="入场日期">
              <select
                value={v.offset ?? "0"}
                onChange={(e) => set("offset", e.target.value)}
              >
                <option value="0">操作当天入场</option>
                <option value="1">操作次日入场</option>
              </select>
            </Field>
            {v.mode === "weekly" && (
              <Field label="入场星期">
                <div className="p-weekdays" role="group" aria-label="入场星期">
                  {["一", "二", "三", "四", "五", "六", "日"].map(
                    (label, i) => {
                      const n = String(i + 1),
                        days = String(v.weekdays || "")
                          .split(",")
                          .map((x) => x.trim()),
                        checked = days.includes(n);
                      return (
                        <button
                          type="button"
                          key={n}
                          className={checked ? "selected" : ""}
                          aria-pressed={checked}
                          aria-label={"星期" + label}
                          onClick={() =>
                            set(
                              "weekdays",
                              (checked
                                ? days.filter((x) => x !== n)
                                : [...days, n]
                              )
                                .filter(Boolean)
                                .sort()
                                .join(","),
                            )
                          }
                        >
                          {label}
                        </button>
                      );
                    },
                  )}
                </div>
              </Field>
            )}
            {field(
              "window",
              "允许晚启动窗口（分钟）",
              "number",
              "0–120，错过窗口后不补交",
            )}
            {field(
              "preflight",
              "提前检查登录（分钟）",
              "number",
              "0–120，在正式执行前检查会话",
            )}
          </div>
          <ExceptionPicker value={v.exceptions} onChange={value=>set("exceptions",value)}
            disabled={busy} blockedDates={Object.keys(p.day_rules || {}).filter(day=>day.includes("-"))}/>
          <p className="p-note">
            每天运动 07:00 开放预约。计划按这里设置的北京时间独立执行。
          </p>
          <Actions>
            <button className="primary" disabled={busy} type="submit">
              <Save size={16} />
              保存并启用{dirty ? " · 未保存" : ""}
            </button>
            <button
              disabled={busy}
              type="button"
              onClick={() => commit("plan_preview")}
            >
              预览七天
            </button>
            <button
              disabled={busy || !p.enabled}
              type="button"
              onClick={() => run("plan_disable")}
            >
              关闭计划
            </button>
          </Actions>
        </form>
        <p className="p-status" role="status">
          {p.status}
        </p>
      </Card>
      <Card
        title="未来七天"
        subtitle="操作时间与实际入场日分别展示"
        icon={CalendarDays}
      >
        {p.preview ? (
          <pre className="p-report">
            {p.preview
              .replaceAll("latest", "较晚优先")
              .replaceAll("earliest", "较早优先")}
          </pre>
        ) : (
          <Empty title="等待预览" icon={CalendarDays}>
            设置预约时间后，点击「预览七天」。
          </Empty>
        )}
      </Card>
      <Card
        title="独立时段规则"
        subtitle="日期规则优先于星期规则，休息日不执行预约"
        icon={SlidersHorizontal}
      >
        <div className="p-form-grid">
          <RuleDayPicker value={r.rule_day} onChange={selectRuleDay} disabled={busy}/>
          <Field label="时段优先级">
            <select
              value={r.rule_priority}
              disabled={busy}
              onChange={(e) => rule("rule_priority", e.target.value)}
            >
              <option value="latest">较晚优先</option>
              <option value="earliest">较早优先</option>
            </select>
          </Field>
        </div>
        <RuleTimePicker value={r.rule_times} onChange={value=>rule("rule_times",value)}
          slots={s.slots || []} disabled={busy} rest={r.rule_rest}/>
        {ruleHasException && <p className="p-note" role="status">
          此日期已有启用或休息例外。请先移除并保存上方的日期例外，再保存具体时段规则。
        </p>}
        <Toggle
          label="该日休息"
          checked={r.rule_rest}
          disabled={busy}
          onChange={(x) => rule("rule_rest", x)}
        />
        <Actions>
          <button
            disabled={busy || !canSaveRule}
            type="button"
            onClick={() => canSaveRule && run("day_rule", { values: r })}
          >
            保存该日规则
          </button>
          <button disabled={busy} onClick={() => run("plan_restore")}>
            核对并恢复中断任务
          </button>
        </Actions>
        <p className="p-note">
          手动停止、已过期或账号不一致的任务不会自动恢复。
        </p>
      </Card>
    </div>
  );
}

function Orders({ s, run, busy }) {
  const o = s.orders || {},
    records = o.records || [],
    [detail, setDetail] = useState(null);
  useEffect(() => setDetail(null), [JSON.stringify(records)]);
  useEffect(() => {
    if (s.has_session && !s.offline && !s.verify && !s.cancelling && !o.loading)
      run("orders_open");
  }, [s.has_session]);
  return (
    <div className="p-stack">
      <div className="p-toolbar">
        <div className="p-segment" role="group" aria-label="预约记录筛选">
          {["有效预约", "历史预约", "全部记录"].map((kind) => (
            <button
              key={kind}
              disabled={busy}
              className={(o.kind || "有效预约") === kind ? "selected" : ""}
              aria-pressed={(o.kind || "有效预约") === kind}
              onClick={() => run("orders_filter", { kind })}
            >
              {kind}
            </button>
          ))}
        </div>
        <button disabled={busy || s.cancelling} onClick={() => run("orders_refresh")}>
          <RefreshCw size={15} />
          {o.loading ? "重新同步" : "刷新官方记录"}
        </button>
      </div>
      <p className="p-status" role="status">
        {o.cancel_message && <strong>{o.cancel_message}　</strong>}
        {o.status || "优先显示上次查询记录，新增和状态变化的预约会自动补全。"}
      </p>
      <div className="p-card p-orders">
        {!records.length ? (
          <Empty title={o.loading ? "正在同步官方预约…" : "当前没有可显示的预约"} icon={CalendarDays}>
            {o.loading ? "有效预约将优先显示，可返回大厅继续操作。" : "刷新官方记录后，在这里查看训练安排与预约状态。"}
          </Empty>
        ) : (
          records.map((r, i) => (
            <article className="p-order" key={i}>
              <div className="p-date-tile">
                <span>{String(r.date || "").slice(0, 7)}</span>
                <strong>{String(r.date || "").slice(8) || "—"}</strong>
                <small>{r.week}</small>
              </div>
              <div className="p-order-body">
                <div className="p-order-top">
                  <h3>{r.venue || "健身房"}</h3>
                  <span className="p-pill">{r.status}</span>
                </div>
                <p>
                  <Clock3 size={15} />
                  {r.time}
                  <span className="p-dot">·</span>
                  {r.campus}
                </p>
                <button
                  className="p-link"
                  aria-expanded={detail === i}
                  onClick={() => setDetail(detail === i ? null : i)}
                >
                  预约详情 {detail === i ? "收起" : "查看"}
                  <ArrowRight size={14} />
                </button>
                {r.cancel_key && (
                  <button className="p-danger cancel-order"
                    disabled={busy || s.monitoring || s.busy || s.submitting || s.login_pending}
                    aria-label={"取消预约 "+r.date+" "+r.time+" "+r.venue}
                    onClick={()=>run("order_cancel",{key:r.cancel_key})}>
                    取消预约
                  </button>
                )}
                {r.cancel_key && (s.monitoring || s.busy) &&
                  <p>请先停止自动预约并等待在途请求完成。</p>}
                {detail === i && (
                  <div className="p-details">
                    {r.details}
                    <p>{r.cancel_key ? "仅支持取消免费有效预约，取消后名额将释放。改签请使用官方小程序。" : "取消前需同步有效的官方订单，改签请使用官方小程序。"}</p>
                  </div>
                )}
              </div>
            </article>
          ))
        )}
      </div>
      <div className="p-pagination">
        <button
          aria-label="上一页"
          disabled={busy || (o.page || 1) <= 1}
          onClick={() => run("orders_page", { amount: -1 })}
        >
          <ChevronLeft size={17} />
        </button>
        <span>
          第 {o.page || 1} 页 · 共 {o.total || 0} 条
        </span>
        <button
          aria-label="下一页"
          disabled={busy || (o.page || 1) * 20 >= (o.total || 0)}
          onClick={() => run("orders_page", { amount: 1 })}
        >
          <ChevronRight size={17} />
        </button>
      </div>
      <p className="p-note">
        完整查询官方分页后才核对本地状态。结果未知时继续保留防重保护。
      </p>
    </div>
  );
}

function Statistics({ s, run, busy }) {
  const st = s.stats || {},
    [days, setDays] = useState(st.days || 7),
    [retention, setRetention] = useState(String(st.retention || 30));
  return (
    <div className="p-stack">
      <div className="p-banner">
        <span className="p-icon">
          <BarChart3 size={23} />
        </span>
        <div>
          <strong>用观察了解你的训练时段</strong>
          <p>仅统计主动开启后的正常查询。采样间隔与缺口会影响可观察范围。</p>
        </div>
        <span className="p-pill">
          {s.settings?.stats_enabled ? "记录已开启" : "记录已关闭"}
        </span>
      </div>
      <Card
        title="余量观察"
        subtitle="学校确认成功才计入预约成功记录"
        icon={BarChart3}
      >
        <div className="p-toolbar">
          <div className="p-segment" role="group" aria-label="统计时间范围">
            {[7, 30].map((d) => (
              <button
                key={d}
                className={days === d ? "selected" : ""}
                aria-pressed={days === d}
                disabled={busy}
                onClick={() => {
                  setDays(d);
                  run("stats_refresh", { days: d });
                }}
              >
                近 {d} 天
              </button>
            ))}
          </div>
          <button
            disabled={busy}
            onClick={() => run("stats_refresh", { days })}
          >
            <RefreshCw size={15} />
            刷新统计
          </button>
        </div>
        {st.text && st.text !== "无样本" ? (
          <Insights text={st.text} />
        ) : (
          <Empty title="还没有观察样本" icon={BarChart3}>
            在系统设置中开启统计后，正常查询的余量变化会记录在这里。
          </Empty>
        )}
        <p className="p-note">
          无采样不表示没有空位。余量变化不能直接解释为退票。
        </p>
      </Card>
      <Card
        title="数据保留"
        subtitle="统计数据独立存储，清空不会解除预约防重"
        icon={ShieldCheck}
      >
        <div className="p-form-grid">
          <Field label="保留天数">
            <input
              type="number"
              min="1"
              max="365"
              value={retention}
              onChange={(e) => setRetention(e.target.value)}
            />
          </Field>
        </div>
        <Actions>
          <button
            disabled={busy}
            onClick={() => run("stats_retention", { days: Number(retention) })}
          >
            保存保留天数
          </button>
          <button
            className="p-danger"
            disabled={busy}
            onClick={() => run("stats_clear")}
          >
            清空统计数据
          </button>
        </Actions>
      </Card>
    </div>
  );
}

function PolicySettings({ settings, run, busy, active, slots, times }) {
  const keys = [
    "prewarm",
    "stats_enabled",
    "continuous",
    "tomorrow_first",
    "shared_times",
    "auto_resume",
    "ordered",
    "cutoff",
    "activated",
  ];
  const [v, set, reset, dirty] = useDraft(
    Object.fromEntries(
      keys.map((k) => [
        k,
        settings[k] ??
          (["ordered", "activated"].includes(k)
            ? ""
            : k === "cutoff"
              ? "0"
              : false),
      ]),
    ),
  );
  return (
    <Card
      title="预约策略"
      subtitle="只会预约大厅中明确勾选的免费时段"
      icon={SlidersHorizontal}
    >
      <Toggle
        label="提前加载验证码模型"
        help="使用本地 OCR，缩短首次提交的准备时间"
        checked={v.prewarm}
        onChange={(x) => set("prewarm", x)}
      />
      <Toggle
        label="记录余量统计"
        help="复用正常查询，不为统计增加查询频率"
        checked={v.stats_enabled}
        onChange={(x) => set("stats_enabled", x)}
      />
      <Toggle
        label="跨午夜持续监控"
        help="开启后滚动今天与明天，默认固定任务日期"
        checked={v.continuous}
        disabled={active}
        onChange={(x) => set("continuous", x)}
      />
      <Toggle
        label="优先预约明日"
        checked={v.tomorrow_first}
        disabled={active}
        onChange={(x) => set("tomorrow_first", x)}
      />
      <Toggle
        label="两日共用时段与排序"
        checked={v.shared_times}
        disabled={active}
        onChange={(x) => set("shared_times", x)}
      />
      <Toggle
        label="重启后复核并恢复任务"
        help="恢复前检查账号、期限与手动停止状态"
        checked={v.auto_resume}
        onChange={(x) => set("auto_resume", x)}
      />
      <div className="p-divider" />
      <SlotRules v={v} set={set} disabled={active || busy} slots={slots} times={times} />
      <Actions>
        <button
          className="primary"
          disabled={busy || active}
          onClick={async () => {
            if (await run("settings_save", { values: v })) reset();
          }}
        >
          <Save size={16} />
          保存策略{dirty ? " · 未保存" : ""}
        </button>
      </Actions>
      {settings.policy_status && (
        <p className="p-status" role="status">
          {settings.policy_status}
        </p>
      )}
      {active && <p className="p-note">请停止当前任务后修改目标与时段策略。</p>}
    </Card>
  );
}

function SecretInput({ field, label, configured, value, onChange, run, busy, resetKey, placeholder }) {
  const [shown, setShown] = useState(false), [revealed, setRevealed] = useState(null),
    [loading, setLoading] = useState(false);
  const sequence = useRef(0), alive = useRef(true), shownRef = useRef(false);
  shownRef.current = shown;
  function conceal() {
    sequence.current++;
    setShown(false);
    setRevealed(null);
    setLoading(false);
  }
  useEffect(() => {
    alive.current = true;
    return () => {alive.current = false; sequence.current++;};
  }, []);
  useEffect(() => {conceal();}, [resetKey, configured]);
  useEffect(() => {
    const hide = () => {if (shownRef.current) conceal();};
    const visibility = () => {if (document.hidden) hide();};
    window.addEventListener("blur", hide);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      window.removeEventListener("blur", hide);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, []);
  useEffect(() => {
    if (!shown) return;
    const timer = setTimeout(conceal, 30000);
    return () => clearTimeout(timer);
  }, [shown]);
  const stored = configured && !value;
  async function toggle() {
    if (shown) {conceal(); return;}
    if (!stored) {setShown(true); return;}
    const request = ++sequence.current;
    setLoading(true);
    try {
      const result = await run("secret_reveal", { field });
      for (let attempt = 0; attempt < 6 && !document.hasFocus(); attempt++) {
        if (!alive.current || request !== sequence.current || document.hidden) return;
        await new Promise(resolve => setTimeout(resolve, 50));
      }
      if (!alive.current || request !== sequence.current) return;
      if (result && typeof result.value === "string" && result.value && !document.hidden && document.hasFocus()) {
        setRevealed(result.value);
        setShown(true);
      }
    } finally {
      if (alive.current && request === sequence.current) setLoading(false);
    }
  }
  return <span className="p-secret" data-secret-field={field}>
    <input type={shown ? "text" : "password"} aria-label={label}
      autoComplete="off" autoCapitalize="none" spellCheck={false}
      readOnly={revealed !== null} disabled={busy && !loading}
      value={revealed !== null ? revealed : value}
      onChange={event => onChange(event.target.value)}
      placeholder={configured ? "●●●●●●●●●●●●●●●●●●●●" : placeholder}
    />
    <button type="button" className="p-secret-eye" disabled={loading || (busy && !shown)}
      aria-label={loading ? `正在读取${label}` : `${shown ? "隐藏" : "显示"}${label}`}
      aria-pressed={shown} title={shown ? "隐藏密钥" : "显示密钥"}
      onClick={toggle}>
      {shown ? <EyeOff size={17} /> : <Eye size={17} />}
    </button>
  </span>;
}

function Notifications({ settings, run, busy, visible, systemName }) {
  const [v, set, reset] = useDraft(settings.channels || {}),
    [token, setToken] = useState(""),
    [hook, setHook] = useState(""),
    [secret, setSecret] = useState("");
  const [secretReset, setSecretReset] = useState(0);
  const [fs, setFs, resetFs] = useDraft({
    notifications: !!settings.notifications,
  });
  const feishu = fs.notifications,
    setFeishu = (x) => setFs("notifications", x);
  const nested = (name, key, channel, value) =>
    set(name, { ...v[name], [key]: { ...v[name]?.[key], [channel]: value } });
  return (
    <div className="p-stack">
      <Card
        title="飞书机器人"
        subtitle="凭据只在本机填写，加密保存，留空保留现有值"
        icon={Bell}
      >
        <Toggle label="启用飞书渠道" checked={feishu} onChange={setFeishu} />
        <Field label="机器人 Webhook">
          <SecretInput field="hook" label="机器人 Webhook" configured={settings.hook_configured}
            value={hook} onChange={setHook} run={run} busy={busy} resetKey={`${secretReset}:${visible}`}
            placeholder="填写机器人地址" />
        </Field>
        <Field label="签名密钥（可选）">
          <SecretInput field="secret" label="签名密钥" configured={settings.secret_configured}
            value={secret} onChange={setSecret} run={run} busy={busy} resetKey={`${secretReset}:${visible}`}
            placeholder="填写签名密钥（可选）" />
        </Field>
        <Actions>
          <button
            className="primary"
            disabled={busy}
            onClick={async () => {
              if (
                await run("settings_save", {
                  values: { notifications: feishu, hook, secret },
                })
              ) {
                setHook("");
                setSecret("");
                setSecretReset(x => x + 1);
                resetFs();
              }
            }}
          >
            保存飞书配置
          </button>
          <button
            disabled={busy}
            onClick={async () => {
              if (await run("settings_save", {
                values: { clear_hook: true, clear_secret: true, notifications: false },
              })) {
                setHook(""); setSecret(""); setSecretReset(x => x + 1);
              }
            }}
          >
            清除飞书凭据
          </button>
        </Actions>
        <NoticeActions systemName={systemName} channel="feishu" run={run} busy={busy} />
      </Card>
      <Card
        title="微信与系统通知"
        subtitle="渠道独立开关，通知失败不会阻塞预约"
        icon={Bell}
      >
        <Toggle
          label="PushPlus 微信通知"
          checked={v.pushplus}
          onChange={(x) => set("pushplus", x)}
        />
        <Toggle
          label={`${systemName} 系统通知`}
          checked={v.windows}
          onChange={(x) => set("windows", x)}
        />
        <Toggle
          label="系统通知提示音"
          checked={v.sound}
          onChange={(x) => set("sound", x)}
        />
        <Field
          label="PushPlus Token"
          help="首次使用需在 PushPlus 完成关注并获取 Token"
        >
          <SecretInput field="token" label="PushPlus Token" configured={settings.channels?.token_configured}
            value={token} onChange={setToken} run={run} busy={busy} resetKey={`${secretReset}:${visible}`}
            placeholder="填写 Token" />
        </Field>
        <div className="p-matrix" role="group" aria-label="通知类型">
          <div className="p-matrix-head">
            <span>通知内容</span>
            <span>微信</span>
            <span>{systemName}</span>
          </div>
          {Object.entries({
            booking_success: "预约成功",
            events: "异常事件",
            fitness_reminder: "健身前提醒",
          }).map(([key, label]) => (
            <div key={key}>
              <span>{label}</span>
              {["pushplus", "windows"].map((c) => (
                <input
                  key={c}
                  type="checkbox"
                  aria-label={`${label} ${c === "pushplus" ? "微信" : systemName}`}
                  checked={!!v.categories?.[key]?.[c]}
                  onChange={(e) =>
                    nested("categories", key, c, e.target.checked)
                  }
                />
              ))}
            </div>
          ))}
        </div>
        <details className="p-disclosure">
          <summary>选择异常事件</summary>
          <div className="p-matrix">
            <div className="p-matrix-head">
              <span>异常事件</span>
              <span>微信</span>
              <span>{systemName}</span>
            </div>
            {Object.entries(EVENTS).map(([key, label]) => (
              <div key={key}>
                <span>{label}</span>
                {["pushplus", "windows"].map((c) => (
                  <input
                    key={c}
                    type="checkbox"
                    aria-label={`${label} ${c === "pushplus" ? "微信" : systemName}`}
                    checked={!!v.events?.[key]?.[c]}
                    onChange={(e) => nested("events", key, c, e.target.checked)}
                  />
                ))}
              </div>
            ))}
          </div>
        </details>
        <Actions>
          <button
            className="primary"
            disabled={busy}
            onClick={async () => {
              if (
                await run("channels_save", {
                  values: {
                    pushplus: !!v.pushplus,
                    windows: !!v.windows,
                    sound: !!v.sound,
                    token,
                    categories: v.categories,
                    events: v.events,
                  },
                })
              ) {
                setToken("");
                setSecretReset(x => x + 1);
                reset();
              }
            }}
          >
            保存渠道配置
          </button>
          <button
            disabled={busy}
            onClick={async () => {
              if (await run("channels_clear_token")) {setToken(""); setSecretReset(x => x + 1);}
            }}
          >
            清除 Token 并停用微信
          </button>
        </Actions>
        <p className="p-status">
          {v.status?.pushplus} {v.status?.windows}
        </p>
        <NoticeActions systemName={systemName} channel="pushplus" run={run} busy={busy} />
        <NoticeActions systemName={systemName} channel="windows" run={run} busy={busy} />
        <p className="p-note">
          平台或系统接收不等于手机送达或已读。未知送达不会自动重发。
        </p>
      </Card>
      {settings.events && (
        <EventSettings source={settings.events} run={run} busy={busy} />
      )}
    </div>
  );
}
function NoticeActions({ channel, run, busy, systemName }) {
  return (
    <div className="p-notice-actions">
      <span>
        {{ feishu: "飞书", pushplus: "微信", windows: systemName }[channel]}
      </span>
      <button
        disabled={busy}
        onClick={() => run("notification_test", { channel })}
      >
        发送测试
      </button>
      <button
        disabled={busy}
        onClick={() => run("notification_retry", { channel })}
      >
        手动重试
      </button>
      <button
        disabled={busy}
        onClick={() => run("notification_clear", { channel })}
      >
        清除待发
      </button>
    </div>
  );
}
function EventSettings({ source, run, busy }) {
  const [v, set, reset] = useDraft(source);
  return (
    <Card
      title="飞书异常提醒"
      subtitle="每账号、目标日期和事件最多一条"
      icon={Bell}
    >
      {Object.entries(EVENTS).map(([k, label]) => (
        <Toggle
          key={k}
          label={label}
          checked={v[k]}
          onChange={(x) => set(k, x)}
        />
      ))}
      <Actions>
        <button
          disabled={busy}
          onClick={async () => {
            if (await run("events_save", { values: v })) reset();
          }}
        >
          保存异常开关
        </button>
      </Actions>
    </Card>
  );
}
function Reminders({ source, run, busy, systemName }) {
  const [v, set, reset] = useDraft(source || {});
  return (
    <Card
      title="健身前提醒"
      subtitle="发送前核对官方预约，跨重启保留防重"
      icon={Clock3}
    >
      <Toggle
        label="启用健身提醒"
        checked={v.enabled}
        onChange={(x) => set("enabled", x)}
      />
      <Field label="提前提醒（分钟）" help="1–1440 分钟">
        <input
          type="number"
          min="1"
          max="1440"
          value={v.minutes ?? 30}
          onChange={(e) => set("minutes", e.target.value)}
        />
      </Field>
      {Object.entries({
        desktop: "程序内提示",
        feishu: "飞书机器人",
        wechat: "PushPlus 微信",
        system: `${systemName} 系统通知`,
      }).map(([key, label]) => (
        <Toggle
          key={key}
          label={label}
          checked={v[key]}
          onChange={(x) => set(key, x)}
        />
      ))}
      <Actions>
        <button
          className="primary"
          disabled={busy}
          onClick={async () => {
            if (
              await run("reminders_save", {
                values: Object.fromEntries(
                  [
                    "enabled",
                    "minutes",
                    "desktop",
                    "feishu",
                    "wechat",
                    "system",
                  ].map((k) => [k, v[k]]),
                ),
              })
            )
              reset();
          }}
        >
          保存提醒设置
        </button>
      </Actions>
      <p className="p-status">{v.status}</p>
      <p className="p-note">程序真实退出后不再执行计划或发送提醒。</p>
    </Card>
  );
}
function Account({ settings, runtime, run, busy }) {
  const [id, setId, resetId] = useDraft(settings.identity || {}),
    [account, setAccount] = useState(""),
    [rt, setRt, resetRt] = useDraft({
      ...runtime,
      auto_book_on_launch: runtime?.auto_book_on_launch ?? true,
    });
  return (
    <div className="p-stack">
      <Card
        title="学校会话"
        subtitle="扫码确认或在官方认证窗口完成登录后，助手会自动验证并刷新场次。"
        icon={ShieldCheck}
      >
        <p className="p-session">
          <ShieldCheck size={19} />
          {settings.identity?.status || "请检查登录状态"}
        </p>
        <Actions>
          <button
            className="primary"
            disabled={busy}
            onClick={() => run("login")}
          >
            扫码登录 / 更新
          </button>
          <button disabled={busy} onClick={() => run("validate_login")}>
            验证登录
          </button>
          <button disabled={busy} onClick={() => run("identity_clear")}>
            清除授权 / 切换账号
          </button>
          <button disabled={busy} onClick={() => run("identity_official")}>
            官方认证页面
          </button>
          <button disabled={busy} onClick={() => run("diagnostics")}>
            学校连接诊断
          </button>
        </Actions>
        <p className="p-note">
          请在助手打开的学校认证窗口完成密码或动态码认证。助手不保存密码。
        </p>
        <div className="p-divider" />
        <Field label="账号备注" help="仅保存于本机，留空沿用现有备注">
          <input
            autoComplete="off"
            value={account}
            onChange={(e) => setAccount(e.target.value)}
            placeholder="输入备注"
          />
        </Field>
        <Toggle
          label="记住账号"
          checked={id.remember_account}
          onChange={(x) => setId("remember_account", x)}
        />
        <Toggle
          label="允许已签发会话续期"
          help="仅在已有原签名参数时尝试续期。不保存密码，网络失败时保留已有授权。"
          checked={id.auto_login}
          onChange={(x) => setId("auto_login", x)}
        />
        <Actions>
          <button
            disabled={busy}
            onClick={async () => {
              if (
                await run("identity_save", {
                  values: {
                    ...(account ? { account } : {}),
                    remember_account: !!id.remember_account,
                    auto_login: !!id.auto_login,
                  },
                })
              ) {
                setAccount("");
                resetId();
              }
            }}
          >
            保存账号偏好
          </button>
        </Actions>
      </Card>
      <Card
        title={`${runtime?.platform === "darwin" ? "macOS" : "Windows"} 后台运行`}
        subtitle="由你决定关闭窗口与后台任务的行为"
        icon={Monitor}
      >
        {Object.entries({
          auto_book_on_launch: [
            "启动时自动开始预约",
            "默认开启，按已保存的日期模式与时段启动。已有计划或恢复任务优先。",
          ],
          close_to_tray: [
            runtime?.platform === "darwin" ? "关闭窗口时收至菜单栏" : "关闭窗口时收至托盘",
            runtime?.platform === "darwin" ? "任务继续运行，可从顶部 FIT 菜单恢复窗口" : "任务继续运行，可从托盘恢复窗口",
          ],
          startup: [`登录 ${runtime?.platform === "darwin" ? "macOS" : "Windows"} 后启动`, runtime?.platform === "darwin" ? "仅修改当前用户的登录启动项" : "仅修改当前用户的开机启动项"],
          minimized: [runtime?.platform === "darwin" ? "启动后收至菜单栏" : "启动后最小化至托盘", "默认关闭"],
          prevent_sleep: ["活动任务期间防止系统休眠", "允许显示器自动熄灭"],
        }).map(([key, [label, help]]) => (
          <Toggle
            key={key}
            label={label}
            help={help}
            checked={rt[key]}
            onChange={(x) => setRt(key, x)}
          />
        ))}
        <Actions>
          <button
            className="primary"
            disabled={busy}
            onClick={async () => {
              if (
                await run("runtime_save", {
                  values: Object.fromEntries(
                    [
                      "auto_book_on_launch",
                      "close_to_tray",
                      "startup",
                      "minimized",
                      "prevent_sleep",
                    ].map((k) => [k, !!rt[k]]),
                  ),
                })
              )
                resetRt();
            }}
          >
            保存后台选项
          </button>
        </Actions>
        <p className="p-status">{rt.status}</p>
      </Card>
      <Card title="软件更新" subtitle={`当前版本 ${settings.version || "开发版"}`} icon={Monitor}>
        <Actions>
          <button disabled={busy || settings.update?.checking} onClick={() => run("update_check")}>
            {settings.update?.checking ? "正在查询…" : "检查更新"}
          </button>
          {settings.update?.available && <button disabled={busy} onClick={() => run("update_download")}>
            在浏览器下载 v{settings.update.available}
          </button>}
        </Actions>
        <p className="p-status">{settings.update?.message || "仅点击时连接 GitHub，不会自动替换正在运行的程序。"}</p>
      </Card>
    </div>
  );
}
function Settings({ s, run, busy }) {
  const [tab, setTab] = useState(s.initialTab || "policy"),
    settings = s.settings || {},
    systemName = s.runtime?.platform === "darwin" ? "macOS" : "Windows",
    currentTab =
      s.verify &&
      ["policy", "notifications", "reminders", "account"].includes(s.verifyTab)
        ? s.verifyTab
        : tab;
  return (
    <div className="p-stack">
      <nav className="p-settings-tabs" aria-label="设置分类">
        {[
          ["policy", "预约策略", SlidersHorizontal],
          ["notifications", "通知渠道", Bell],
          ["reminders", "健身提醒", Clock3],
          ["account", "账号与系统", Monitor],
        ].map(([key, label, Icon]) => (
          <button
            key={key}
            aria-current={currentTab === key ? "page" : undefined}
            className={currentTab === key ? "selected" : ""}
            onClick={() => setTab(key)}
          >
            <Icon size={16} />
            {label}
          </button>
        ))}
      </nav>
      <div hidden={currentTab !== "policy"}>
        <PolicySettings
          slots={s.slots || []}
          times={s.times || []}
          settings={settings}
          run={run}
          busy={busy}
          active={s.monitoring || s.submitting}
        />
      </div>
      <div hidden={currentTab !== "notifications"}>
        <Notifications systemName={systemName} settings={settings} run={run} busy={busy} visible={currentTab === "notifications"} />
      </div>
      <div hidden={currentTab !== "reminders"}>
        <Reminders systemName={systemName} source={settings.reminders} run={run} busy={busy} />
      </div>
      <div hidden={currentTab !== "account"}>
        <Account
          settings={settings}
          runtime={{ ...s.runtime?.settings, status: s.runtime?.status, platform: s.runtime?.platform }}
          run={run}
          busy={busy}
        />
      </div>
    </div>
  );
}

export default function Pages({ page, s = {}, send }) {
  const [pending, setPending] = useState(false),
    [message, setMessage] = useState("");
  async function run(action, extra = {}) {
    if (pending) return false;
    setPending(true);
    setMessage("");
    try {
      const result = await send(action, extra);
      if (result?.error) {
        setMessage(result.error);
        return false;
      }
      if (action === "secret_reveal") return result || false;
      setMessage("操作已处理，请查看当前状态。");
      return true;
    } catch {
      setMessage("操作未完成，请检查本机服务状态后重试。");
      return false;
    } finally {
      setPending(false);
    }
  }
  const props = { s, run, busy: pending };
  return (
    <div className="p-pages">
      {page === "plan" ? (
        <Plan {...props} />
      ) : page === "orders" ? (
        <Orders {...props} />
      ) : page === "stats" ? (
        <Statistics {...props} />
      ) : (
        <Settings {...props} />
      )}
      <div
        className={`p-feedback ${message || pending ? "show" : ""}`}
        role="status"
        aria-live="polite"
      >
        {pending ? "正在处理…" : message}
      </div>
    </div>
  );
}
