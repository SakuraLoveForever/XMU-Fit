// Zero-account in-browser mock controller for the live UI/UX interactive demo.
// Tree-shaken completely out of desktop & local-web production bundles.

function isoDay(offset = 0) {
  const d = new Date(Date.now() + 8 * 3600000 + offset * 86400000);
  return d.toISOString().slice(0, 10);
}

function weekLabel(day) {
  const wd = new Date(day + "T12:00:00").getDay();
  return "周" + "日一二三四五六"[wd];
}

function buildSlots(presetId, dates, locks) {
  const gymTimes = [
    ["10:30-12:00", 0, 30, "closed", "已满"],
    ["12:00-13:30", 8, 30, "available", "余 8 位"],
    ["13:30-15:00", 0, 30, "course", "教学占用"],
    ["15:00-16:30", 14, 30, "available", "余 14 位"],
    ["16:30-18:00", 3, 30, "available", "余 3 位"],
    ["18:00-19:30", 0, 30, "closed", "已满"],
    ["19:30-21:00", 5, 30, "available", "余 5 位"],
  ];
  const courtTimes = [
    ["12:00-13:00", 0, 8, "course", "教学占用"],
    ["13:00-14:00", 4, 8, "available", "余 4 位"],
    ["14:00-15:00", 2, 8, "available", "余 2 位"],
    ["15:00-16:00", 0, 8, "closed", "已满"],
    ["16:00-17:00", 0, 8, "course", "教学占用"],
    ["17:00-18:00", 1, 8, "available", "余 1 位"],
    ["18:00-19:00", 0, 8, "closed", "已满"],
    ["19:00-20:00", 3, 8, "available", "余 3 位"],
    ["20:00-21:00", 0, 8, "closed", "已满"],
  ];
  const base = presetId === "gym" ? gymTimes : courtTimes;
  const area = presetId === "gym" ? "爱秋体育馆健身房" : presetId === "badminton" ? "任意场地" : "5号场";
  const out = [];
  dates.forEach((day, di) => {
    base.forEach(([time, rem, max, occ, lbl], idx) => {
      const r = di === 0 && idx < 2 ? 0 : di === 1 && rem > 0 ? Math.min(max, rem + 2) : rem;
      const o = di === 0 && idx < 2 ? "closed" : occ;
      const label = r > 0 ? `余 ${r} 位` : o === "course" ? "教学占用" : "已满";
      out.push({
        date: day,
        time,
        remaining: r,
        selected: max - r,
        max_count: max,
        occupation: o,
        label,
        area_name: area,
        paid: false,
        locked: locks[day]?.[time] || "",
      });
    });
  });
  return out;
}

const PRESETS = [
  {
    id: "gym",
    title: "翔安校区健身房",
    sport: "健身房",
    detail: "翔安 · 翔安校区健身房 · 爱秋体育馆健身房",
    times: ["18:00-19:30", "19:30-21:00"],
    priority: "latest",
    daily_limit: true,
    summary: "18:00-19:30、19:30-21:00 · 晚场优先",
    court: {
      category_id: "1",
      stadium_id: "16",
      venue_id: "14",
      area_id: "67",
      name: "爱秋体育馆健身房",
      campus: "翔安",
      project_name: "健身房",
      stadium_name: "翔安校区健身房",
    },
  },
  {
    id: "badminton",
    title: "翔安校区羽毛球场",
    sport: "羽毛球",
    detail: "翔安 · 翔安校区羽毛球场 · 任意场地",
    times: ["13:00-14:00", "19:00-20:00"],
    priority: "latest",
    daily_limit: true,
    summary: "13:00-14:00、19:00-20:00 · 晚场优先",
    court: {
      category_id: "3",
      stadium_id: "18",
      venue_id: "21",
      area_id: "101",
      name: "任意场地",
      badminton_mode: "time",
      campus: "翔安",
      project_name: "羽毛球",
      stadium_name: "翔安校区羽毛球场",
    },
  },
  {
    id: "tennis",
    title: "翔安校区一期网球场",
    sport: "网球",
    detail: "翔安 · 翔安校区一期网球场 · 5号场",
    times: ["19:00-20:00", "20:00-21:00"],
    priority: "latest",
    daily_limit: true,
    summary: "19:00-20:00、20:00-21:00 · 晚场优先",
    court: {
      category_id: "4",
      stadium_id: "25",
      venue_id: "33",
      area_id: "205",
      name: "5号场",
      campus: "翔安",
      project_name: "网球",
      stadium_name: "翔安校区一期网球场",
    },
  },
];

