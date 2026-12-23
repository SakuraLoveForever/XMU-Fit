import {flushSync} from "react-dom";
import {toggleTime, shifted, updateRule, rulesOf, beijingMinute} from "./policy";
// Runs only when the native executable starts its isolated --verify controller.
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
function luminance(rgb) {
  const [r, g, b] = rgb
    .match(/\d+/g)
    .slice(0, 3)
    .map((n) => n / 255)
    .map((n) => (n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(el) {
  const fg = luminance(getComputedStyle(el).color);
  let node = el;
  while (node) {
    let bg = getComputedStyle(node).backgroundColor;
    if (node.matches(".hero")) bg = "rgb(64,49,128)";
    if (node.matches(".p-banner")) bg = "rgb(48,39,80)";
    if (node.matches(".heat-6")) bg = "rgb(156,248,162)";
    if (!bg.startsWith("rgba")) {
      const v = luminance(bg);
      return (Math.max(fg, v) + 0.05) / (Math.min(fg, v) + 0.05);
    }
    node = node.parentElement;
  }
  return 21;
}
function measure(name) {
  const failures = [],
    root = document.documentElement;
  if (!getComputedStyle(root).colorScheme.includes("dark") ||
      luminance(getComputedStyle(root).backgroundColor) > 0.05)
    failures.push("dark-root");
  let focus = 0,
    minContrast = 21;
  const railBtns = [...document.querySelectorAll(".rail-bottom button")];
  const [motion, quit] = railBtns.slice(-2);
  const spacing = quit.getBoundingClientRect().top - motion.getBoundingClientRect().bottom;
  if (Math.abs(spacing - 6) > 0.5) failures.push(["sidebar-spacing",spacing]);
  for (const el of document.querySelectorAll(".shell *:not(svg *)")) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const surface = getComputedStyle(el).backgroundColor;
    if ((r.width > 12 || r.height > 12) && !surface.startsWith("rgba") && luminance(surface) > 0.32)
      failures.push(["light-surface", el.tagName, el.className, surface]);
    if (
      !el.closest(":disabled,svg") &&
      [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())
    ) {
      const ratio = contrast(el);
      minContrast = Math.min(minContrast, ratio);
      if (ratio < 4.5)
        failures.push(["contrast", el.tagName, el.className, ratio]);
    }
    if (
      r.left < -0.9 ||
      r.right > innerWidth + 1 ||
      (el.clientWidth &&
        el.scrollWidth > el.clientWidth + 2 &&
        !el.matches("input,textarea,svg,.profile span,.strength,.hero,.hero h2,.hero p,.toolbar-status,.orders-meta,.plan-venue-note,.log-message"))
    ) {
      failures.push([
        "width",
        el.tagName,
        el.className?.baseVal || el.className,
        el.clientWidth,
        el.scrollWidth,
      ]);
    }
    if (
      el.matches(
        "button:enabled,select:enabled,textarea:enabled,input:enabled,summary",
      )
    ) {
      // Reveal the complete native date control before WebKit moves focus into it.
      // Keep the same focus/viewport assertions after the actual focus operation.
      if (document.querySelector(".shell")?.dataset.verifyPlatform === "darwin") {
        el.scrollIntoView({block: "center", inline: "nearest", behavior: "auto"});
        el.focus({preventScroll: true});
      } else el.focus();
      const b = el.getBoundingClientRect();
      if (
        document.activeElement !== el ||
        b.top < -1 ||
        b.bottom > innerHeight + 1
      )
        failures.push([
          "focus",
          el.tagName,
          el.className,
          Math.round(b.top),
          Math.round(b.bottom),
        ]);
      focus++;
    }
  }
  if (
    root.scrollWidth > innerWidth ||
    !focus ||
    !document.querySelector("main")?.innerText
  )
    failures.push("root");
  return {
    name,
    width: innerWidth,
    height: innerHeight,
    focus,
    minContrast,
    failures,
  };
}
async function verifyLogs(state, update, setFollow, setLogKind) {
  const realtime = [...document.querySelectorAll('.logs button')].find(button => button.textContent === '返回实时');
  if (!realtime) throw Error('default booking timeline');
  realtime.click();
  await delay(80);
  const toggle = document.querySelector(".log-follow input");
  const output = document.querySelector(".logs .log-rows");
  if (!toggle?.checked || !output) throw Error("log follow default");
  const checks = [];
  const viewport = [];
  function fits(stage, kind) {
    const main = document.querySelector("main");
    const footer = document.querySelector("footer");
    const bounds = output.getBoundingClientRect();
    const visibleBottom = Math.min(main.getBoundingClientRect().bottom,
      footer?.getBoundingClientRect().top ?? innerHeight);
    if (main.scrollHeight > main.clientHeight + 1 ||
        main.scrollWidth > main.clientWidth + 1 ||
        bounds.bottom > visibleBottom + 1 || bounds.top < main.getBoundingClientRect().top - 1 ||
        output.clientHeight < 100)
      throw Error("log viewport " + stage + " " + kind);
    viewport.push(stage + ":" + kind);
  }
  for (const kind of ["all", "success", "error"]) {
    setLogKind(kind);
    const records = Array.from({length: 501}, (_, i) => kind + " " + i);
    async function publish(start, end) {
      const value = records.slice(start, end).join("\n");
      update({...state, log_rows: undefined, logs: {...state.logs, [kind]: value}});
      await delay(60);
      if (Array.from(output.querySelectorAll("[data-raw]")).map(row=>row.dataset.raw).join("\n") !== records.slice(start, end).slice(-500).join("\n")) throw Error("log order " + kind);
      fits("idle", kind);
    }
    function atBottom() {
      return output.scrollHeight > output.clientHeight &&
        Math.abs(output.scrollHeight - output.scrollTop - output.clientHeight) <= 1;
    }
    await publish(0, 498);
    if (!atBottom()) throw Error("initial tail " + kind);
    await publish(0, 499);
    if (!atBottom()) throw Error("follow append " + kind);
    setFollow(false);
    await delay(60);
    output.scrollTop = 120;
    const top = output.scrollTop;
    await publish(0, 500);
    if (toggle.checked || output.scrollTop !== top || atBottom())
      throw Error("paused scroll " + kind);
    setFollow(true);
    await delay(60);
    if (!toggle.checked || !atBottom()) throw Error("resume tail " + kind);
    await publish(0, 501);
    if (!atBottom()) throw Error("rolling tail " + kind);
    checks.push(kind);
  }
  for (const stage of ["monitoring", "submitting", "stopped"]) {
    for (const kind of ["all", "success", "error"]) {
      setLogKind(kind);
      const text = Array.from({length:500}, (_, i) => stage + " " + kind + " " + i).join("\n");
      update({...state, monitoring: stage === "monitoring", submitting: stage === "submitting",
        log_rows: undefined, logs: {...state.logs, [kind]:text}});
      await delay(60);
      fits(stage, kind);
      if (Array.from(output.querySelectorAll("[data-raw]")).map(row=>row.dataset.raw).join("\n") !== text || !toggle.checked ||
          Math.abs(output.scrollHeight - output.scrollTop - output.clientHeight) > 1)
        throw Error("visible latest log " + stage + " " + kind);
    }
  }
  setLogKind("all");
  return {checks, viewport};
}
async function verifyLaunchSetting(state, update, call) {
  const key = "auto_book_on_launch";
  const setting = () => [...document.querySelectorAll(".set-toggle-row")]
    .find(label => label.textContent.includes("启动时自动开始预约"))?.querySelector("input");
  if (!setting()?.checked || state.runtime.settings[key] !== true)
    throw Error("launch setting default");
  const baseline = state.runtime.settings;
  const checkOthers = settings => {
    for (const [name, value] of Object.entries(baseline))
      if (name !== key && settings[name] !== value)
        throw Error("launch setting changed " + name);
  };
  for (const enabled of [false, true]) {
    const saved = await call("runtime_save", {values: {[key]: enabled}});
    if (saved.error || saved.runtime.settings[key] !== enabled)
      throw Error("launch setting save");
    checkOthers(saved.runtime.settings);
    const loaded = await call("snapshot");
    if (loaded.runtime.settings[key] !== enabled)
      throw Error("launch setting reload");
    checkOthers(loaded.runtime.settings);
    update({...state, runtime: loaded.runtime});
    await delay(75);
    if (setting()?.checked !== enabled) throw Error("launch setting rendered value");
  }
  return ["default-on", "saved-off", "restored-on", "other-settings-unchanged"];
}
export async function verify({ go: navigate, update: publish, call, s, nav, setFollow: follow, setLogKind: logKind }) {
  // This module is called only by the isolated native verification harness.
  // Commit React state before inspecting DOM, including the effects which sync drafts.
  const update = state => flushSync(() => publish(state));
  const setFollow = value => flushSync(() => follow(value));
  const setLogKind = value => flushSync(() => logKind(value));
  const render = (state, page) => flushSync(() => { publish(state); navigate(page); });
  if (!s.offline || s.slots.length !== 14) throw Error("offline bridge");
  const report = {
    dpr: devicePixelRatio,
    cases: [],
    errors: [],
    reduced: matchMedia("(prefers-reduced-motion:reduce)").matches,
  };
  const day = s.dates[0],
    times = [s.slots[0].time];
  const changed = await call("selection", { day, times, priority: "earliest" });
  const invalid = await call("selection", { poll_seconds: 0 });
  if (changed.day_times[day]?.times[0] !== times[0] || !invalid.error)
    throw Error("selection");
  const [first,second,third] = changed.slots.map(x=>x.time);
  const pair = toggleTime(toggleTime([],first),second);
  const ordered = shifted(pair,0,1);
  const stamp = beijingMinute(day+"T00:17:00Z");
  const activated = updateRule({},second,stamp);
  if (toggleTime(pair,first).join()!==second || ordered.join()!==second+","+first ||
      stamp!==day+"T08:17" || updateRule(rulesOf(activated),second,null)!=="")
    throw Error("policy selection");
  const policy = {ordered:ordered.join(),cutoff:"13",activated:updateRule(rulesOf(activated),third,day+"T09:05")};
  const saved = await call("settings_save",{values:policy});
  const reloaded = await call("snapshot");
  if (saved.error || Object.keys(policy).some(k=>reloaded.settings[k]!==policy[k]))
    throw Error("policy IPC");
  await call("settings_save",{values:{ordered:"",activated:"",cutoff:"0"}});
  report.ipc = true;
  for (const compact of [null, false, true]) {
    await call("verify_size", { compact, standard: compact===null });
    await delay(250);
    report.dpr = devicePixelRatio;
    for (const [page] of nav) {
      const variations =
        page === "settings"
          ? ["policy", "notifications", "account"]
          : page === "home"
            ? ["home", "badmintonCourt", "badmintonTime", "active", "signedOut", "unknown"]
            : [page];
      for (const name of variations) {
        const state = {
          ...changed,
          verifyTab: name,
          has_session: true,
          verifyReduce: report.dpr > 1.2,
        };
        if (["home","badmintonCourt","badmintonTime"].includes(name)) Object.assign(state,{

          court:{stadium_name:"思明校区风雨球馆",campus:"思明",project_name:"羽毛球",name:"1号场地",area_id:"23",category_id:"3",
            ...(name==="badmintonCourt" ? {badminton_mode:"court"} : {})},
          catalog:{preview:{id:"a",times:[first,second,"20:00-21:00"]},categories:[{category_id:"3",name:"羽毛球"}],category_id:"3",
            stadiums:[{stadium_id:"9",campus:"思明",name:"思明校区风雨球馆"}],stadium_id:"9",
            venues:[{venue_id:"8",project_name:"羽毛球"}],venue_id:"8",
            areas:[{name:"1号场地",area_id:"23",has_free_slots:true},{name:"2号场地",area_id:"24",has_free_slots:false}]},
          orders:{...state.orders,loading:true},
          presets:[{id:"a",active:true,title:"晚间羽毛球",sport:"羽毛球",detail:"思明校区风雨球馆 · 任意场地",times:name==="badmintonTime" ? [] : [first,second],priority:"latest",daily_limit:true,summary:"18:00–19:00、19:00–20:00 · 较晚优先",
            court:{category_id:"3",stadium_id:"9",venue_id:"8",area_id:"23",name:"1号场地",badminton_mode:"time",campus:"思明",project_name:"羽毛球",stadium_name:"思明校区风雨球馆"}}],
          ...(name==="badmintonCourt" ? {times:[],day_times:{},both_days:true} : {})
        });
        if (name === "queue") {
          state.offline = false;
          state.presets = [{id:"template-a",title:"晨练",detail:"翔安校区健身房",times:[first,second],priority:"latest",summary:first}];
          state.queue = {running:false,paused:false,message:"",tasks:[{id:"task-a",preset:"template-a",title:"晚间健身",detail:"翔安校区健身房",enabled:true,mode:"weekly",date:day,weekdays:[0,2,4],skip:[],time:"07:00",advance:1,times:[first,second],priority:"latest",fallback:false,status:"pending",message:""}]};
        }
        if (name === "plan") state.plan = {
          ...state.plan, enabled:false, mode:"weekly", weekdays:"1,3", weekly_rules:{"0":{times:[first,second],priority:"earliest"}}, exceptions:"2099-01-03=0,2099-01-04=1",
          day_rules:{"2099-01-05":{times:[first,second],priority:"earliest",rest:false}}
        };
        if (name === "policy") state.settings = reloaded.settings;
        if (name === "notifications") state.settings = {
          ...state.settings, hook_configured: true, secret_configured: true,
          channels: {...state.settings.channels, token_configured: true}
        };
        if (name === "stats")
          state.stats = {
            ...s.stats,
            text: "任务成功率 50.00%，确认 1 / 已授权目标日 2（含等待/失败/停止/未知）；未知 1\n星期1 19:00：3\n星期3 20:00：1",
          };
        if (name === "orders")
          state.orders = {
            ...s.orders,
            total: 21,
            records: [
              {
                date: day,
                time: "19:30-21:00",
                venue: "翔安健身房",
                campus: "翔安校区",
                status: "有效预约",cancel_key:"synthetic",
              },{
                date:day,time:"15:00-16:30",venue:"思明校区风雨球馆 / 羽毛球 / 1号场地",
                campus:"思明",status:"预约成功 · 待官方同步",
              },
            ],
          };
        if (name === "active")
          Object.assign(state, {
            monitoring: true,
            submitting: true,
            stopped: [s.dates[1]],
            status: "提交中，请等待在途结果",
          });
        if (name === "signedOut")
          Object.assign(state, {
            slots: [],
            has_session: false,
            offline: false,
          });
        if (name === "unknown")
          Object.assign(state, {
            completed: [day],
            status: "订单结果未知，请核对官方预约记录。".repeat(5),
          });
        let row;
        try {
        render(state, page);
        document.querySelector(".shell").dataset.verifyPlatform = state.runtime?.platform || "";
        await delay(75);
        const currentPage = document.querySelector('aside nav [aria-current="page"]')?.textContent;
        if (currentPage !== nav.find(([key]) => key === page)?.[1])
          throw Error("render page " + JSON.stringify({expected:page,currentPage}));
        if (!document.querySelector("main")) throw Error("render " + name);
        if (s.screenshots && compact === null && (name === page || page === "settings")) {
          // Capture the settled page before the keyboard and disclosure checks scroll it.
          document.querySelector("main").scrollTop = 0;
          await delay(350);
          await call("verify_snapshot", {name});
        }
        if (name === "notifications") {
          if (/健身前?提醒/.test(document.querySelector("main").textContent)) throw Error("unexpected reminder controls");
          report.cases.push(measure("collapsed"));
          const secrets = [...document.querySelectorAll(".p-secret")];
          if (secrets.length !== 3 || secrets.some(node => {
            const input = node.querySelector("input"), eye = node.querySelector("button");
            return input.type !== "password" || input.value !== "" ||
              !/^●{20}$/.test(input.placeholder) || !input.getAttribute("aria-label") ||
              eye.getAttribute("aria-pressed") !== "false" ||
              !eye.getAttribute("aria-label")?.startsWith("显示");
          })) throw Error("saved secret mask and eye controls");
        }
        if (name === "queue") {
          const click = selector => flushSync(() => document.querySelector(selector).click());
          if (!document.querySelector(".q-task")) throw Error("queue tasks must start visible");
          click(".q-presets input");
          click(".q-add-btn");
          if (document.querySelector(".q-editor")) throw Error("new task auto-expanded");
          click('[aria-label="上移任务 2"]');
          if (!document.querySelector(".q-task").textContent.includes("晨练")) throw Error("queue reorder");
          const editBtn = [...document.querySelectorAll(".q-task:last-child button")].find(b => b.textContent.trim() === "编辑");
          flushSync(() => editBtn.click());
          await delay(80);
          if (document.querySelector(".q-editor input[type=number]") || !document.querySelector(".q-editor .rest-grid")) throw Error("weekly queue exceptions");
          click('[aria-label="关闭编辑抽屉"]');
          await delay(40);
        }
        row = measure(name);
        if (name === "plan") {
          const selectors = [
            ['.plan-enable-wrap [role=switch]:not(:checked)', 1],
            ['.wk-grid button', 7],
            ['.wk-mini-tabs button', 7],
            ['.slot-pills .slot-pill[aria-pressed="true"]', 2],
            ['.ex-chip', 3],
            ['.tl-item', 7],
          ];
          const counts = selectors.map(([selector, expected]) => ({
            selector, expected, count: document.querySelectorAll(selector).length,
          }));
          if (counts.some(({count, expected}) => count !== expected))
            throw Error("plan picker controls " + JSON.stringify(counts));
          const save = document.querySelector(".plan-foot .v-reactor");
          if (!save.disabled) throw Error("incomplete week allowed");
          const priority = document.querySelector(".plan-week-row select");
          if (priority.value !== "earliest") throw Error("weekly priority");
          priority.value = "latest";
          priority.dispatchEvent(new Event("change", { bubbles: true }));
          await delay(40);
          document.querySelector(".slot-copy-all").click();
          await delay(40);
          document.querySelectorAll(".wk-mini-tabs button")[2].click();
          await delay(40);
          if (save.disabled || document.querySelector(".plan-week-row select").value !== "latest" ||
              document.querySelectorAll('.slot-pills .slot-pill[aria-pressed="true"]').length !== 2)
            throw Error("weekly copy failed");
          row.planPickers = true;
        }
        if (name === "policy") {
          const rules = document.querySelector(".slot-rules");
          const picks = [...rules.querySelectorAll(".sr-chip.on")];
          const backups = rules.querySelectorAll(".sr-rule-row");
          if (rules.querySelectorAll(".sr-chip").length !== 7 ||
              picks.length !== 2 || backups.length !== 2 ||
              rules.querySelector('select[aria-label="开场前停止尝试"]').value !== "13" ||
              backups[0].querySelector('input[type=date]').value !== day ||
              [...backups[0].querySelectorAll('select')].map(e => e.value).join() !== "08,17")
            throw Error("policy controls");
          if (!document.querySelector(".set-card-head")?.textContent.includes("核对并恢复中断任务"))
            throw Error("task recovery");
          row.pickers = true;
        }
        if (["home","badmintonCourt","badmintonTime"].includes(name)) {
          const picker = document.querySelector(".sports-picker");
          const allTimes = name === "badmintonCourt";
          if (!picker.querySelector('.sports-preset-load[aria-pressed="true"]') ||
              picker.querySelectorAll(".sports-preset-load:enabled").length !== 1 ||
              document.querySelector(".v-quick") ||
              (allTimes && document.querySelector(".slotcheck:enabled")) ||
              !document.querySelector(".refresh-slots:enabled") || !document.querySelector("footer .launch:enabled"))
            throw Error("catalog or order loading blocked lobby");
          flushSync(() => picker.querySelector(".sports-open-drawer").click());
          await delay(80);
          const drawer = picker.querySelector(".slide-drawer");
          if (!drawer || drawer.querySelectorAll("select:enabled").length !== (allTimes ? 5 : 4) ||
              (allTimes && !drawer.querySelector('select[aria-label="具体场地"] option[value="24"]:disabled')) ||
              (!allTimes && drawer.querySelector('select[aria-label="具体场地"]')) ||
              !drawer.querySelector(`input[value="${allTimes ? "court" : "time"}"]:checked`))
            throw Error("catalog drawer " + drawer?.querySelectorAll("select:enabled").length);
          flushSync(() => drawer.querySelectorAll('.drawer-tabs button')[1].click());
          await delay(50);
          if (!drawer.querySelector(".sports-manage-row")) throw Error("template manager");
          flushSync(() => drawer.querySelector(".sports-manage-row .manage-ops button").click());
          await delay(40);
          const limit = drawer.querySelector(".template-limit input"), priority = drawer.querySelector(".template-priority select");
          const chosen = () => drawer.querySelectorAll('.template-times button[aria-pressed="true"]');
          const choices = drawer.querySelectorAll(".template-times button");
          if (choices.length !== 3) throw Error("missing venue times");
          if (name === "badmintonTime") {
            if (chosen().length) throw Error("empty template");
            choices[0].click(); await delay(35); choices[1].click(); await delay(35);
          }
          if (drawer.querySelector("input").value !== "晚间羽毛球" || !limit?.checked || priority?.value !== "latest" ||
              chosen().length !== 2 || drawer.querySelector('input[type="time"]') || !drawer.querySelector(".template-switch") || drawer.scrollWidth > drawer.clientWidth + 2)
            throw Error("template edit");
          chosen()[0].click(); limit.click();
          priority.value = "earliest"; priority.dispatchEvent(new Event("change", { bubbles: true }));
          await delay(50);
          if (chosen().length !== 1 || limit.checked || priority.value !== "earliest") throw Error("template parameters");
          drawer.querySelector(".template-switch").click();
          await delay(50);
          if (!drawer.querySelector('select[aria-label="运动项目"]') || !drawer.querySelector('[name="template-mode"]')) throw Error("template venue");
          flushSync(() => drawer.querySelector('[aria-label="关闭抽屉"]').click());
          await delay(40);
          row.sports = true;
          row.badminton = allTimes ? "court" : "time";
          const dailyToggle = document.querySelector(".daily-limit input");
          if (!dailyToggle?.checked || dailyToggle.disabled)
            throw Error("daily limit default");
          if (name !== "home") {
            report.cases.push(row);
            continue;
          }
          row.afterStop = [];
          row.dailyLimits = [];
          for (const [category_id, project_name] of [["8", "健身房"], ["3", "羽毛球"], ["2", "乒乓球"], ["9", "网球"]]) {
            for (const enabled of [true, false]) {
              update({
                ...state, daily_limit: enabled, court: {
                  ...state.court, category_id, project_name,
                  badminton_mode: category_id === "3" ? "court" : "",
                },
              });
              await delay(75);
              const checkbox = document.querySelector(".daily-limit input");
              const explanation = checkbox.title || "";
              if (checkbox.checked !== enabled || checkbox.disabled ||
                  (!enabled && !explanation.includes("多场")) ||
                  (!enabled && category_id === "3" && !explanation.includes("所有可预约时段")))
                throw Error("daily limit state " + category_id + "/" + enabled);
              const check = measure("daily-limit-" + category_id + "-" + enabled);
              if (check.failures.length) throw Error("daily limit layout " + JSON.stringify(check.failures));
              row.dailyLimits.push({ category_id, enabled });
            }
          }
          for (const phase of [{ monitoring: true }, { submitting: true }, { busy: true }, { draining: true }, { login_pending: true }]) {
            update({ ...state, ...phase });
            await delay(55);
            if (!document.querySelector(".daily-limit input:disabled"))
              throw Error("daily limit locked " + Object.keys(phase)[0]);
          }
          update({ ...state, plan: { ...state.plan, enabled: true } });
          await delay(55);
          if (document.querySelector(".daily-limit input").disabled)
            throw Error("idle plan blocked daily limit");
          flushSync(() => picker.querySelector(".sports-open-drawer").click());
          await delay(55);
          const planDrawer = picker.querySelector(".slide-drawer");
          flushSync(() => planDrawer.querySelectorAll(".drawer-tabs button")[1].click());
          await delay(40);
          if (planDrawer.querySelector(".sports-save-current").disabled ||
              !planDrawer.textContent.includes("计划执行时使用当前场馆和预约设置"))
            throw Error("idle plan blocked preset or missing plan context");
          flushSync(() => planDrawer.querySelector('[aria-label="关闭抽屉"]').click());
          await delay(40);
          for (const mode of ["draining", "start", "refresh", "submitting"]) {
            const queued_action = ["start", "refresh"].includes(mode) ? mode : "";
            update({
              ...state, busy: true, draining: mode !== "submitting", queued_action,
              monitoring: false, submitting: mode === "submitting",
            });
            await delay(85);
            const enabled = (sel) => !!document.querySelector(sel + ":enabled");
            if (enabled(".refresh-slots") !== (mode === "draining") ||
                enabled("footer .launch") !== (mode === "draining") ||
                enabled(".cancel-queue") !== !!queued_action)
              throw Error("after stop " + mode);
            row.afterStop.push(mode);
          }
        }
        if (name === "account")
          row.launchSetting = await verifyLaunchSetting(state, update, call);
        if (name === "logs") {
          const logs = await verifyLogs(state, update, setFollow, setLogKind);
          row.follow = logs.checks;
          row.logViewport = logs.viewport;
          const toggle = document.querySelector(".log-follow input");
          if (state.verifyReduce && getComputedStyle(toggle, "::after").transitionDuration !== "0s")
            row.failures.push("switch motion");
        }
        if (page === "settings")
          row.tab = document.querySelector(".set-tabs .on")?.textContent;
        if (name === "stats" && (document.querySelectorAll(".heatmap-cell").length < 14 || !document.querySelector(".heatmap-legend")))
          row.failures.push("stats");
        if (name === "orders") {
          if(document.querySelectorAll(".btn-cancel-soft:enabled").length!==1 ||
              document.querySelectorAll(".holo-pass").length!==2) throw Error("order receipt");
          row.cancel=true;
        }
        if (name === "active" && !document.querySelector("button.halt:enabled"))
          row.failures.push("stop");
        report.cases.push(row);
        } catch (error) {
          const failure = {name, page, width: innerWidth, height: innerHeight, error: String(error)};
          report.errors.push(failure);
          row ||= {name, width: innerWidth, height: innerHeight, focus: 0, minContrast: 21, failures: []};
          row.failures.push(["exception", String(error)]);
          if (!report.cases.includes(row)) report.cases.push(row);
        }
      }
    }
  }
  if (report.errors.length)
    report.failed = report.errors.map(({name, width, height, error}) => `${name} ${width}x${height}: ${error}`).join("\n");
  report.motion = getComputedStyle(
    document.querySelector(".content"),
  ).animationName;
  await call("verify_result", { report });
  call("exit").catch(() => {});
}