const today = isoDay(0);
const tomorrow = isoDay(1);

const state = {
  presetId: "gym",
  dates: [today, tomorrow],
  date: today,
  both_days: true,
  poll_seconds: 5,
  monitor_start: "06:59",
  recent_order_limit: 5,
  priority: "latest",
  times: ["18:00-19:30", "19:30-21:00"],
  day_times: {
    [today]: { times: ["16:30-18:00", "19:30-21:00"], priority: "latest" },
    [tomorrow]: { times: ["18:00-19:30", "19:30-21:00"], priority: "latest" },
  },
  monitoring: false,
  submitting: false,
  busy: false,
  stopped: [],
  completed: [],
  status: "待启动",
  test_mode: false,
  test_minutes: 1,
  locks: { [tomorrow]: { "12:00-13:30": "success" } },
  orders_kind: "有效预约",
  orders_loading: false,
  orders_status: "有效场次 2；共 18 场，读取 2 页。官方核对完成",
  orders_cancel_message: "",
  orders_all: [
    {
      cancel_key: "demo-1",
      date: tomorrow,
      week: weekLabel(tomorrow),
      time: "12:00-13:30",
      campus: "翔安",
      venue: "翔安校区健身房 / 爱秋体育馆健身房",
      status: "有效预约",
      state: "active",
      details: `入场日期：${tomorrow}（${weekLabel(tomorrow)}）\n入场时段：12:00-13:30\n场馆场地：翔安校区健身房 · 爱秋体育馆健身房\n核对状态：有效预约（演示数据）`,
    },
    {
      cancel_key: "demo-2",
      date: tomorrow,
      week: weekLabel(tomorrow),
      time: "19:00-20:00",
      campus: "翔安",
      venue: "翔安校区羽毛球场 / 4号场地",
      status: "预约成功 · 待官方同步",
      state: "active",
      details: `入场日期：${tomorrow}（${weekLabel(tomorrow)}）\n入场时段：19:00-20:00\n场馆场地：翔安校区羽毛球场 · 4号场地\n核对状态：预约成功 · 待官方同步（演示数据）`,
    },
    {
      cancel_key: "",
      date: isoDay(-2),
      week: weekLabel(isoDay(-2)),
      time: "19:30-21:00",
      campus: "翔安",
      venue: "翔安校区健身房 / 爱秋体育馆健身房",
      status: "已核销",
      state: "ended",
      details: `入场日期：${isoDay(-2)}\n入场时段：19:30-21:00\n场馆场地：翔安校区健身房 · 爱秋体育馆健身房\n核对状态：已核销（演示数据）`,
    },
    {
      cancel_key: "",
      date: isoDay(-4),
      week: weekLabel(isoDay(-4)),
      time: "18:00-19:00",
      campus: "翔安",
      venue: "翔安校区一期网球场 / 5号场",
      status: "已取消",
      state: "cancelled",
      details: `入场日期：${isoDay(-4)}\n入场时段：18:00-19:00\n场馆场地：翔安校区一期网球场 · 5号场\n核对状态：已取消（演示数据）`,
    },
  ],
  queue: {
    version: 1,
    running: false,
    paused: false,
    busy: false,
    message: "每日 06:59 自动滚动预约次日入场",
    tasks: [
      {
        id: "q-badminton",
        preset: "badminton",
        title: "翔安校区羽毛球场",
        detail: "翔安 · 翔安校区羽毛球场 · 任意场地",
        enabled: true,
        mode: "weekly",
        date: tomorrow,
        weekdays: [0, 1, 2, 3, 4, 5, 6],
        skip: [],
        time: "06:59",
        advance: 1,
        times: ["13:00-14:00", "19:00-20:00"],
        priority: "latest",
        daily_limit: true,
        fallback: false,
        status: "等待中",
        message: "",
      },
      {
        id: "q-gym",
        preset: "gym",
        title: "翔安校区健身房",
        detail: "翔安 · 翔安校区健身房 · 爱秋体育馆健身房",
        enabled: true,
        mode: "weekly",
        date: tomorrow,
        weekdays: [0, 1, 2, 3, 4, 5, 6],
        skip: [],
        time: "06:59",
        advance: 1,
        times: ["18:00-19:30", "19:30-21:00"],
        priority: "latest",
        daily_limit: true,
        fallback: false,
        status: "等待中",
        message: "",
      },
      {
        id: "q-tennis-fb",
        preset: "tennis",
        title: "翔安校区一期网球场",
        detail: "翔安 · 翔安校区一期网球场 · 5号场",
        enabled: true,
        mode: "weekly",
        date: tomorrow,
        weekdays: [0, 1, 2, 3, 4, 5, 6],
        skip: [],
        time: "06:59",
        advance: 1,
        times: ["19:00-20:00"],
        priority: "latest",
        daily_limit: true,
        fallback: true,
        status: "等待中",
        message: "",
      },
    ],
  },
  plan: {
    enabled: true,
    mode: "weekly",
    once: `${tomorrow}T06:59`,
    open_time: "06:59",
    weekdays: "1,2,3,4,5",
    offset: "1",
    preflight: "1",
    exceptions: `${isoDay(4)}=0`,
    court: { ...PRESETS[0].court },
    status: `周计划已启用 · 下次 ${tomorrow} 06:59`,
    weekly_rules: {
      "0": { times: ["18:00-19:30", "19:30-21:00"], priority: "latest" },
      "1": { times: ["19:30-21:00"], priority: "latest" },
      "2": { times: ["18:00-19:30", "19:30-21:00"], priority: "latest" },
      "3": { times: ["19:30-21:00"], priority: "latest" },
      "4": { times: ["16:30-18:00", "19:30-21:00"], priority: "latest" },
    },
    day_rules: {
      [isoDay(3)]: { times: ["15:00-16:30", "19:30-21:00"], priority: "latest", rest: false },
    },
  },
  settings: {
    version: "v1.1.4",
    preload: true,
    stats: true,
    overnight: false,
    auto_recover: true,
    shared_times: false,
    tomorrow_first: true,
    ordered: "19:30-21:00,18:00-19:30,16:30-18:00",
    activated: "",
    cutoff: "5",
    notifications: true,
    hook_configured: true,
    secret_configured: true,
    policy_status: "时段策略已保存；优先尝试 19:30-21:00。",
    channels: {
      feishu: true,
      wechat: false,
      system: true,
      token_configured: false,
      categories: ["booking", "reminder", "alert"],
      events: { success: true, expired: true, failed: false },
      status: "飞书机器人与系统通知已就绪（演示模式不发送外部请求）",
    },
    reminders: {
      enabled: true,
      minutes: 30,
      desktop: true,
      feishu: true,
      wechat: false,
      system: true,
      status: "开场前 30 分钟桌面与飞书提醒已启用",
    },
    events: { success: true, expired: true, unknown: true },
    event_status: "关键事件通知已开启",
    identity: {
      status: "无账号交互体验模式 · 已加载模拟会话（不连接学校服务器）",
      remember_account: true,
      auto_login: true,
    },
    update: {
      checking: false,
      available: "",
      ready: "",
      message: "当前已是最新版本 v1.1.4（演示模式）",
    },
  },
  runtime: {
    settings: {
      auto_book_on_launch: false,
      close_to_tray: true,
      startup: true,
      minimized: false,
      prevent_sleep: true,
    },
    status: "托盘与防休眠配置已就绪",
    platform: "win32",
  },
  log_rows: [
    { time: "06:58:02", module: "预检", status: "成功", tone: "ok", detail: "开抢前 60s 预检完成 · 会话有效 · 本地 ONNX 验证码模型已预热", http: "200", elapsed: "248.4 ms", gap: "—", raw: "2026-12-19 06:58:02 INFO 预检完成 session=valid ocr=ready" },
    { time: "06:59:00", module: "队列", status: "运行中", tone: "info", detail: "光纤多任务队列启动 · 01 翔安校区羽毛球场（目标次日入场）", http: "—", elapsed: "—", gap: "—", raw: "2026-12-19 06:59:00 INFO 队列任务启动 task=翔安校区羽毛球场" },
    { time: "07:00:01", module: "场次", status: "有余量", tone: "ok", detail: "羽毛球 · 翔安 · 9 个时段，3 个有余量（19:00-20:00 余 3 位）", http: "200", elapsed: "312.6 ms", gap: "5.0 s", raw: "2026-12-19 07:00:01 INFO 场次查询成功 count=9 available=3" },
    { time: "07:00:01", module: "验证码", status: "通过", tone: "ok", detail: "本地 ONNX 识别验证码完成（耗时 42.1 ms）", http: "200", elapsed: "42.1 ms", gap: "—", raw: "2026-12-19 07:00:01 INFO 验证码识别成功 elapsed_ms=42.1" },
    { time: "07:00:02", module: "预约", status: "预约成功", tone: "ok", detail: `预约成功 · 翔安校区羽毛球场 · ${tomorrow} 19:00-20:00`, http: "200", elapsed: "389.2 ms", gap: "—", raw: `2026-12-19 07:00:02 INFO 预约成功 venue=翔安校区羽毛球场 date=${tomorrow} time=19:00-20:00` },
    { time: "07:00:02", module: "队列", status: "衔接", tone: "info", detail: "0ms 无缝衔接下一任务 · 02 翔安校区健身房", http: "—", elapsed: "0.4 ms", gap: "—", raw: "2026-12-19 07:00:02 INFO 队列衔接 next=翔安校区健身房" },
    { time: "07:00:03", module: "订单", status: "核对完成", tone: "ok", detail: "靶向核对完成 · 命中本地加密缓存 16 条 · 仅查 2 条有效详情", http: "200", elapsed: "618.0 ms", gap: "—", raw: "2026-12-19 07:00:03 INFO 订单同步完成 cache_hits=16 detail_requests=2" },
  ],
};

const HEATMAP_TEXT = [
  "任务成功率 88.24%，确认 15 / 已授权目标日 17（含等待/失败/停止/未知）；未知 0",
  "星期1 10:00：2", "星期1 12:00：5", "星期1 15:00：4", "星期1 16:00：3", "星期1 18:00：1", "星期1 19:00：6", "星期1 20:00：4",
  "星期2 10:00：3", "星期2 12:00：6", "星期2 15:00：5", "星期2 16:00：4", "星期2 18:00：2", "星期2 19:00：5", "星期2 20:00：3",
  "星期3 10:00：1", "星期3 12:00：4", "星期3 15:00：6", "星期3 16:00：5", "星期3 18:00：3", "星期3 19:00：6", "星期3 20:00：5",
  "星期4 10:00：2", "星期4 12:00：5", "星期4 15:00：4", "星期4 16:00：2", "星期4 18:00：1", "星期4 19:00：4", "星期4 20:00：2",
  "星期5 10:00：4", "星期5 12:00：6", "星期5 15:00：5", "星期5 16:00：4", "星期5 18:00：2", "星期5 19:00：5", "星期5 20:00：4",
  "星期6 10:00：5", "星期6 12:00：6", "星期6 15:00：6", "星期6 16:00：5", "星期6 18:00：4", "星期6 19:00：6", "星期6 20:00：5",
  "星期7 10:00：6", "星期7 12:00：5", "星期7 15:00：5", "星期7 16:00：4", "星期7 18:00：3", "星期7 19:00：5", "星期7 20:00：3",
].join("\n");

function filteredOrders() {
  return state.orders_all.filter((r) => {
    if (state.orders_kind === "全部记录") return true;
    if (state.orders_kind === "有效预约") return r.state === "active";
    return r.state !== "active";
  });
}

function buildSnapshot() {
  const activePreset = PRESETS.find((p) => p.id === state.presetId) || PRESETS[0];
  const recs = filteredOrders();
  const successRows = state.log_rows.filter((r) => r.status.includes("成功"));
  const errorRows = state.log_rows.filter((r) => r.tone === "err");
  return {
    closed: false,
    offline: false,
    demo: true,
    status: state.status,
    account: "登录有效 · 演示账号",
    has_session: true,
    login_pending: false,
    recent_order_limit: state.recent_order_limit,
    busy: state.busy,
    draining: false,
    queued_action: "",
    monitoring: state.monitoring,
    submitting: state.submitting,
    test_mode: state.test_mode,
    test_minutes: state.test_minutes,
    test_pending: 0,
    test_blocking: 0,
    test_processing: false,
    test_status: "",
    dates: [...state.dates],
    date: state.date,
    both_days: state.both_days,
    poll_seconds: state.poll_seconds,
    monitor_start: state.monitor_start,
    priority: state.priority,
    times: [...state.times],
    day_times: JSON.parse(JSON.stringify(state.day_times)),
    stopped: [...state.stopped],
    completed: [...state.completed],
    daily_limit: activePreset.daily_limit,
    court: { ...activePreset.court },
    presets: PRESETS.map((p) => ({ ...p, active: p.id === state.presetId })),
    catalog: {
      loading: false,
      error: "",
      categories: [
        { category_id: "1", name: "健身房" },
        { category_id: "3", name: "羽毛球" },
        { category_id: "2", name: "乒乓球" },
        { category_id: "4", name: "网球" },
      ],
      category_id: activePreset.court.category_id,
      stadiums: PRESETS.map((p) => ({ stadium_id: p.court.stadium_id, campus: p.court.campus, name: p.court.stadium_name })),
      stadium_id: activePreset.court.stadium_id,
      venues: [{ venue_id: activePreset.court.venue_id, project_name: activePreset.court.project_name }],
      venue_id: activePreset.court.venue_id,
      areas: [
        { name: activePreset.court.name, area_id: activePreset.court.area_id, has_free_slots: true },
        { name: "备用场地 2", area_id: "999", has_free_slots: true },
      ],
      preview: { id: activePreset.id, times: activePreset.times },
    },
    cancelling: false,
    slots: buildSlots(state.presetId, state.dates, state.locks),
    queue: JSON.parse(JSON.stringify(state.queue)),
    plan: JSON.parse(JSON.stringify(state.plan)),
    orders: {
      loading: state.orders_loading,
      cancel_message: state.orders_cancel_message,
      status: state.orders_status,
      kind: state.orders_kind,
      page: 1,
      total: recs.length,
      records: recs,
    },
    stats: {
      text: HEATMAP_TEXT,
      days: 7,
      retention: "30",
    },
    settings: JSON.parse(JSON.stringify(state.settings)),
    logs: {
      all: state.log_rows.map((r) => r.raw).join("\n"),
      success: successRows.map((r) => r.raw).join("\n"),
      errors: errorRows.map((r) => r.raw).join("\n"),
    },
    log_rows: {
      all: [...state.log_rows],
      success: successRows,
      errors: errorRows,
    },
    runtime: JSON.parse(JSON.stringify(state.runtime)),
    diagnostics: {
      running: false,
      records: [
        { time: "06:58:01", host: "ids.xmu.edu.cn", elapsed_ms: 21.4, state: "ok" },
        { time: "06:58:01", host: "xdty.xmu.edu.cn", elapsed_ms: 18.7, state: "ok" },
      ],
    },
    ui: { visible: true, page: "预约大厅", revision: 0 },
  };
}

function addLog(module, status, tone, detail, elapsed = "—") {
  const now = new Date(Date.now() + 8 * 3600000);
  const t = now.toISOString().slice(11, 19);
  state.log_rows.unshift({
    time: t,
    module,
    status,
    tone,
    detail,
    http: elapsed === "—" ? "—" : "200",
    elapsed,
    gap: "—",
    raw: `${today} ${t} INFO [${module}] ${detail}`,
  });
}

export async function demoCall(action, extra = {}) {
  switch (action) {
    case "snapshot":
      return buildSnapshot();
    case "selection": {
      if (extra.poll_seconds !== undefined) {
        const n = Number(extra.poll_seconds);
        if (!Number.isFinite(n) || n < 1 || n > 60) return { ...buildSnapshot(), error: "查询间隔需在 1–60 秒之间" };
        state.poll_seconds = Math.round(n);
      }
      if (extra.monitor_start !== undefined) state.monitor_start = String(extra.monitor_start);
      if (extra.recent_order_limit !== undefined) state.recent_order_limit = Math.max(1, Math.min(1000, Number(extra.recent_order_limit) || 5));
      if (extra.both_days !== undefined) state.both_days = !!extra.both_days;
      if (extra.date) state.date = extra.date;
      if (extra.day && extra.times) {
        state.day_times[extra.day] = {
          times: [...extra.times],
          priority: extra.priority || state.day_times[extra.day]?.priority || state.priority,
        };
      }
      if (extra.times && !extra.day) state.times = [...extra.times];
      if (extra.priority && !extra.day) state.priority = extra.priority;
      if (extra.daily_limit !== undefined) {
        const p = PRESETS.find((x) => x.id === state.presetId);
        if (p) p.daily_limit = !!extra.daily_limit;
      }
      return buildSnapshot();
    }
    case "template_load": {
      const target = PRESETS.find((p) => p.id === extra.id);
      if (target) {
        state.presetId = target.id;
        state.times = [...target.times];
        state.day_times = {
          [today]: { times: [...target.times], priority: target.priority },
          [tomorrow]: { times: [...target.times], priority: target.priority },
        };
        state.status = `已切换至 ${target.title}`;
      }
      return buildSnapshot();
    }
    case "start":
      state.monitoring = true;
      state.stopped = [];
      state.status = "监控中 · 正在按优先队列扫描余量…";
      addLog("监控", "已启动", "ok", `启动双日监控 · ${PRESETS.find((p) => p.id === state.presetId)?.title}`, "—");
      return buildSnapshot();
    case "stop":
      state.monitoring = false;
      state.status = "已停止自动预约";
      addLog("监控", "已停止", "info", "手动停止自动预约监控");
      return buildSnapshot();
    case "stop_day":
      if (extra.day && !state.stopped.includes(extra.day)) state.stopped.push(extra.day);
      return buildSnapshot();
    case "resume_day":
      state.stopped = state.stopped.filter((d) => d !== extra.day);
      return buildSnapshot();
    case "refresh":
      state.status = "余量已刷新（演示数据）";
      addLog("场次", "刷新完成", "ok", "手动刷新双日场次余量（演示模式）", "284.0 ms");
      return buildSnapshot();
    case "book_now": {
      const p = PRESETS.find((x) => x.id === state.presetId) || PRESETS[0];
      const day = extra.date || tomorrow;
      const time = extra.time || "19:30-21:00";
      state.locks[day] = { ...(state.locks[day] || {}), [time]: "success" };
      const key = `demo-${Date.now()}`;
      state.orders_all.unshift({
        cancel_key: key,
        date: day,
        week: weekLabel(day),
        time,
        campus: p.court.campus,
        venue: `${p.court.stadium_name} / ${p.court.name}`,
        status: "有效预约",
        state: "active",
        details: `入场日期：${day}（${weekLabel(day)}）\n入场时段：${time}\n场馆场地：${p.court.stadium_name} · ${p.court.name}\n核对状态：演示模式秒约成功`,
      });
      state.status = `秒约成功 · ${day} ${time}（演示）`;
      addLog("预约", "预约成功", "ok", `演示秒约成功 · ${p.title} ${day} ${time}`, "318.5 ms");
      return buildSnapshot();
    }
    case "orders_filter":
      state.orders_kind = extra.kind || "有效预约";
      return buildSnapshot();
    case "orders_open":
    case "orders_refresh":
      state.orders_cancel_message = "";
      state.orders_status = `有效场次 ${state.orders_all.filter((r) => r.state === "active").length}；共 ${state.orders_all.length} 场，官方核对完成（演示）`;
      return buildSnapshot();
    case "order_cancel": {
      const hit = state.orders_all.find((r) => r.cancel_key === extra.cancel_key);
      if (hit) {
        hit.state = "cancelled";
        hit.status = "已取消";
        hit.cancel_key = "";
        if (state.locks[hit.date]?.[hit.time]) delete state.locks[hit.date][hit.time];
        state.orders_cancel_message = `已取消 ${hit.date} ${hit.time}（演示）`;
        addLog("订单", "已取消", "info", `演示取消预约 · ${hit.venue} ${hit.date} ${hit.time}`, "210.0 ms");
      }
      return buildSnapshot();
    }
    case "queue_save":
      if (Array.isArray(extra.tasks)) {
        state.queue.tasks = extra.tasks;
        state.queue.version += 1;
      }
      return buildSnapshot();
    case "queue_start":
      state.queue.running = true;
      state.queue.paused = false;
      state.queue.message = "光纤队列运行中 · 等待 06:59 自动开抢（演示）";
      return buildSnapshot();
    case "queue_pause":
      state.queue.paused = true;
      state.queue.message = "多任务队列已暂停";
      return buildSnapshot();
    case "queue_resume":
      state.queue.paused = false;
      state.queue.message = "光纤队列运行中 · 等待 06:59 自动开抢（演示）";
      return buildSnapshot();
    case "queue_stop":
      state.queue.running = false;
      state.queue.paused = false;
      state.queue.message = "多任务队列已停止";
      return buildSnapshot();
    case "plan_save":
    case "plan_enable":
    case "plan_disable":
      if (extra.values) {
        const { bind_court, ...rest } = extra.values;
        Object.assign(state.plan, rest);
        if (bind_court || rest.weekly_rules) {
          const activePreset = PRESETS.find((p) => p.id === state.presetId) || PRESETS[0];
          state.plan.court = { ...activePreset.court };
        }
      }
      if (action === "plan_enable") state.plan.enabled = true;
      if (action === "plan_disable") state.plan.enabled = false;
      state.plan.status = state.plan.enabled ? `周计划已启用 · 下次 ${tomorrow} 06:59` : "预约计划已关闭";
      return buildSnapshot();
    case "settings_save":
      if (extra.values) Object.assign(state.settings, extra.values);
      state.settings.policy_status = "预约策略已保存（演示模式）";
      return buildSnapshot();
    case "runtime_save":
      if (extra.values) Object.assign(state.runtime.settings, extra.values);
      state.runtime.status = "后台运行偏好已保存（演示模式）";
      return buildSnapshot();
    case "test_mode_save":
      if (extra.enabled !== undefined) state.test_mode = !!extra.enabled;
      if (extra.minutes !== undefined) state.test_minutes = Number.isFinite(Number(extra.minutes)) ? Math.max(0, Math.min(1440, Number(extra.minutes))) : 1;
      return buildSnapshot();
    case "update_check":
      state.settings.update = {
        checking: false,
        available: "",
        ready: "",
        message: "已是最新版本 v1.1.4（演示模式 · 真实版支持 GitHub Release 自动在线更新）",
      };
      return buildSnapshot();
    case "update_releases":
      window.open("https://github.com/SakuraLoveForever/XMU-Fit/releases/latest", "_blank", "noopener,noreferrer");
      return buildSnapshot();
    default:
      return buildSnapshot();
  }
}
